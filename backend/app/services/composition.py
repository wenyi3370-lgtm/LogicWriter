"""运行时提示词组合（第一部分改造第三节）：按适用范围分层加载并记录版本。

组合顺序（v0.4 composition_order）：
policy（系统事实）→ knowledge_expression（知识库表达约束）→ common_expression
（通用表达）→ title_policy → structure_policy → document_format → formula_policy
→ abstract_policy → genre（文体基础）→ category（细分类）。

- 锁定层（policy / knowledge_expression / 标题 / 结构 / 排版 / 公式 / 摘要 /
  逐句来源）一律取官方版本，用户副本不可绕过；
- 通用表达与文体、细分类提示词取用户当前生效版本（个人副本优先，否则官方
  绑定版本）；
- 全部分层版本写入 rule_versions，随任务与结果保存，历史任务可追溯。

未选择细分类的旧任务走既有链路（llm_writer 的内置提示词），保持旧行为。
"""

from typing import Any, Dict, List, Optional

from app.services import genre_catalog, kb_expression, prompt_versions


class CompositionError(ValueError):
    pass


def _layer_text(layer_id: str) -> str:
    payload = prompt_versions.layer_payload(layer_id)
    if not payload:
        return ""
    if "text" in payload:
        return payload["text"]
    if "rules" in payload:
        rules = payload["rules"]
        if rules and isinstance(rules[0], dict):
            return "\n".join(rule.get("text", "") for rule in rules)
        return "\n".join(str(rule) for rule in rules)
    return ""


def _layer_version(layer_id: str) -> str:
    return prompt_versions.layer_version(layer_id)


def compose(user_id: str, category_id: str,
            section: str = "",
            extra_library_ids: Optional[List[str]] = None,
            kb_context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """组合当前任务生效的提示词分层，返回 {system_layers, section_layers,
    versions, category}。

    system_layers：所有任务共用的系统级要求（事实策略、知识库表达约束、
    通用表达规则）；section_layers：按章节类型附加（摘要五项、标题模板、
    过渡段、排版与公式）。
    """
    category = genre_catalog.get_category(user_id, category_id)
    genre_id = category["genre_id"]

    genre_prompt = prompt_versions.active_prompt(user_id, "genre", genre_id)
    category_prompt = prompt_versions.active_prompt(user_id, "category", category["id"])
    common = prompt_versions.active_prompt(user_id, "common_expression", "common_expression")
    common_text = _format_common_expression(common["active"].get("text", ""))

    system_layers: List[str] = [
        ("【系统事实与引用要求（不可关闭）】\n" + _layer_text("fact_and_citation_policy")),
        ("【知识库原句式与词语约束（不可关闭）】\n" + _layer_text("knowledge_bound_expression")),
    ]
    if common_text:
        system_layers.append("【通用表达规则】\n" + common_text)

    section_layers: List[str] = []
    is_academic = genre_id == "academic"
    # 标题模板要求适用于全部文体（v0.4 title_policy）
    section_layers.append("【标题规则】\n" + _layer_text("knowledge_bound_titles"))
    if is_academic:
        section_layers.append("【章节与过渡段规则】\n" + _layer_text("academic_transitions"))
    if is_academic and section == "abstract":
        section_layers.append("【摘要五项规则】\n" + _layer_text("academic_abstract"))
    # 排版与公式只在 Word 交付时执行，但模型需要知道交付要求（避免写排版说明）
    section_layers.append("【Word 交付格式】\n" + _layer_text("required_word_format"))
    section_layers.append("【数学公式要求】\n" + _layer_text("mathtype_required"))

    versions: Dict[str, Any] = {
        "policy": _layer_version("fact_and_citation_policy"),
        "knowledge_expression": _layer_version("knowledge_bound_expression"),
        "common_expression": common["active"].get("version", ""),
        "common_expression_source": "user_copy" if common.get("using_user_copy") else "official",
        "title_policy": _layer_version("knowledge_bound_titles"),
        "structure_policy": _layer_version("academic_transitions"),
        "document_format": _layer_version("required_word_format"),
        "formula_policy": _layer_version("mathtype_required"),
        "traceability": _layer_version("visible_sentence_and_vocabulary_sources"),
        "abstract_policy": _layer_version("academic_abstract"),
        "genre_prompt": {"id": genre_prompt["active"].get("version", ""), "scope": genre_id,
                         "official": genre_prompt["official"].get("version", "")},
        "category_prompt": {"id": category_prompt["active"].get("version", ""), "scope": category["id"],
                            "official": category_prompt["official"].get("version", "")},
    }

    genre_block = "【文体基础提示词（用户当前生效版本）】\n" + genre_prompt["active"]["text"]
    category_block = "【细分类提示词（用户当前生效版本）】\n" + category_prompt["active"]["text"]
    if not category["official"] and not category_prompt["using_user_copy"]:
        category_block = "【自建细分类】沿用所属文体基础提示词。"

    if kb_context is None:
        from app.services import knowledge_base

        kb_context = knowledge_base.confirmed_context(user_id, category_id, extra_library_ids)
    versions["kb_libraries"] = kb_context.get("libraries", [])

    return {
        "system_layers": system_layers,
        "section_layers": section_layers,
        "genre_block": genre_block,
        "category_block": category_block,
        "versions": versions,
        "category": category,
        "kb_context": kb_context,
    }


def _format_common_expression(text: str) -> str:
    """通用表达层：官方存 rules 列表，个人副本存纯文本；统一成条目文本。"""
    if not text:
        return ""
    return text


def kb_section_kind(section: str, document_type: str) -> str:
    """章节 → 知识库模板用途映射（正文 / 摘要 / 过渡段）。"""
    if document_type == "academic_paper" and section == "abstract":
        return "abstract"
    if section == "_transition":
        return "transition"
    return "body"


def build_kb_block(composed: Dict[str, Any], section: str, document_type: str,
                   facts: str, other_section_facts: tuple[str, ...] = ()) -> Dict[str, Any]:
    """受控填槽提示词块与前置门禁（空库/缺模板/缺词 → KBGapError）。"""
    kb_context = composed["kb_context"]
    kind = kb_section_kind(section, document_type)
    kind_label = {"abstract": "摘要", "transition": "过渡段"}.get(kind, "正文")
    templates = kb_expression.require_templates(
        kb_expression.templates_for_section(kb_context["templates"], facts, other_section_facts), kind, kind_label,
    )
    words = kb_expression.require_words(kb_context["words"])
    fact_slots = kb_expression.register_fact_slots(facts)
    block, numbered = kb_expression.build_generation_block(templates, words, fact_slots)
    return {
        "block": block,
        "numbered_templates": numbered,
        "fact_slots": fact_slots,
        "kind": kind,
        "words": words,
    }
