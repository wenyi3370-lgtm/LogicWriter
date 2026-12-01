"""服务层 — Artifact Request：判断当前内容是否需要表格或图。

补充规划第十章第 5 条：v0.2 只展示请求，不自动生成。
补充规划第十二章：无真实数据时禁止编造数值，因此请求里不带任何数据。
"""

import re
from typing import Any, Dict, List

from app.core.constants import ARTIFACT_FIGURE_SECTIONS, ARTIFACT_TABLE_MIN_FACTS

from app.services.drafter import split_facts

_NUM = re.compile(r"\d")


def detect_artifact_requests(topic: str, section: str, facts: str) -> List[Dict[str, Any]]:
    """按事实与章节判断应预留的 Artifact 请求。"""
    requests: List[Dict[str, Any]] = []
    fs = split_facts(facts)
    has_numbers = bool(_NUM.search(facts))

    if section in ARTIFACT_FIGURE_SECTIONS and has_numbers and fs:
        requests.append(
            {
                "type": "figure",
                "intent": f"用数据图展示{topic}的关键数值结果",
                "data_required": True,
                "status": "request_only",
            }
        )
    if len(fs) >= ARTIFACT_TABLE_MIN_FACTS:
        requests.append(
            {
                "type": "table",
                "intent": "把多条事实组织为结构化表格",
                "data_required": True,
                "status": "request_only",
            }
        )
    return requests
