"""服务层 1/5 — Writing Logic Planner：决定当前章节该完成什么逻辑任务。"""

import re
from typing import Any, Dict, List, Optional

from app.core.constants import DEFAULT_SECTION, SECTION_LOGIC

# 用户自定义结构的分隔符：换行 / 分号
_STRUCTURE_SPLIT = re.compile(r"[\n;；]")
_STRUCTURE_TRIM = " -•\t"


def plan(section: str, structure: str, pack: Optional[Dict[str, Any]] = None) -> List[str]:
    """生成逻辑任务清单。

    优先使用用户自定义结构；为空时按 Genre Pack（v0.4）取该章节的
    logic_tasks，pack 未覆盖该章节时回落到内置 SECTION_LOGIC。
    """
    if structure and structure.strip():
        items = [x.strip(_STRUCTURE_TRIM) for x in _STRUCTURE_SPLIT.split(structure) if x.strip()]
        if items:
            return items
    if pack is not None:
        rules = pack.get("sections", {}).get(section, {})
        if rules.get("logic_tasks"):
            return rules["logic_tasks"]
    return SECTION_LOGIC.get(section, SECTION_LOGIC[DEFAULT_SECTION])
