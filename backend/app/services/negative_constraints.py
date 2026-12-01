"""服务层 4/5 — Negative Constraints：用户禁止词优先级最高，命中即违规。"""

from typing import Any, Dict, List

from app.services.linter import check_negatives


def check(text: str, negatives: List[str]) -> List[Dict[str, Any]]:
    """只跑负面条件检查，返回命中的违规条目。"""
    issues: List[Dict[str, Any]] = []
    check_negatives(text, negatives, issues)
    return issues


def has_violation(text: str, negatives: List[str]) -> bool:
    return bool(check(text, negatives))
