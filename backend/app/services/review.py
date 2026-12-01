"""服务层 — Review：对已有文本做多类检查。

对应补充规划 v0.2 目标之一 Review：用户自己写完文本，
系统按 Punctuation / Format / Vocabulary / Sentence Pattern /
Defensiveness / Logic 六类输出诊断（第十章第 4 条）。
"""

from typing import Any, Dict, List

from app.core.constants import REVIEW_CATEGORIES, REVIEW_CATEGORY_LABELS
from app.services import digital_governance, linter, logic_checker


def _empty_categories() -> Dict[str, List[Dict[str, Any]]]:
    return {key: [] for key in REVIEW_CATEGORY_LABELS}


def categorize(issues: List[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    """把扁平 issue 列表按六类分组，未知类型归入 vocabulary。"""
    grouped = _empty_categories()
    for issue in issues:
        key = REVIEW_CATEGORIES.get(issue.get("type", ""), "vocabulary")
        grouped[key].append(issue)
    return grouped


def run_review(
    text: str,
    domain: str,
    section: str,
    negative_constraints: List[str],
    pack: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    """对已有文本执行六类检查，返回分组结果与风险分。

    pack（v0.4 Genre Pack）可选；为 None 时使用内置常量，行为与 v0.2 一致。
    """
    text = (text or "").strip()
    if not text:
        return {
            "text_length": 0,
            "categories": {k: [] for k in REVIEW_CATEGORY_LABELS},
            "category_labels": REVIEW_CATEGORY_LABELS,
            "total_issues": 0,
            "risk_score": 0,
            "counts": {},
        }

    result = linter.lint_text(
        text, domain, section, negative_constraints,
        language_rules=pack.get("language") if pack else None,
    )
    result["issues"].extend(logic_checker.check_section_logic(text, section, pack=pack))
    if pack:
        result['issues'].extend(digital_governance.check(text, pack))
    # logic 追加会改变风险分基准，重算一次（v1.0：允许标点由 pack 配置驱动）
    result["risk_score"] = linter.risk_score(
        result["issues"], result["counts"], language_rules=pack.get("language") if pack else None
    )

    grouped = categorize(result["issues"])
    return {
        "text_length": len(text),
        "categories": grouped,
        "category_labels": REVIEW_CATEGORY_LABELS,
        "total_issues": len(result["issues"]),
        "risk_score": result["risk_score"],
        "counts": result["counts"],
    }
