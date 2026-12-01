"""链路编排：Writing Task → … → Final Text → Correction Memory

路由层只负责 HTTP 收发，链路顺序集中在这里，方便单独测试与替换实现。
"""

from typing import Any, Dict, Iterator, Tuple

from app.core.config import get_settings
from app.core.constants import DEFAULT_DISCOURSE_FUNCTION, SECTION_FUNCTION
from app.schemas.requests import CorrectionRequest, GenerateRequest
from app.services import (
    artifact_request,
    composition,
    correction_memory,
    digital_governance,
    fact_checker,
    genre_pack,
    kb_expression,
    language_engine,
    linter,
    llm_writer,
    logic_checker,
    planner,
    provenance,
    reviser,
    user_corpus,
)

# 这些类型值得让模型重写一轮；标点/格式由 reviser 机械修复，不触发 LLM 修复
_REPAIRABLE_TYPES = {"sentence", "defensive", "neologism", "negative_constraint", "fabrication", "logic"}


def discourse_function(section: str, pack: Dict[str, Any] | None = None) -> str:
    if pack:
        fn = pack.get("sections", {}).get(section, {}).get("discourse_function")
        if fn:
            return fn
    return SECTION_FUNCTION.get(section, DEFAULT_DISCOURSE_FUNCTION)


def _lint_section(
    text: str,
    domain: str,
    section: str,
    negative_constraints: list[str],
    language_rules: Dict[str, Any] | None,
    pack: Dict[str, Any],
    facts: str = "",
    topic: str = "",
) -> Dict[str, Any]:
    """规则检查 + 章节逻辑 + 事实核对，重算风险分。"""
    lint = linter.lint_text(
        text, domain, section, negative_constraints,
        language_rules=language_rules,
    )
    lint["issues"].extend(logic_checker.check_section_logic(text, section, pack=pack))
    lint["issues"].extend(fact_checker.check(digital_governance.fact_text(text, pack), facts, topic=topic))
    lint["issues"].extend(digital_governance.check(text, pack, facts))
    lint["risk_score"] = linter.risk_score(lint["issues"], lint["counts"], language_rules=language_rules)
    return lint


def _plan_and_retrieve(
    topic: str,
    section: str,
    facts: str,
    domain: str,
    structure: str,
    pack: Dict[str, Any],
) -> tuple[Dict[str, Any] | None, list[str], list]:
    """前置阶段：语言规则、逻辑任务规划与语料检索（run_section_chain 与流式共用）。"""
    language_rules = genre_pack.language_rules(pack)
    logic = planner.plan(section, structure, pack=pack)
    terms = user_corpus.extract_terms(topic, facts)
    hits = language_engine.retrieve(domain, section, query_terms=terms, genre=pack.get("genre", ""))
    return language_rules, logic, hits


def _finalize_section(
    *,
    topic: str,
    section: str,
    domain: str,
    facts: str,
    negative_constraints: list[str],
    pack: Dict[str, Any],
    language_rules: Dict[str, Any] | None,
    logic: list[str],
    hits: list,
    draft_info: Dict[str, Any],
    kb_mode: bool = False,
    composed: Dict[str, Any] | None = None,
    parsed: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    """后置阶段：lint →（修复循环）→ revise → 结果组装（与流式共用）。

    知识库受控模式（kb_mode）：初稿已由模板回配解析过滤——未匹配行不进入
    正文，缺口与未匹配如实报告；修复循环不适用（受控填槽不可自由重写），
    版本与来源映射随结果返回。"""
    draft = draft_info["text"]
    lint = _lint_section(draft, domain, section, negative_constraints, language_rules, pack, facts=facts, topic=topic)

    # 迭代 2：诊断反馈修复循环（只作用于模型稿；模板稿的机械问题由 reviser 处理）
    repair_rounds = 0
    max_rounds = get_settings().llm_max_repair_rounds
    while (
        not kb_mode and draft_info["source"] == "llm"
        and repair_rounds < max_rounds and _needs_repair(lint["issues"])
    ):
        repair = llm_writer.repair_draft(
            draft, lint["issues"],
            facts=facts, section=section, domain=domain,
            negative_constraints=negative_constraints, pack=pack,
        )
        if repair.get("llm_error"):
            draft_info["llm_error"] = repair["llm_error"]
            break
        draft = repair["text"]
        repair_rounds += 1
        lint = _lint_section(draft, domain, section, negative_constraints, language_rules, pack, facts=facts, topic=topic)
    draft_info["repair_rounds"] = repair_rounds
    # draft_lint 对应初稿（修复循环的依据），保留以供追溯
    draft_lint = lint

    final_text = draft if kb_mode else reviser.revise(draft, section, negative_constraints, language_rules=language_rules)
    # 终稿重检查（建议制 2.0）：修订会替换标点/用词，报告必须对应当前文字——
    # 对 final_text 重新执行全部检查，编辑器与导出的批注位置不再漂移。
    lint = _lint_section(final_text, domain, section, negative_constraints, language_rules, pack, facts=facts, topic=topic)
    result: Dict[str, Any] = {
        "logic_plan": logic,
        "discourse_function": discourse_function(section, pack=pack),
        "corpus_hits": hits,
        "draft": draft,
        "draft_source": draft_info["source"],
        "repair_rounds": repair_rounds,
        "lint": lint,
        "draft_lint": draft_lint,
        "final_text": final_text,
        # 迭代 2：基于成稿与语料片段的真实重合归因（决策 32）
        "provenance": provenance.provenance(final_text, hits),
        # v0.2：只展示请求，不自动生成（补充规划第十章第 5 条）
        "artifact_requests": artifact_request.detect_artifact_requests(topic, section, facts),
    }
    if draft_info.get("llm_error"):
        result["llm_error"] = draft_info["llm_error"]
    if pack.get('_writing_skill'):
        result['writing_skill'] = pack['_writing_skill']
    if kb_mode and composed is not None:
        # 第一部分改造：分层版本随稿记录（历史任务可追溯），来源映射可见交付
        result["rule_versions"] = composed["versions"]
        result["source_mapping"] = (parsed or {}).get("source_mapping", [])
        result["kb_gaps"] = (parsed or {}).get("gaps", [])
        result["kb_unmatched"] = (parsed or {}).get("unmatched", [])
        result["kb_complete"] = bool((parsed or {}).get("complete"))
        result["kb_libraries"] = composed["kb_context"].get("libraries", [])
        if not final_text:
            result["kb_gaps"].append("未取得符合已确认原句式的正文")
    return result


def _kb_prepare(
    category_id: str,
    section: str,
    document_type: str,
    facts: str,
    extra_library_ids: list[str] | None,
    other_section_facts: tuple[str, ...] = (),
) -> tuple[Dict[str, Any], Dict[str, Any]]:
    """知识库受控模式前置：分层提示词组合 + 受控填槽块（含空库门禁）。"""
    from app.core import request_context

    user_id = request_context.require_user_id()
    composed = composition.compose(
        user_id, category_id, section=section, extra_library_ids=extra_library_ids
    )
    expected_genre = {"academic_paper": "academic", "policy_report": "academic", "media_article": "media",
                      "institution_publicity": "institutional"}.get(document_type)
    if composed["category"]["genre_id"] != expected_genre:
        raise kb_expression.KBGapError("写作文体与细分类不一致，请重新选择。")
    kb_info = composition.build_kb_block(composed, section, document_type, facts, other_section_facts)
    system_layers = [
        *composed["system_layers"],
        composed["genre_block"],
        composed["category_block"],
        *composed["section_layers"],
    ]
    return composed, {"system_layers": system_layers, **kb_info}


def run_section_chain(
    topic: str,
    section: str,
    domain: str,
    facts: str,
    negative_constraints: list[str],
    document_type: str = "academic_paper",
    structure: str = "",
    pack: Dict[str, Any] | None = None,
    writing_skill: dict | None = None,
    category_id: str = "",
    extra_library_ids: list[str] | None = None,
    other_section_facts: tuple[str, ...] = (),
) -> Dict[str, Any]:
    """执行单章写作链路：plan → retrieve → draft → lint → (repair) → revise。

    v0.6 起供 Academic Write 逐章复用。
    迭代 2：模型稿若仍有可修复违规（句式/防御性/造词/负面词/疑似编造/章节逻辑），
    把诊断作为反馈让模型重写，最多 LW_LLM_MAX_REPAIR_ROUNDS 轮；修复失败或
    轮数用尽时保留当前稿，剩余问题如实进入 lint 报告，不隐瞒。
    第一部分改造：category_id 非空时进入知识库受控填槽模式——正文每句必须
    采用已确认模板填槽，逐句回配核验并交付来源映射；空库或缺模板停止生成。
    """
    if pack is None:
        pack = genre_pack.load_pack(document_type)
    pack = digital_governance.apply(pack, writing_skill, topic, enforce=True)
    if not category_id:
        raise kb_expression.KBGapError("新写作必须选择细分类并使用已确认知识库。")
    kb_mode = True
    composed: Dict[str, Any] | None = None
    kb_info: Dict[str, Any] | None = None
    if kb_mode:
        composed, kb_info = _kb_prepare(category_id, section, document_type, facts, extra_library_ids, other_section_facts)
    language_rules, logic, hits = _plan_and_retrieve(topic, section, facts, domain, structure, pack)
    hits = [{"phrase": t["text"], "source": t.get("source_title", "")}
            for t in kb_expression.templates_for_section(composed["kb_context"]["templates"], facts, other_section_facts)]
    # 迭代 1 LLM 壳：按配置选择模型稿或模板稿；产出必须继续走规则链，不绕过
    draft_info = llm_writer.write_draft(
        topic,
        section,
        facts,
        hits,
        logic_tasks=logic,
        negative_constraints=negative_constraints,
        pack=pack,
        domain=domain,
        system_layers=kb_info["system_layers"] if kb_info else None,
        kb_block=kb_info["block"] if kb_info else "",
    )
    parsed: Dict[str, Any] | None = None
    if kb_mode:
        composed_kb = composed["kb_context"]
        parsed = kb_expression.parse_controlled_output(
            draft_info["text"], kb_info["numbered_templates"], kb_info["words"],
            composed_kb["libraries"],
            fact_slots=kb_info["fact_slots"], facts_text=facts,
        )
        # 未匹配行不进入正文（不得伪装通过）；正文只保留回配成功的句子
        draft_info = {**draft_info, "text": parsed["body"], "kb_parsed": parsed}
    return _finalize_section(
        topic=topic,
        section=section,
        domain=domain,
        facts=facts,
        negative_constraints=negative_constraints,
        pack=pack,
        language_rules=language_rules,
        logic=logic,
        hits=hits,
        draft_info=draft_info,
        kb_mode=kb_mode,
        composed=composed,
        parsed=parsed,
    )


def stream_section_chain(
    topic: str,
    section: str,
    domain: str,
    facts: str,
    negative_constraints: list[str],
    document_type: str = "academic_paper",
    structure: str = "",
    pack: Dict[str, Any] | None = None,
    writing_skill: dict | None = None,
    category_id: str = "",
    extra_library_ids: list[str] | None = None,
) -> Iterator[Tuple[str, Dict[str, Any]]]:
    """流式版单章链路：产出 (event, payload) 序列，供 /generate/stream 逐帧下发。

    事件：plan（前置阶段结果）→ [draft_start → draft_delta…] → final（与
    run_section_chain 返回值完全一致的完整结果）。draft 分片仅在 LLM 启用且
    llm_max_repair_rounds == 0 时下发——修复循环可能整体替换文本，流式半截稿
    会误导；其余配置退化为 plan + final 两个事件，链路内部与 run_section_chain
    完全一致（含修复循环）。知识库受控模式必须整稿回配核验，不逐字下发。
    """
    settings = get_settings()
    if pack is None:
        pack = genre_pack.load_pack(document_type)
    pack = digital_governance.apply(pack, writing_skill, topic, enforce=True)
    if not category_id:
        raise kb_expression.KBGapError("新写作必须选择细分类并使用已确认知识库。")
    kb_mode = True
    composed: Dict[str, Any] | None = None
    kb_info: Dict[str, Any] | None = None
    if kb_mode:
        composed, kb_info = _kb_prepare(category_id, section, document_type, facts, extra_library_ids)
    language_rules, logic, hits = _plan_and_retrieve(topic, section, facts, domain, structure, pack)
    hits = [{"phrase": t["text"], "source": t.get("source_title", "")}
            for t in composed["kb_context"]["templates"]]
    yield "plan", {
        "logic_plan": logic,
        "discourse_function": discourse_function(section, pack=pack),
        "corpus_hits": hits,
    }

    can_stream = settings.llm_enabled and settings.llm_max_repair_rounds == 0 and not kb_mode
    if not can_stream:
        draft_info = llm_writer.write_draft(
            topic,
            section,
            facts,
            hits,
            logic_tasks=logic,
            negative_constraints=negative_constraints,
            pack=pack,
            domain=domain,
            system_layers=kb_info["system_layers"] if kb_info else None,
            kb_block=kb_info["block"] if kb_info else "",
        )
        parsed: Dict[str, Any] | None = None
        if kb_mode:
            parsed = kb_expression.parse_controlled_output(
                draft_info["text"], kb_info["numbered_templates"], kb_info["words"],
                composed["kb_context"]["libraries"],
                fact_slots=kb_info["fact_slots"], facts_text=facts,
            )
            draft_info = {**draft_info, "text": parsed["body"], "kb_parsed": parsed}
        yield "final", _finalize_section(
            topic=topic,
            section=section,
            domain=domain,
            facts=facts,
            negative_constraints=negative_constraints,
            pack=pack,
            language_rules=language_rules,
            logic=logic,
            hits=hits,
            draft_info=draft_info,
            kb_mode=kb_mode,
            composed=composed,
            parsed=parsed,
        )
        return

    yield "draft_start", {}
    draft_info: Dict[str, Any] | None = None
    for event in llm_writer.stream_draft(
        topic,
        section,
        facts,
        hits,
        logic_tasks=logic,
        negative_constraints=negative_constraints,
        pack=pack,
        domain=domain,
    ):
        if event["type"] == "delta":
            yield "draft_delta", {"text": event["text"]}
        else:
            draft_info = event["draft_info"]
    if draft_info is None:
        # stream_draft 保证恰好一个 done；走到这里说明异常结束，按失败处理
        raise ValueError("流式初稿未正常完成")
    yield "final", _finalize_section(
        topic=topic,
        section=section,
        domain=domain,
        facts=facts,
        negative_constraints=negative_constraints,
        pack=pack,
        language_rules=language_rules,
        logic=logic,
        hits=hits,
        draft_info=draft_info,
    )


def _needs_repair(issues: list) -> bool:
    return any(issue.get("type") in _REPAIRABLE_TYPES for issue in issues)


def run_pipeline(req: GenerateRequest) -> Dict[str, Any]:
    """执行完整写作链路，返回可解释的中间过程与最终文本。"""
    pack = genre_pack.load_pack(req.document_type)
    return run_section_chain(
        req.topic, req.section, req.domain, req.facts,
        req.negative_constraints, req.document_type, req.structure, pack=pack,
        writing_skill=req.writing_skill.model_dump(mode='json') if req.writing_skill else None,
        category_id=req.category_id,
        extra_library_ids=req.extra_library_ids,
    )


def run_correction(req: CorrectionRequest) -> Dict[str, Any]:
    return correction_memory.learn_correction(req.original, req.edited, req.context or "")
