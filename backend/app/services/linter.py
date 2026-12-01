"""服务层 3/5 — Writing Linter：检查标点、格式残留、AI 句式、造词、防御性表达。

v1.1（迭代 1）：每个 issue 携带 rule_id / start / end / suggestion——
编辑器逐条接受/拒绝依赖位置信息（HANDOFF 第 5 节）。start/end 为
字符偏移（相对传入的 text），定位不到时为 None；suggestion 为可执行的
修改建议，无法机械给出时为 None。
"""

import hashlib
import re
from typing import Any, Dict, List, Optional, Tuple

from app.core.constants import (
    AI_PATTERNS,
    DEFAULT_DOMAIN,
    DEFENSIVE_PATTERNS,
    RISK_CEILING,
    RISK_PER_EM_DASH,
    RISK_PER_ISSUE,
    RISK_PER_SEMICOLON,
    SUSPICIOUS_TERMS,
)
from app.services import rule_registry

# 独占一行的 Markdown 标题、加粗、列表
_MARKDOWN_PATTERN = re.compile(r"(^|\n)\s{0,3}(#|\*\*|[-*]\s)")


def _locate(text: str, needle: str) -> Tuple[Optional[int], Optional[int]]:
    """子串定位；找不到返回 (None, None)。"""
    if not needle:
        return None, None
    idx = text.find(needle)
    if idx < 0:
        return None, None
    return idx, idx + len(needle)


def _first_char_span(text: str, chars: str) -> Tuple[Optional[int], Optional[int]]:
    """一组候选字符中最先出现者的位置。"""
    best = -1
    for ch in chars:
        idx = text.find(ch)
        if idx >= 0 and (best < 0 or idx < best):
            best = idx
    if best < 0:
        return None, None
    return best, best + 1


def _match_span(pattern: str, text: str) -> Tuple[Optional[int], Optional[int]]:
    match = re.search(pattern, text)
    if match is None:
        return None, None
    return match.start(), match.end()


def _short_hash(value: str) -> str:
    """进程无关的短指纹（内置 hash() 每次启动会变，不能用作 rule_id）。"""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:8]


def build_issue(
    issue_type: str,
    level: str,
    message: str,
    rule_id: str,
    span: Tuple[Optional[int], Optional[int]],
    suggestion: Optional[str] = None,
) -> Dict[str, Any]:
    start, end = span
    return {
        "type": issue_type,
        "level": level,
        "message": message,
        "rule_id": rule_id,
        "start": start,
        "end": end,
        "suggestion": suggestion,
    }


def _count_punctuation(text: str) -> Dict[str, int]:
    return {
        "quotation_marks": text.count("“") + text.count("”") + text.count('"'),
        "em_dash": text.count("——"),
        "semicolon": text.count("；") + text.count(";"),
        "markdown": len(_MARKDOWN_PATTERN.findall(text)),
    }


def _check_punctuation(
    text: str,
    counts: Dict[str, int],
    issues: List[Dict[str, Any]],
) -> None:
    """标点纪律（第一部分改造）：所有文体默认禁止破折号与分号，政策报告与
    数字治理模式不再有 allow 放行路径——pack 的 allow_* 标志一律忽略。
    破折号只认全角双破折号「——」，数学减号（- / −）不会被误判。"""
    if counts["quotation_marks"]:
        issues.append(
            build_issue(
                "punctuation",
                "warning",
                "检测到引号。默认只允许真实引用或正式术语使用引号。",
                "punctuation:quotation_marks",
                _first_char_span(text, "“”\""),
                "引号仅用于真实引用或正式术语，其余改写为普通表述",
            )
        )
    if counts["em_dash"]:
        issues.append(
            build_issue(
                "punctuation",
                "error",
                "检测到破折号。当前写作配置禁止使用破折号。",
                "punctuation:em_dash",
                _locate(text, "——"),
                "破折号改为逗号",
            )
        )
    if counts["semicolon"]:
        issues.append(
            build_issue(
                "punctuation",
                "error",
                "检测到分号。当前写作配置禁止使用分号。",
                "punctuation:semicolon",
                _first_char_span(text, "；;"),
                "分号改为句号",
            )
        )
    if counts["markdown"]:
        issues.append(
            build_issue(
                "format",
                "error",
                "检测到 Markdown 或列表残留。学术正文应输出规范纯文本。",
                "format:markdown_residue",
                _match_span(_MARKDOWN_PATTERN, text),
                "去除 Markdown 记号，输出规范纯文本",
            )
        )


def _check_sentence(text: str, issues: List[Dict[str, Any]]) -> None:
    for rule_id, pattern, message in AI_PATTERNS:
        span = _match_span(pattern, text)
        if span == (None, None):
            continue
        issues.append(
            build_issue(
                "sentence",
                "warning",
                message,
                f"sentence:{rule_id}",
                span,
                "改写为直接陈述，避免模板化句式",
            )
        )


def _check_defensive(text: str, section: str, issues: List[Dict[str, Any]]) -> None:
    # 局限性章节本身就在陈述边界，不算无必要限定
    if section == "limitations":
        return
    for pattern in DEFENSIVE_PATTERNS:
        if pattern not in text:
            continue
        issues.append(
            build_issue(
                "defensive",
                "warning",
                f"‘{pattern}’可能属于无必要防御性限定，当前章节通常无需主动加入。",
                f"defensive:{pattern}",
                _locate(text, pattern),
                f"将含「{pattern}」的句子改写为直接陈述；确认是研究边界时保留原文",
            )
        )


def check_negatives(text: str, negatives: List[str], issues: List[Dict[str, Any]]) -> None:
    """检查用户负面条件。issues 就地追加，可被其他服务复用。

    建议制：禁用词命中只报告并给改写建议，不自动删除（避免破坏语法）。
    """
    for constraint in negatives:
        if not constraint or constraint not in text:
            continue
        issues.append(
            build_issue(
                "negative_constraint",
                "error",
                f"命中用户禁用表达：{constraint}",
                f"negative:{constraint}",
                _locate(text, constraint),
                f"改写「{constraint}」所在的句子以避开该表达，保持句子完整",
            )
        )


def _risk_score(
    issues: List[Dict[str, Any]],
    counts: Dict[str, int],
) -> int:
    # 第一部分改造：破折号与分号在所有文体一律计入风险，不再有 allow 放行。
    return min(
        RISK_CEILING,
        len(issues) * RISK_PER_ISSUE + counts["em_dash"] * RISK_PER_EM_DASH + counts["semicolon"] * RISK_PER_SEMICOLON,
    )


def risk_score(
    issues: List[Dict[str, Any]],
    counts: Dict[str, int],
    language_rules: Dict[str, Any] | None = None,
) -> int:
    """公开的风险分计算，供 review 等服务在追加 issue 后重算。

    language_rules 参数保留调用契约；标点风险不再随 pack 的 allow_* 放行
    （第一部分改造：所有文体默认禁止破折号与分号）。
    """
    return _risk_score(issues, counts)


def lint_text(
    text: str,
    domain: str,
    section: str,
    negative_constraints: List[str],
    language_rules: Dict[str, Any] | None = None,
    disabled_rules: set[str] | frozenset[str] | None = None,
) -> Dict[str, Any]:
    """返回 issues / counts / risk_score。

    language_rules 来自 Genre Pack（v0.4）；为 None 时使用内置常量（与 v0.1 行为一致）。
    第一部分改造：破折号与分号在所有文体一律禁止——pack 的 allow_em_dash /
    allow_semicolon 标志不再产生放行效果（参数保留只为兼容调用方）。
    规则启停（建议制 2.0）：disabled_rules 为当前用户停用的规则族；未显式
    提供时按请求上下文读取。事实、用户禁用词与 skill 证据边界类规则不可
    停用（rule_registry.suppressor 兜底）；pack 的 ignore_rule_ids 同样压不住。
    issue 的 start/end 相对传入的 text（调用方先 strip 时以 strip 后文本为基准）。
    """
    issues: List[Dict[str, Any]] = []
    counts = _count_punctuation(text)
    _check_punctuation(text, counts, issues)
    _check_sentence(text, issues)
    _check_neologism(text, domain, issues, language_rules)
    if not (language_rules or {}).get('preserve_evidence_boundaries'):
        _check_defensive(text, section, issues)
    negative_text = text
    for title in (language_rules or {}).get('protected_titles', []):
        negative_text = negative_text.replace('《' + title + '》', ' ' * (len(title) + 2))
    check_negatives(negative_text, negative_constraints, issues)
    should_suppress = rule_registry.suppressor(disabled_rules, language_rules)
    issues = [item for item in issues if not should_suppress(item['rule_id'])]
    return {
        "issues": issues,
        "counts": counts,
        "risk_score": _risk_score(issues, counts),
    }


def _check_neologism(
    text: str,
    domain: str,
    issues: List[Dict[str, Any]],
    language_rules: Dict[str, Any] | None = None,
) -> None:
    terms = None
    if language_rules:
        terms = language_rules.get("suspicious_terms")
    table = terms if terms else SUSPICIOUS_TERMS
    for term in table.get(domain, table.get(DEFAULT_DOMAIN, [])):
        if term not in text:
            continue
        issues.append(
            build_issue(
                "neologism",
                "warning",
                f"‘{term}’在当前领域中属于高风险抽象表达，建议核对真实语料。",
                f"neologism:{term}",
                _locate(text, term),
                "核对真实语料后，替换为领域常用表达",
            )
        )


def logic_rule_id(section: str, pattern: str) -> str:
    """章节逻辑规则的稳定 id，供 logic_checker 与测试共用。"""
    return f"logic:{section}:{_short_hash(pattern)}"
