"""服务层 5/5 — Correction Memory：比较系统文本与用户修改，提取并持久化偏好。

v0.2 起（补充规划第十章第 6 条）：每次纠错写入 SQLite，可跨会话查询，
为后续 Writer Profile 沉淀数据。
"""

import re
from typing import Any, Dict, List

from app.core import request_context
from app.core.constants import DEFENSIVE_PATTERNS, SUSPICIOUS_TERMS
from app.repositories import correction_memory_repository

# 编辑后长度低于原文该比例即视为「表达更紧凑」
_COMPACT_RATIO = 0.85

_FALLBACK_INSIGHT = "记录本次编辑差异，后续版本可进一步提炼个体偏好。"


def _collect_removed_terms(original: str, edited: str) -> List[str]:
    """找出「原文有、修改后没有」的防御性限定与高风险抽象词。"""
    removed = [p for p in DEFENSIVE_PATTERNS if p in original and p not in edited]
    for term in set(sum(SUSPICIOUS_TERMS.values(), [])):
        if term in original and term not in edited and term not in removed:
            removed.append(term)
    return removed


def _derive_preferences(original: str, edited: str, removed: List[str]) -> List[str]:
    learned: List[str] = []
    if removed:
        learned.append("用户倾向删除无必要的抽象词或防御性限定。")
    if len(edited) < len(original) * _COMPACT_RATIO:
        learned.append("用户偏好更直接、更紧凑的表达。")
    if re.search(r"\d", edited) and not re.search(r"\d", original):
        learned.append("在结果性表述中，用户更偏好具体数值而非模糊评价。")
    return learned or [_FALLBACK_INSIGHT]


def learn_correction(original: str, edited: str, context: str = "") -> Dict[str, Any]:
    removed = _collect_removed_terms(original, edited)
    learned = _derive_preferences(original, edited, removed)
    record_id = correction_memory_repository.save_correction(
        original, edited, context, removed, learned, user_id=request_context.require_user_id()
    )
    return {
        "removed_patterns": removed,
        "learned_preferences": learned,
        "context": context,
        "saved": True,
        "id": record_id,
    }


def recent(limit: int = 10) -> List[Dict[str, Any]]:
    return correction_memory_repository.recent_corrections(limit, user_id=request_context.require_user_id())


def total() -> int:
    return correction_memory_repository.count_corrections(request_context.require_user_id())
