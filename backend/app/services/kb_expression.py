"""知识库原句式填槽与逐句来源映射（第一部分改造的核心强制要求）。

「不准 AI 造词，不准 AI 造句」的可核查实现（执行提示词第四节 + v0.4）：

- 模板以【槽名】标记事实槽位，确认入库后才能使用；
- 生成采用受控模式：模型只能逐句引用模板编号填槽（输出 `T编号: 句子`），
  后端用「字面一致 + 槽位捕获」把每句解析回唯一模板——同义改写、换序、
  拆字拼词都会解析失败，进入 unmatched，不得作为通过交付；
- 来源映射逐句给出：句子编号、模板原文与编号、知识库与版本、来源文档与
  位置、词语词条来源、事实槽值依据；未匹配项如实标注；
- 空库 / 缺模板 / 缺词时抛 KBGapError，列出缺口，停止生成正文，不转自由写作。

槽位与事实：本次事实槽值必须来自用户 facts 或显式登记，不沿用模板示例
里的事实；模板中包含的示例数字/机构只作为结构示例，不进入槽值。
"""

import re
import uuid
from typing import Any, Dict, List, Optional, Tuple

# 模板槽位标记：【槽名】（兼容 {{槽名}} 写法）
_SLOT_PATTERN = re.compile(r"【([^【】]{1,24})】|\{\{([^{}]{1,24})\}\}")
# 输出行格式：T3: 句子（允许全角冒号与空格变化）
_LINE_PATTERN = re.compile(r"^\s*(?:T|t)?(\d{1,3})\s*[:：]\s*(.+?)\s*$")
# 句子切分（与审阅稿句号编号一致）
_SENTENCE_SPLIT = re.compile(r"(?<=[。！？])")


class KBGapError(ValueError):
    """知识库表达不足：携带结构化缺口列表，路由层转 400。"""

    def __init__(self, message: str, gaps: Optional[List[str]] = None):
        super().__init__(message)
        self.gaps = gaps or []


def parse_slots(template_text: str) -> List[str]:
    """模板中的槽位名（去重保序）。"""
    names: List[str] = []
    for match in _SLOT_PATTERN.finditer(template_text):
        name = (match.group(1) or match.group(2) or "").strip()
        if name and name not in names:
            names.append(name)
    return names


def _template_regex(template_text: str) -> re.Pattern:
    """模板 → 匹配正则：字面部分精确匹配（标点也一致），槽位捕获非贪婪。"""
    parts: List[str] = []
    index = 0
    for match in _SLOT_PATTERN.finditer(template_text):
        parts.append(re.escape(template_text[index:match.start()]))
        parts.append("(.+?)")
        index = match.end()
    parts.append(re.escape(template_text[index:]))
    return re.compile("^" + "".join(parts) + "$")


def match_template(sentence: str, template_text: str) -> Optional[Dict[str, str]]:
    """句子是否为该模板的一次填槽实现。是 → 槽值字典；否 → None。

    匹配前做空白折叠，但不做同义改写：语序、连接方式与标点必须与模板一致。
    """
    normalized = sentence.strip()
    match = _template_regex(template_text).match(normalized)
    if match is None:
        return None
    slot_names = [(m.group(1) or m.group(2)).strip() for m in _SLOT_PATTERN.finditer(template_text)]
    values = [group for group in match.groups()]
    if len(values) != len(slot_names):
        return None
    result = {}
    for name, value in zip(slot_names, values):
        if name in result and result[name] != value:
            return None
        result[name] = value
    return result


def select_templates(templates: List[Dict[str, Any]], kind: str) -> List[Dict[str, Any]]:
    """按用途取已确认模板（kind 缺省回落到 body）。"""
    return [t for t in templates if t.get("type") == "template" and t.get("kind", "body") == kind]


def require_templates(templates: List[Dict[str, Any]], kind: str, label: str) -> List[Dict[str, Any]]:
    """写作前置门禁：指定用途没有已确认模板时停止生成，列缺口（empty_library）。"""
    selected = select_templates(templates, kind)
    if not selected:
        raise KBGapError(
            f"当前细分类知识库中没有已确认的{label}原句式，停止生成，不转入自由写作。",
            gaps=[f"缺少{label}原句式模板（kind={kind}），请先在知识库确认入库。"],
        )
    return selected


def require_words(words: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    if not words:
        raise KBGapError(
            "当前细分类知识库中没有已确认词语，正文用词无法核对来源，停止生成。",
            gaps=["缺少已确认词语（词条），请先在知识库确认入库。"],
        )
    return words


def build_generation_block(templates: List[Dict[str, Any]], words: List[Dict[str, Any]],
                           fact_slots: Dict[str, str]) -> Tuple[str, List[Dict[str, Any]]]:
    """受控填槽提示词块：模板编号清单 + 词表编号 + 事实槽值 + 输出格式纪律。

    返回 (提示词文本, 带编号的模板列表)。"""
    numbered = []
    lines = ["【已确认原句式模板（正文每句必须完全采用其中之一的语序与标点，只填入开放槽位）】"]
    for index, template in enumerate(templates, start=1):
        numbered.append({**template, "number": index})
        meta = f"（来源：{template.get('source_title') or '未登记来源'} {template.get('source_location') or ''}）"
        lines.append(f"T{index}：{template['text']}{meta}")
    word_lines = ["【已确认词语（正文用词必须来自这里；基础词与连接词同样受约束）】"]
    for index, word in enumerate(words, start=1):
        word_lines.append(f"W{index}：{word.get('term', '')}（{word.get('kind', 'content')}）")
    fact_lines = ["【本次事实槽值（只能填入这些值及它们的直接组合，不得引入其他实体或数字）】"]
    if fact_slots:
        for name, value in fact_slots.items():
            fact_lines.append(f"槽位「{name}」= {value}")
    else:
        fact_lines.append("（暂无登记槽值：只能使用模板中明确开放的描述性槽位，不得引入任何数字、机构或人名）")
    rules = [
        "输出格式：每行一句，行首写模板编号加冒号，例如「T2: ……」。一行一个句子，不要输出其他内容。",
        "槽位必须原样保留语序与标点；不能用同义替换、润色、换序或拆字拼词。",
        "没有可用模板表达的内容不要输出，宁缺勿造。",
        "缺少模板或事实支撑的部分，用「缺口：」开头的行列出（例如「缺口：缺少结论相关原句式」）；缺口行不算正文。",
    ]
    return "\n".join(lines + [""] + word_lines + [""] + fact_lines + [""] + rules), numbered


def templates_for_section(templates: list[dict], facts: str, other_section_facts: tuple[str, ...]) -> list[dict]:
    """Keep flexible expressions and exclude verbatim statements assigned to other chapters."""
    return [item for item in templates if parse_slots(item["text"])
            or item["text"] in facts
            or not any(item["text"] in block for block in other_section_facts)]


def parse_controlled_output(text: str, numbered_templates: List[Dict[str, Any]],
                            words: List[Dict[str, Any]],
                            libraries: List[Dict[str, Any]],
                            fact_slots: Dict[str, str] | None = None,
                            facts_text: str = "") -> Dict[str, Any]:
    """解析受控输出：逐句回配模板，产出正文与逐句来源映射。

    解析失败（未标编号、模板对不上、编号不存在）→ unmatched：不进入正文，
    如实列入未匹配清单，不得伪装通过（visible_sources / new_coinage 场景）。
    槽值核查（人工评审入口）：每个槽值标注核查依据——fact（来自本次事实）、
    word（由已确认词条与事实值构成）、unverified（来源未核实，待人工确认）。
    含未核实槽值的句子 status=needs_review，进入缺口清单，complete=False，
    不得声称通过。
    """
    by_number = {t["number"]: t for t in numbered_templates}
    library_versions = {lib["id"]: lib.get("version", 1) for lib in libraries}
    body_sentences: List[str] = []
    mapping: List[Dict[str, Any]] = []
    unmatched: List[Dict[str, Any]] = []
    gaps: List[str] = []
    for raw_line in (text or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("缺口"):
            gaps.append(line)
            continue
        match = _LINE_PATTERN.match(line)
        if match is None:
            unmatched.append({"line": line, "reason": "未标注模板编号或格式不符"})
            continue
        number = int(match.group(1))
        sentence = match.group(2).strip()
        template = by_number.get(number)
        if template is None:
            unmatched.append({"line": line, "reason": f"模板编号 T{number} 不在本次可用模板中"})
            continue
        slot_values = match_template(sentence, template["text"])
        if slot_values is None:
            unmatched.append({"line": line, "reason": f"句子与 T{number} 模板结构不一致（疑似改写或换序）"})
            continue
        unfilled = [name for name, value in slot_values.items() if "【" in value or "{{" in value]
        if unfilled:
            # 槽位没有填入事实值（原样保留标记）：不得进入正文，如实列为缺口
            unmatched.append({"line": line,
                              "reason": f"槽位未填入事实值：{('、'.join(unfilled))}"})
            continue
        sentence_id = len(body_sentences) + 1
        body_sentences.append(sentence)
        mapping.append(_sentence_mapping(sentence_id, sentence, template, slot_values,
                                         words, library_versions,
                                         fact_slots=fact_slots or {}, facts_text=facts_text))
    for item in mapping:
        for slot, value in item.get("unverified_slots", {}).items():
            gaps.append(f"第{item['sentence_id']}句槽值「{slot}={value}」来源未核实，待人工确认")
        if item.get("unmatched_words"):
            gaps.append(f"第{item['sentence_id']}句有未匹配词语：{item['unmatched_words']}")
        if not item.get("source_document") or not item.get("source_location") or not item.get("template_id"):
            gaps.append(f"第{item['sentence_id']}句原句式缺少可追溯来源")
    gaps = gaps + [f"未匹配行：{item['reason']}" for item in unmatched]
    return {
        "body": "".join(body_sentences),
        "sentences": body_sentences,
        "source_mapping": mapping,
        "unmatched": unmatched,
        "gaps": gaps,
        # 存在缺口行、未匹配或未核实槽值时不算完整通过：缺项不补造、不声称完整
        "complete": bool(mapping) and not gaps and all(i["status"] == "matched" for i in mapping),
    }


def _word_sources(sentence: str, words: List[Dict[str, Any]]) -> Tuple[Dict[str, str], List[str]]:
    """句子中命中的已确认词条 → {词: 词条来源}；无法追溯的字符段列入未匹配。"""
    hit: Dict[str, str] = {}
    covered = ""
    for word in words:
        term = word.get("term", "")
        if term and term in sentence:
            source = word.get("source_title") or "未登记来源"
            hit[term] = f"{source} {word.get('source_location', '')}".strip()
            covered += term
    residue = re.sub(r"[\s，。、；：！？「」（）\"]", "", sentence)
    for term in hit:
        residue = residue.replace(term, "")
    unmatched = [residue] if residue else []
    return hit, unmatched


def _sentence_mapping(sentence_id: int, sentence: str, template: Dict[str, Any],
                      slot_values: Dict[str, str], words: List[Dict[str, Any]],
                      library_versions: Dict[str, int],
                      fact_slots: Dict[str, str] | None = None,
                      facts_text: str = "") -> Dict[str, Any]:
    # Fixed phrases inherit an explicit source record from the confirmed original
    # template. Slot text is checked separately, never treated as fixed vocabulary.
    fixed_sources = []
    if template.get("item_id") and template.get("source_title") and template.get("source_location"):
        start = 0
        for match in list(_SLOT_PATTERN.finditer(template["text"])) + [None]:
            end = match.start() if match else len(template["text"])
            literal = template["text"][start:end]
            if literal:
                fixed_sources.append({"text": literal, "template_id": template["item_id"],
                                      "source_document": template["source_title"],
                                      "source_location": template["source_location"]})
            if match:
                start = match.end()
    vocab, unmatched_words = _word_sources(sentence, words)
    if fixed_sources:
        unmatched_words = []  # every fixed span has the explicit records above
    basis = {
        name: ("fact" if not re.search(r"[。！？\n]", value) and (
               value in (fact_slots or {}).values() or (facts_text and value in facts_text))
               else "unverified")
        for name, value in slot_values.items()
    }
    unverified = {name: value for name, value in slot_values.items() if basis.get(name) == "unverified"}
    missing_source = not all(template.get(k) for k in ("item_id", "source_title", "source_location"))
    if unverified or missing_source:
        status = "needs_review"
    elif unmatched_words:
        status = "matched_with_unmatched_words"
    else:
        status = "matched"
    return {
        "sentence_id": sentence_id,
        "sentence_text": sentence,
        "template_id": template.get("item_id", ""),
        "template_number": template.get("number"),
        "original_template": template.get("text", ""),
        "library_id": template.get("library_id", ""),
        "library_version": library_versions.get(template.get("library_id", ""), 1),
        "source_document": template.get("source_title", ""),
        "source_location": template.get("source_location", ""),
        "slot_values": slot_values,
        "slot_basis": basis,
        "fact_slot_source_map": {name: {"value": value, "source": "本次用户确认事实资料",
                                       "start": facts_text.find(value),
                                       "verification_status": "user_provided_not_independently_verified"}
                                 for name, value in slot_values.items() if basis[name] == "fact"},
        "unverified_slots": unverified,
        "vocabulary_source_map": vocab,
        "fixed_expression_sources": fixed_sources,
        "unmatched_words": unmatched_words,
        "status": status,
    }


def build_title_candidates(title_templates: List[Dict[str, Any]], model_text: str,
                           libraries: List[Dict[str, Any]], words: List[Dict[str, Any]] | None = None,
                           facts_text: str = "") -> Dict[str, Any]:
    """标题候选解析：与正文同一套模板匹配纪律（academic_title / media_title 场景）。"""
    library_versions = {lib["id"]: lib.get("version", 1) for lib in libraries}
    candidates = []
    unmatched = []
    for raw_line in (model_text or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        match = _LINE_PATTERN.match(line)
        if match is None:
            unmatched.append({"line": line, "reason": "未标注标题模板编号"})
            continue
        template = next((t for t in title_templates if t.get("number") == int(match.group(1))), None)
        if template is None:
            unmatched.append({"line": line, "reason": "标题模板编号不存在"})
            continue
        slot_values = match_template(match.group(2), template["text"])
        if slot_values is None:
            unmatched.append({"line": line, "reason": "标题与模板结构不一致（疑似改写）"})
            continue
        if any("【" in value or "{{" in value for value in slot_values.values()):
            unmatched.append({"line": line, "reason": "标题槽位未填入事实值"})
            continue
        checked = _sentence_mapping(len(candidates) + 1, match.group(2), template, slot_values,
                                    words or [], library_versions, facts_text=facts_text)
        candidates.append(
            {**checked,
                "title_text": match.group(2),
                "template_id": template.get("item_id", ""),
                "original_template": template.get("text", ""),
                "library_id": template.get("library_id", ""),
                "library_version": library_versions.get(template.get("library_id", ""), 1),
                "source_location": template.get("source_location", ""),
                "slot_replacements": slot_values,
                "status": checked["status"],
            }
        )
    return {"candidates": candidates, "unmatched": unmatched}


def register_fact_slots(facts: str) -> Dict[str, str]:
    """从用户事实资料登记本次事实槽值（人名、机构、时间、数字、地点等）。

    只登记显式出现的内容，键为槽位语义名；不引入模板示例中的事实。"""
    slots: Dict[str, str] = {}
    for index, raw in enumerate([f for f in re.split(r"[，。；\n、]", facts or "") if f.strip()], start=1):
        value = raw.strip()
        slots[f"事实{index}"] = value
    return slots


def mapping_table(mapping: List[Dict[str, Any]], titles: List[Dict[str, Any]],
                  title_text: str = "") -> str:
    """审阅稿附表：逐句来源对照（可随稿交付的可见标注）。"""
    lines = ["【句子来源对照表（审阅稿随稿附表）】"]
    if title_text:
        lines.append(f"标题：{title_text}")
    basis_labels = {"fact": "事实", "word": "词表", "unverified": "未核实"}
    for item in mapping:
        slot_basis = item.get("slot_basis") or {}
        basis_text = "、".join(
            f"{name}={basis_labels.get(tag, tag)}" for name, tag in slot_basis.items()
        )
        lines.append(
            f"第{item['sentence_id']}句：{item['sentence_text']}"
            f"｜模板T{item.get('template_number')}：{item['original_template']}"
            f"｜知识库 {item['library_id']} v{item['library_version']}"
            f"｜来源：{item['source_document']} {item['source_location']}"
            f"｜槽值：{item['slot_values']}"
            f"｜槽值依据：{basis_text or '无'}"
        )
        if item.get("unmatched_words"):
            lines.append(f"　　未匹配词段（待确认，不入正式稿）：{''.join(item['unmatched_words'])}")
    for item in titles:
        lines.append(
            f"标题候选：{item['title_text']}"
            f"｜模板：{item['original_template']}"
            f"｜知识库 {item['library_id']} v{item['library_version']}"
            f"｜来源位置：{item['source_location']}"
        )
    return "\n".join(lines)


def new_note_id() -> str:
    return f"kbnote_{uuid.uuid4().hex[:12]}"
