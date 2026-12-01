"""服务层 — Rewriter：按诊断结果做修改（v0.3 Rewrite → 建议制 2.0）。

自建议制改版（docs/WRITING_RULES.md 变更记录 2.0.0）起的分工：
- 自动应用：只做语法安全的机械修改——词换词替换、标点纪律（按文体
  allow_* 放行）、Markdown 清理；每处记录 {category, original, replaced,
  count, reason}；
- 只建议、不改动：防御性限定、防御性整句（这并不意味着…）、用户禁用
  词、AI 句式等风格与语义类问题，进入 `proposed_changes`（含原文、数量
  与建议），由用户在编辑器里逐条决定——避免直接删除词语或整句破坏
  语法、专业术语或必要的研究边界；
- goals 可把自动修改限制在六类之内，为空表示全修；建议类同样按 goals
  过滤，保持「修改范围」语义一致。
"""

import re
from typing import Any, Dict, List, Optional

from app.core.constants import DEFENSIVE_PATTERNS, REPLACEMENTS
from app.services import review, reviser

_HEDGE_PATTERN = re.compile(r"，?但?这一结果?并不意味着[^。]*。")
_BOLD_PATTERN = re.compile(r"\*\*([^*]+)\*\*")
_HEADING_PATTERN = re.compile(r"(?m)^\s{0,3}#{1,6}\s*")

# 标点纪律：(原样, 替换, 理由)。第一部分改造起所有文体一律执行——不再按
# allow_* 放行（政策报告与数字治理模式同样禁用破折号与分号）。
PUNCTUATION_RULES = [
    ("；", "。", "分号改为句号", None),
    (";", "。", "半角分号改为句号", None),
    ("——", "，", "破折号改为逗号", None),
]


def _change(category: str, original: str, replaced: str, count: int, reason: str) -> Dict[str, Any]:
    return {
        "category": category,
        "original": original,
        "replaced": replaced if replaced else "(删除)",
        "count": count,
        "reason": reason,
        "auto": True,
    }


def _proposal(category: str, original: str, count: int, reason: str, suggestion: str) -> Dict[str, Any]:
    return {
        "category": category,
        "original": original,
        "count": count,
        "reason": reason,
        "suggestion": suggestion,
        "auto": False,
    }


def _apply_replacements(text: str, changes: List[Dict[str, Any]], goals: set) -> str:
    for old, new in REPLACEMENTS.items():
        if not old or not new or old not in text or old in DEFENSIVE_PATTERNS:
            continue
        if goals and "vocabulary" not in goals:
            continue
        count = text.count(old)
        text = text.replace(old, new)
        changes.append(_change("vocabulary", old, new, count, "命中替换表（词换词）"))
    return text


def _collect_defensive_proposals(text: str, section: str, proposals: List[Dict[str, Any]], goals: set) -> None:
    """防御性限定：只建议，不删改（limitations 章本身在陈述边界，不适用）。"""
    if section == "limitations" or (goals and "defensiveness" not in goals):
        return
    for pattern in DEFENSIVE_PATTERNS:
        count = text.count(pattern)
        if count:
            proposals.append(_proposal(
                "defensiveness", pattern, count, "无必要防御性限定（建议制：不自动删除）",
                f"将含「{pattern}」的句子改写为直接陈述，保留必要的研究边界表述",
            ))


def _collect_hedging_proposals(text: str, section: str, proposals: List[Dict[str, Any]], goals: set) -> None:
    """防御性整句（这并不意味着…）：只建议整句改写，不自动删除。"""
    if section == "limitations" or (goals and "defensiveness" not in goals):
        return
    matches = _HEDGE_PATTERN.findall(text)
    if matches:
        proposals.append(_proposal(
            "defensiveness", matches[0], len(matches), "防御性整句（建议制：不自动删除）",
            "把「这并不意味着…」改写为直接陈述结论的句子，或移入局限性章节",
        ))


def _collect_negative_proposals(text: str, negatives: List[str], proposals: List[Dict[str, Any]], goals: set) -> None:
    """用户禁用词：只建议改写所在句，不自动删除（删除可能破坏语法）。"""
    if goals and "vocabulary" not in goals:
        return
    for constraint in negatives:
        if constraint and constraint in text:
            proposals.append(_proposal(
                "vocabulary", constraint, text.count(constraint), "命中用户禁用词（建议制：不自动删除）",
                f"改写「{constraint}」所在的句子以避开该表达，保持句子完整",
            ))


def _apply_punctuation(
    text: str,
    changes: List[Dict[str, Any]],
    goals: set,
    language_rules: Optional[Dict[str, Any]] = None,
) -> str:
    if goals and "punctuation" not in goals:
        return text
    for old, new, reason, _allow_flag in PUNCTUATION_RULES:
        count = text.count(old)
        if not count:
            continue
        text = text.replace(old, new)
        changes.append(_change("punctuation", old, new, count, reason))
    return text


def _apply_markdown(text: str, changes: List[Dict[str, Any]], goals: set) -> str:
    if goals and "format" not in goals:
        return text
    bold_count = len(_BOLD_PATTERN.findall(text))
    heading_count = len(_HEADING_PATTERN.findall(text))
    if bold_count:
        text = _BOLD_PATTERN.sub(r"\1", text)
        changes.append(_change("format", "**…** 加粗", "纯文本", bold_count, "Markdown 加粗残留"))
    if heading_count:
        text = _HEADING_PATTERN.sub("", text)
        changes.append(_change("format", "# 标题记号", "纯文本", heading_count, "Markdown 标题残留"))
    return text


def _cleanup(text: str) -> str:
    """替换后的标点残留清理：重复标点、句中「。，」，以及行首悬空标点。"""
    text = re.sub(r"，{2,}", "，", text)
    text = re.sub(r"。{2,}", "。", text)
    text = re.sub(r"。\s*。", "。", text)
    text = text.replace("。，", "。").replace("，。", "。")
    text = re.sub(r"^[，、。；]+\s*", "", text)
    return text.strip()


def run_rewrite(
    text: str,
    section: str,
    domain: str,
    negative_constraints: List[str],
    goals: Optional[List[str]] = None,
    pack: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """诊断 → 机械修改 + 风格建议 → 复检。返回修改清单、建议清单与残留问题。"""
    text = (text or "").strip()
    goal_set = set(goals or [])
    language_rules = pack.get("language") if pack else None

    before = review.run_review(text, domain, section, negative_constraints, pack=pack)

    changes: List[Dict[str, Any]] = []
    proposals: List[Dict[str, Any]] = []
    out = text
    out, protected = reviser.protect_titles(out, language_rules)
    if not (language_rules or {}).get('preserve_source_terms'):
        out = _apply_replacements(out, changes, goal_set)
    _collect_defensive_proposals(text, section, proposals, goal_set)
    _collect_hedging_proposals(text, section, proposals, goal_set)
    _collect_negative_proposals(text, negative_constraints, proposals, goal_set)
    out = _apply_punctuation(out, changes, goal_set, language_rules=language_rules)
    out = _apply_markdown(out, changes, goal_set)
    out = _cleanup(out)
    for marker, title in protected.items():
        out = out.replace(marker, title)

    after = review.run_review(out, domain, section, negative_constraints, pack=pack)

    return {
        "text_before": text,
        "text_after": out,
        "changes": changes,
        "change_count": sum(c["count"] for c in changes),
        "proposed_changes": proposals,
        "proposed_count": sum(p["count"] for p in proposals),
        "before_risk": before["risk_score"],
        "after_risk": after["risk_score"],
        "remaining": {k: v for k, v in after["categories"].items() if v},
        "remaining_total": after["total_issues"],
    }
