"""服务层 — LLM Writer：按配置用模型写初稿，失败或禁用时降级到模板稿。

定位（docs/HANDOFF.md 第 6.1 节）：LLM 是写作者，规则引擎是编辑和质检。
本模块只打通「提示词 → 生成 → 回到规则链」的最小链路；多轮修复循环与
事实校验属于迭代 2。红线：

- 生成结果必须继续走 linter / logic_checker / reviser（pipeline 中天然如此）；
- LLM 不可用或未启用时回退模板稿，且必须显式标注来源，不静默降级；
- 提示词只包含用户 facts / 章节任务 / 语料示例 / 禁用表达，不包含密钥；
- 模型输出中的事实与数值是否忠于 facts，迭代 2 做校验，当前靠规则链兜底。
"""

import logging
import time
from typing import Any, Dict, Iterator, List, Optional

from app.core.config import get_settings
from app.services import digital_governance, drafter, llm_client, writer_profile
from app.services.llm_client import LLMClient, LLMError

logger = logging.getLogger("logicwriter.llm")

_TEMPERATURE = 0.7
_MAX_EXAMPLES = 5

_SYSTEM_PROMPT = (
    "你是中文写作助手，按用户给定的逻辑任务起草一个章节的正文。"
    "只允许使用用户提供的「可用事实」中的事实与数值，不得编造任何数据、引用或实验结果；"
    "可用事实为空时只做定性表述，不得虚构数字。"
    "材料没有提供的研究步骤、上级政策、对象范围、变量、参考文献和结论，不得为了满足章节要求而补写。"
    "章节要求缺少材料时，省略对应部分。事实较少时写成简短段落，不扩写假设为事实。"
    "未提供文献时，不得声称现有研究集中于某方面、关注不足、与已有研究一致。"
    "未提供政策文件时，不得声称上级作出要求或部署。未提供变量定义时，不得声称已确定定义。"
    "输出纯文本正文：不要 Markdown 标记、不要标题、不要解释和客套话。"
)


def _forbidden_expressions(
    section: str, domain: str, negative_constraints: List[str], pack: Optional[Dict[str, Any]]
) -> List[str]:
    """汇集提示词中的禁用表达：章节 forbidden_patterns 说明、可疑词表、用户负面条件。"""
    forbidden: List[str] = []
    if pack:
        for rule in pack.get("sections", {}).get(section, {}).get("forbidden_patterns", []):
            message = rule.get("message")
            if message:
                forbidden.append(message)
        language = pack.get("language", {})
        suspicious = language.get("suspicious_terms", {})
        for term in suspicious.get(domain, suspicious.get("general_academic", [])):
            if term not in language.get('preserve_expressions', []):
                forbidden.append(term)
    for constraint in negative_constraints:
        if constraint:
            forbidden.append(constraint)
    # 去重保序
    seen: set = set()
    unique = []
    for item in forbidden:
        if item not in seen:
            seen.add(item)
            unique.append(item)
    return unique


def build_messages(
    topic: str,
    section: str,
    facts: str,
    hits: List[Dict[str, Any]],
    logic_tasks: List[str],
    negative_constraints: List[str],
    pack: Optional[Dict[str, Any]] = None,
    domain: str = "general_academic",
    system_layers: Optional[List[str]] = None,
    user_blocks: Optional[List[str]] = None,
    kb_block: str = "",
) -> List[Dict[str, str]]:
    """提示词：主题、章节目的与写作要求（来自 pack）、逻辑任务、facts、语料示例、禁用表达。

    第一部分改造新增三个可选参数（旧调用行为不变）：
    - system_layers：分层系统要求（事实策略、知识库表达约束、通用表达、
      标题/结构/排版/公式等），追加在内置红线之后，先于 skill 规则；
    - user_blocks：文体基础与细分类提示词块，置于 user 消息最前；
    - kb_block：知识库受控填槽块（模板编号清单 + 词表 + 事实槽值 + 输出
      纪律），启用时语料示例段省略（受控模式下「参考表达」会诱导自由写作）。
    """
    section_meta = (pack or {}).get("sections", {}).get(section, {}) or {}
    section_name = section_meta.get("label") or section
    parts: List[str] = [f"写作主题：{topic}", f"章节：{section_name}"]
    if section_meta.get("purpose"):
        parts.append(f"本章目的：{section_meta['purpose']}")
    if section_meta.get("writing_prompt"):
        parts.append(f"写作要求：{section_meta['writing_prompt']}")
    if logic_tasks:
        parts.append("本章逻辑任务：\n" + "\n".join(f"- {t}" for t in logic_tasks))
    if user_blocks:
        parts = [*user_blocks, *parts]
    facts_stripped = (facts or "").strip()
    if facts_stripped:
        parts.append("可用事实（除此之外不得引入任何数值或实体）：\n" + facts_stripped)
    else:
        parts.append("可用事实：（无——不要编造任何数据）")
    if kb_block:
        parts.append(
            "在受控写作中，章节任务仅在本次任务明确要求或有材料支持时适用。"
            "只写已支持的内容。未要求的组间比较、比例推算和结论扩写属于可选项，不列为缺口。"
            "明确要求但无法证实的内容才列缺口，不写入正文。"
        )
        parts.append(kb_block)
    else:
        examples = [h["phrase"] for h in hits if h.get("phrase")][:_MAX_EXAMPLES]
        if examples:
            parts.append("参考表达（仅作风格示例，不要照抄其中事实）：\n" + "\n".join(f"- {e}" for e in examples))
    forbidden = _forbidden_expressions(section, domain, negative_constraints, pack)
    if forbidden:
        parts.append("禁用表达（出现即违规）：\n" + "\n".join(f"- {f}" for f in forbidden))
    # 迭代 3：用户纠错偏好进提示词；无纠错历史时 prompt_guidance 为空串、整段省略
    guidance = writer_profile.prompt_guidance((pack or {}).get("genre", ""))
    if guidance:
        parts.append("用户历史纠错（供参考，优先级低于本章事实与逻辑任务）：\n" + guidance)
    system_prompt = _SYSTEM_PROMPT
    if system_layers:
        system_prompt += "\n" + "\n\n".join(system_layers)
    system_prompt += ('\n' + digital_governance.prompt(pack) if pack and pack.get('_writing_skill') else '')
    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": "\n\n".join(parts)},
    ]


def _template_draft(topic: str, section: str, facts: str, hits: List[Dict[str, Any]]) -> str:
    return drafter.draft_text(topic, section, facts, hits)


def write_draft(
    topic: str,
    section: str,
    facts: str,
    hits: List[Dict[str, Any]],
    logic_tasks: List[str],
    negative_constraints: List[str],
    pack: Optional[Dict[str, Any]] = None,
    domain: str = "general_academic",
    system_layers: Optional[List[str]] = None,
    user_blocks: Optional[List[str]] = None,
    kb_block: str = "",
) -> Dict[str, Any]:
    """按配置选择 LLM 或模板产出初稿。返回 {text, source, llm_error?}。

    - 未启用：模板稿，source="template"（与既有行为完全一致）；
    - 启用且成功：模型稿，source="llm"；
    - 启用但失败（含未配置完整）：回退模板稿，source="template" 并带 llm_error，
      绝不静默——调用方把 llm_error 一并返回给前端。
    受控填槽（kb_block 非空）时不降级模板稿：自由模板稿会破坏「只填已确认
    模板」的约束，改为抛出 KBGapError，由调用方提示用户。
    """
    settings = get_settings()
    if not settings.llm_enabled:
        if kb_block:
            from app.services.kb_expression import KBGapError

            raise KBGapError(
                "知识库受控填槽写作需要启用模型服务：模板填槽要求逐句核验，不能由自由模板稿替代。"
                "请启用模型，或在资料获取页使用已确认原句式手动填槽。",
                gaps=["模型服务未启用，受控填槽无法执行"],
            )
        return {"text": _template_draft(topic, section, facts, hits), "source": "template"}

    messages = build_messages(
        topic, section, facts, hits, logic_tasks, negative_constraints, pack=pack, domain=domain,
        system_layers=system_layers, user_blocks=user_blocks, kb_block=kb_block,
    )
    try:
        client = get_client()
        result = client.complete(
            messages, max_tokens=settings.llm_max_tokens, temperature=_TEMPERATURE
        )
    except LLMError as exc:
        logger.warning("llm_fallback_to_template", extra={"event": "llm_fallback", "code": exc.code})
        if kb_block:
            return {"text": "", "source": "blocked", "llm_error": {"code": exc.code, "message": exc.message}}
        return {
            "text": _template_draft(topic, section, facts, hits),
            "source": "template",
            "llm_error": {"code": exc.code, "message": exc.message},
        }
    if not result.text.strip():
        if kb_block:
            return {"text": "", "source": "blocked", "llm_error": {"code": "empty_response", "message": "模型返回了空内容"}}
        # 服务返回了空文本：视为失败而不是把空稿送进规则链
        logger.warning("llm_fallback_to_template", extra={"event": "llm_fallback", "code": "empty_response"})
        return {
            "text": _template_draft(topic, section, facts, hits),
            "source": "template",
            "llm_error": {"code": "empty_response", "message": "模型返回了空内容"},
        }
    return {
        "text": result.text,
        "source": "llm",
        "model": result.model,
        "usage": result.usage,
        "latency_ms": result.latency_ms,
    }


def stream_draft(
    topic: str,
    section: str,
    facts: str,
    hits: List[Dict[str, Any]],
    logic_tasks: List[str],
    negative_constraints: List[str],
    pack: Optional[Dict[str, Any]] = None,
    domain: str = "general_academic",
    system_layers: Optional[List[str]] = None,
    user_blocks: Optional[List[str]] = None,
    kb_block: str = "",
) -> Iterator[Dict[str, Any]]:
    """stream 版 write_draft：产出 {"type": "delta", "text"} 与 {"type": "done", "draft_info"}。

    降级契约与 write_draft 完全一致（不隐瞒）：
    - 未启用：单个 done，模板稿，无分片；
    - LLMError（首个分片前或流中）：模板稿 + llm_error——已下发的分片由
      调用方用 done 里的完整模板稿整体覆盖；
    - 空响应：模板稿 + llm_error(empty_response)。
    done 的 draft_info 形状与 write_draft 返回值相同。
    """
    settings = get_settings()
    if not settings.llm_enabled:
        yield {"type": "done", "draft_info": {"text": _template_draft(topic, section, facts, hits), "source": "template"}}
        return

    messages = build_messages(
        topic, section, facts, hits, logic_tasks, negative_constraints, pack=pack, domain=domain,
        system_layers=system_layers, user_blocks=user_blocks, kb_block=kb_block,
    )
    result = None
    try:
        client = get_client()
        for event in client.stream_complete(messages, max_tokens=settings.llm_max_tokens, temperature=_TEMPERATURE):
            if event.type == "delta":
                yield {"type": "delta", "text": event.text}
            else:
                result = event.result
    except LLMError as exc:
        logger.warning("llm_fallback_to_template", extra={"event": "llm_fallback", "code": exc.code})
        yield {
            "type": "done",
            "draft_info": {
                "text": _template_draft(topic, section, facts, hits),
                "source": "template",
                "llm_error": {"code": exc.code, "message": exc.message},
            },
        }
        return
    if result is None or not result.text.strip():
        # 服务返回了空文本：视为失败而不是把空稿送进规则链
        logger.warning("llm_fallback_to_template", extra={"event": "llm_fallback", "code": "empty_response"})
        yield {
            "type": "done",
            "draft_info": {
                "text": _template_draft(topic, section, facts, hits),
                "source": "template",
                "llm_error": {"code": "empty_response", "message": "模型返回了空内容"},
            },
        }
        return
    yield {
        "type": "done",
        "draft_info": {
            "text": result.text,
            "source": "llm",
            "model": result.model,
            "usage": result.usage,
            "latency_ms": result.latency_ms,
        },
    }


def build_repair_messages(
    text: str,
    issues: List[Dict[str, Any]],
    facts: str,
    negative_constraints: List[str],
    pack: Optional[Dict[str, Any]] = None,
    domain: str = "general_academic",
    section: str = "",
    system_layers: Optional[List[str]] = None,
    user_blocks: Optional[List[str]] = None,
    kb_block: str = "",
) -> List[Dict[str, str]]:
    """修复提示词：原文 + 逐条诊断（含建议）+ facts 与禁用表达重申。

    第一部分改造：修复沿用与初稿一致的分层系统要求与知识库受控填槽块
    （生成、检查、修改、修复使用一致的规则版本）。"""
    issue_lines: List[str] = []
    for idx, issue in enumerate(issues, start=1):
        line = f"{idx}. {issue['message']}"
        if issue.get("suggestion"):
            line += f"（建议：{issue['suggestion']}）"
        issue_lines.append(line)
    issue_block = "\n".join(issue_lines)
    parts = [
        "以下文本违反了写作规则，请逐条修正后输出完整修正稿：\n" + issue_block,
        "原文本（在此基础上修改，不要推倒重来）：\n" + text,
    ]
    if user_blocks:
        parts = [*user_blocks, *parts]
    facts_stripped = (facts or "").strip()
    if facts_stripped:
        parts.append("可用事实（修正稿中的数值与实体仍必须来自这里，不得新增）：\n" + facts_stripped)
    else:
        parts.append("可用事实：（无——不得引入任何数值或实体）")
    if kb_block:
        parts.append(kb_block)
    forbidden = _forbidden_expressions(section, domain, negative_constraints, pack)
    if forbidden:
        parts.append("禁用表达（修正稿中同样不得出现）：\n" + "\n".join(f"- {f}" for f in forbidden))
    # 迭代 3：修正稿同样遵守用户纠错偏好；无纠错历史时整段省略
    guidance = writer_profile.prompt_guidance((pack or {}).get("genre", ""))
    if guidance:
        parts.append("用户历史纠错（修正稿同样遵守）：\n" + guidance)
    system_prompt = _SYSTEM_PROMPT
    if system_layers:
        system_prompt += "\n" + "\n\n".join(system_layers)
    system_prompt += ('\n' + digital_governance.prompt(pack) if pack and pack.get('_writing_skill') else '')
    system_prompt += " 这是修订任务：按意见逐条修正给定文本，保持原意与结构；只输出修正后的完整正文，不要解释。"
    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": "\n\n".join(parts)},
    ]


def repair_draft(
    text: str,
    issues: List[Dict[str, Any]],
    *,
    facts: str,
    section: str,
    domain: str,
    negative_constraints: List[str],
    pack: Optional[Dict[str, Any]] = None,
    system_layers: Optional[List[str]] = None,
    user_blocks: Optional[List[str]] = None,
    kb_block: str = "",
) -> Dict[str, Any]:
    """按诊断反馈让模型重写一轮。失败时保留原稿并带 llm_error，不静默。

    返回 {text, source, llm_error?}；source 恒为 "llm"（修复只发生在模型稿上）。
    """
    settings = get_settings()
    messages = build_repair_messages(
        text, issues, facts,
        negative_constraints=negative_constraints,
        pack=pack, domain=domain, section=section,
        system_layers=system_layers, user_blocks=user_blocks, kb_block=kb_block,
    )
    try:
        client = get_client()
        result = client.complete(
            messages, max_tokens=settings.llm_max_tokens, temperature=_TEMPERATURE
        )
    except LLMError as exc:
        logger.warning("llm_repair_failed", extra={"event": "llm_repair_failed", "code": exc.code})
        return {"text": text, "source": "llm", "llm_error": {"code": exc.code, "message": exc.message}}
    if not result.text.strip():
        logger.warning("llm_repair_failed", extra={"event": "llm_repair_failed", "code": "empty_response"})
        return {"text": text, "source": "llm", "llm_error": {"code": "empty_response", "message": "模型返回了空内容"}}
    return {"text": result.text, "source": "llm"}


# ---- 客户端获取（进程内缓存；测试可整体替换） ----

_client: Optional[LLMClient] = None


def get_client() -> LLMClient:
    """返回缓存的品牌无关客户端。测试可 monkeypatch 本函数。"""
    global _client
    if _client is None:
        _client = llm_client.build_client(get_settings())
    return _client


def reset_client() -> None:
    """丢弃缓存的客户端（配置变更或测试后调用）。"""
    global _client
    _client = None


def status() -> Dict[str, Any]:
    """/api/llm/status 的负载：不返回密钥，也不返回完整 base_url。

    用量口径自多用户版起按当前登录用户计（daily_tokens_used / daily_token_limit
    为该用户当日数值）；全局合计另以 global_* 字段给出（管理员兜底额度）。
    """
    from app.core import request_context
    from app.repositories import user_repository, workspace_repository
    from app.services import quota

    settings = get_settings()
    enabled = bool(settings.llm_enabled)
    base_url = llm_client.resolve_base_url(settings)
    configured = enabled and bool(settings.llm_model) and bool(base_url)
    uid = request_context.current_user_id()
    user = user_repository.by_id(uid) if uid else None
    today = time.strftime("%Y-%m-%d")
    info: Dict[str, Any] = {
        "enabled": configured,
        "provider": settings.llm_provider,
        "model": settings.llm_model,
        "daily_tokens_used": workspace_repository.usage(today, uid) if uid else workspace_repository.usage_all(today),
        "daily_token_limit": quota.limit_for_user(user),
        "global_tokens_used": workspace_repository.usage_all(today),
        "global_token_limit": settings.llm_daily_token_limit,
    }
    if enabled and not configured:
        info["config_hint"] = "LW_LLM_ENABLED 已开启，但 LW_LLM_MODEL 或 LW_LLM_BASE_URL 未配置完整"
    return info
