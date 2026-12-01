"""服务层 — Logic Checker：章节逻辑检查。

对应补充规划第四章 Section Pack 的「限制行为」与第十章第 4 条的 Logic 类别：
同一句防御性表达放在结果部分是违规，放在局限性部分则是正常内容。

v0.4 起：规则优先取自 Genre Pack 的 forbidden_patterns；pack 未覆盖时
回落到内置 SECTION_LOGIC_RULES（保证 v0.1 基线不变）。
v1.1：issue 携带 rule_id 与 start/end（正则命中位置），供编辑器定位；
logic 类只报告不硬改，suggestion 恒为 None。
"""

import re
from typing import Any, Dict, List, Optional

from app.core.constants import SECTION_LOGIC_RULES
from app.services.linter import build_issue, logic_rule_id


def check_section_logic(
    text: str,
    section: str,
    pack: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    """检查文本是否违反当前章节的限制行为。"""
    rules: List[tuple] = []
    if pack is not None:
        pack_rules = pack.get("sections", {}).get(section, {}).get("forbidden_patterns", [])
        rules = [(r["pattern"], r["message"]) for r in pack_rules]
    if not rules:
        rules = SECTION_LOGIC_RULES.get(section, [])

    issues: List[Dict[str, Any]] = []
    for pattern, message in rules:
        match = re.search(pattern, text)
        if match is None:
            continue
        issues.append(
            build_issue(
                "logic",
                "warning",
                message,
                logic_rule_id(section, pattern),
                (match.start(), match.end()),
                None,
            )
        )
    return issues
