"""从资料自动提取句式与词语候选（第一部分改造：自动提取待确认）。

执行提示词第四节：自动提取出的句式和词语先是**待确认内容**，确认入库前
不能使用。本模块把上传资料（文档资料库的 sources 记录或粘贴文本）转成
待确认候选：

- 句式模板：句子中的人名/机构/数字/年份/引号名称/拉丁标识符掩码为
  【槽位】，保留语序与连接结构；同一骨架去重；来源（文档标题 + 句序）
  随条目记录。含破折号/分号的句子不提取（模板不得带入被禁标点）。
- 词语：CJK 连续段的 2-4 字 n-gram 频次统计，剔除虚词与停用词、剔除被
  更长已选词覆盖的子串，按频次排序取前 N；来源与出现次数一并记录。

所有候选一律 pending，走既有的确认/驳回流程（knowledge_base.add_item）。
"""

import re
from typing import Any, Dict, List

from app.services import knowledge_base
from app.core.constants import USER_SEGMENT_MAX_CHARS

# 槽位掩码（顺序即优先级）
_MASK_PATTERNS = [
    (re.compile(r"[“”\"「」『』《》]([^“”\"「」『』《》]{1,24})[“”\"「」『』《》]"), "名称"),
    (re.compile(r"(?:19|20)\d{2}年"), "年份"),
    (re.compile(r"\d+(?:\.\d+)?%(?:）|\))?$|\d+(?:\.\d+)?%"), "百分比"),
    (re.compile(r"\b(?:[A-Z]{2,}[A-Za-z0-9_]*|[A-Za-z]+[0-9_][A-Za-z0-9_]*)\b"), "标识"),
    (re.compile(r"\d+(?:\.\d+)?"), "数字"),
]
# 机构/对象槽位：保守匹配「某市/某省/某平台」类匿名指称，不猜真实专名
_ANON_PATTERN = re.compile(r"(某[省市县区校院局所平台系统单位机构]{1,6})")

_MAX_SLOTS = 4
_MIN_TEMPLATE_CHARS = 8
_MAX_TEMPLATES = 40
_MAX_WORDS = 50
_MIN_WORD_COUNT = 2

# 停用与虚词（n-gram 命中即丢弃）
_WORD_STOPWORDS = {
    "的是", "了在", "和与", "对于", "由于", "因此", "以及", "通过", "可以", "一个",
    "这个", "这些", "那些", "没有", "我们", "他们", "其中", "之间", "之后", "然后",
    "并且", "但是", "然而", "因为", "如果", "虽然", "而且", "或者", "同时", "另外",
    "本文", "研究", "分析", "结果", "进行", "使用", "存在", "具有", "进行", "如下",
    "所述", "如图", "如表", "上述", "以下", "以上", "不同", "可能", "情况", "方面",
    "问题", "方法", "数据", "系统", "管理", "社会", "经济", "发展", "建设", "工作",
}
# 高频单字与虚词开头（组合词不收）
_CONNECTIVE_HEADS = "的了在和与及或就对从被向于由因但而则即又也还都只更非常"


class ExtractionError(ValueError):
    pass


def source_sentences(text: str):
    """Original sentence spans with punctuation and exact character offsets."""
    start = 0
    boundaries = list(re.finditer(r"(?<=[。！？!?])|(?<=\.)\s+(?=[A-Z])|\n+", text))
    for boundary in boundaries + [None]:
        end = boundary.start() if boundary else len(text)
        raw = text[start:end]
        left = len(raw) - len(raw.lstrip())
        right = len(raw.rstrip())
        if right > left:
            yield start + left, start + right, raw.strip()
        if boundary:
            start = boundary.end()


def _mask_facts(sentence: str) -> str:
    """把事实性内容掩码为槽位，保留语序与连接结构。"""
    assigned = {}
    counts = {}
    def replacement(slot, original):
        key = (slot, original)
        if key not in assigned:
            counts[slot] = counts.get(slot, 0) + 1
            assigned[key] = slot if counts[slot] == 1 else slot + str(counts[slot])
        return "【" + assigned[key] + "】"
    masked = sentence
    masked = _ANON_PATTERN.sub(lambda m: replacement("对象", m.group()), masked)
    for pattern, slot in _MASK_PATTERNS:
        # Never remask digits inside an already-created slot name.
        parts = re.split(r"(【[^】]+】)", masked)
        masked = "".join(part if part.startswith("【") else pattern.sub(
            lambda m, slot=slot: replacement(slot, m.group()), part) for part in parts)
    return masked


def _slot_names(template_text: str) -> List[Dict[str, str]]:
    names: List[Dict[str, str]] = []
    for name in re.findall(r"【([^【】]+)】", template_text):
        if name and all(item["name"] != name for item in names):
            names.append({"name": name, "description": ""})
    return names


def extract_templates(text: str, *, title_kind: str = "title") -> List[Dict[str, Any]]:
    """句式模板候选：正文句子掩码为槽位骨架；标题行单独成候选。"""
    candidates: List[Dict[str, Any]] = []
    seen: set = set()

    def add(template_text: str, kind: str, location: str) -> None:
        template_text = template_text.strip()
        if len(template_text) < _MIN_TEMPLATE_CHARS:
            return
        if "；" in template_text or "——" in template_text or ";" in template_text:
            return  # 模板不得带入被禁标点
        slots = _slot_names(template_text)
        if not slots or len(slots) > _MAX_SLOTS:
            return
        if template_text in seen:
            return
        seen.add(template_text)
        candidates.append(
            {
                "type": "template",
                "content": {
                    "text": template_text,
                    "kind": kind,
                    "slots": slots,
                    "source_title": "",
                    "source_location": location,
                },
            }
        )

    paragraphs = [p.strip() for p in re.split(r"\n\s*\n|\r\n\s*\r\n", text or "") if p.strip()]
    sentence_index = 0
    for paragraph in paragraphs:
        lines = [line.strip() for line in paragraph.splitlines() if line.strip()]
        for line in lines:
            # 标题行：Markdown 标题或无句末标点的短行
            heading = None
            if line.startswith("#"):
                heading = line.lstrip("#").strip()
            elif len(line) <= 30 and not re.search(r"[。！？!?\.]$", line) and len(line) >= 4:
                heading = line
            if heading:
                add(_mask_facts(heading), title_kind, f"标题行「{line[:20]}」")
                continue
            for _, _, sentence in source_sentences(line):
                if len(sentence) > USER_SEGMENT_MAX_CHARS:
                    continue
                sentence_index += 1
                add(_mask_facts(sentence), "body", f"第{sentence_index}句")
        if len(candidates) >= _MAX_TEMPLATES:
            break
    return candidates[:_MAX_TEMPLATES]


def extract_words(text: str) -> List[Dict[str, Any]]:
    """词语候选：CJK 连续段 2-4 字 n-gram 频次，过滤虚词与子串冗余。"""
    counts: Dict[str, int] = {}
    for run in re.findall(r"[\u4e00-\u9fff]{2,}", text or ""):
        for size in (2, 3, 4):
            for start in range(0, len(run) - size + 1):
                gram = run[start : start + size]
                if any(gram.startswith(ch) or gram.endswith(ch) for ch in _CONNECTIVE_HEADS):
                    continue
                if gram in _WORD_STOPWORDS:
                    continue
                counts[gram] = counts.get(gram, 0) + 1
    # 频次门槛 + 子串冗余剔除：更长的词频次不低于子串时丢弃子串
    kept = {gram: count for gram, count in counts.items() if count >= _MIN_WORD_COUNT}
    dropped: set = set()
    for gram in kept:
        for other in kept:
            if other != gram and len(other) > len(gram) and gram in other and kept[other] >= kept[gram] * 0.8:
                dropped.add(gram)
                break
    ranked = sorted(
        (item for item in kept.items() if item[0] not in dropped),
        key=lambda item: (-item[1], item[0]),
    )
    candidates = [
        {
            "type": "word",
            "content": {
                "term": term,
                "kind": "content",
                "gloss": f"资料中出现 {count} 次（自动提取，待确认）",
                "source_title": "",
                "source_location": f"出现 {count} 次",
            },
        }
        for term, count in ranked[:_MAX_WORDS]
    ]
    english = {}
    for term in re.findall(r"\b[A-Za-z][A-Za-z-]{2,}\b", text or ""):
        english[term] = english.get(term, 0) + 1
    for term, count in sorted(english.items(), key=lambda p: (-p[1], p[0])):
        if count >= 2 and len(candidates) < _MAX_WORDS:
            candidates.append({"type": "word", "content": {"term": term, "kind": "content",
                              "source_title": "", "source_location": f"出现 {count} 次",
                              "gloss": "原文完整词候选，待用户确认"}})
    return candidates


def extract_candidates(text: str, *, title_kind: str = "title") -> Dict[str, List[Dict[str, Any]]]:
    if not (text or "").strip():
        raise ExtractionError("资料文本为空，无法提取候选。")
    return {
        "templates": extract_templates(text, title_kind=title_kind),
        "words": extract_words(text),
    }


def extract_from_source(user_id: str, library_id: str, source_id: str,
                        *, title_kind: str = "title") -> Dict[str, Any]:
    """从文档资料库的 sources 记录提取候选并加入指定知识库（全部待确认）。"""
    from app.repositories import workspace_repository as store

    knowledge_base._get_library(user_id, library_id)  # 归属校验
    record = store.get("sources", source_id, user_id=user_id)
    if not record:
        raise ExtractionError("资料不存在或没有权限访问。")
    text = (record["payload"] or {}).get("text", "")
    source_title = (record["payload"] or {}).get("filename") or (record["payload"] or {}).get("title") or "未命名资料"
    return apply_candidates(user_id, library_id, extract_candidates(text, title_kind=title_kind),
                            source_title=source_title)


def apply_candidates(user_id: str, library_id: str, candidates: Dict[str, List[Dict[str, Any]]],
                     *, source_title: str = "粘贴文本") -> Dict[str, Any]:
    """候选写入知识库：一律 pending、created_via=extraction、来源随条目保存。"""
    added = {"templates": 0, "words": 0}
    for candidate in candidates.get("templates", []):
        content = {**candidate["content"], "source_title": source_title, "created_via": "extraction"}
        knowledge_base.add_item(user_id, library_id, "template", content, status="pending")
        added["templates"] += 1
    for candidate in candidates.get("words", []):
        content = {**candidate["content"], "source_title": source_title, "created_via": "extraction"}
        knowledge_base.add_item(user_id, library_id, "word", content, status="pending")
        added["words"] += 1
    return {"added": added, "source_title": source_title}
