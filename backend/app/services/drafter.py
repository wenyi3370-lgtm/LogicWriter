"""服务层 — Draft Writer：把事实与语料组织成初稿。

只组织表达，不编造事实；缺事实时给出可执行的补充提示。
"""

import re
from typing import Any, Dict, List

_FACT_SPLIT = re.compile(r"[\n。；;]")
_FACT_TRIM = " ，,。"


def split_facts(facts: str) -> List[str]:
    """把用户输入的事实串拆成独立事实项。"""
    return [p.strip(_FACT_TRIM) for p in _FACT_SPLIT.split(facts) if p.strip()]


def draft_text(topic: str, section: str, facts: str, hits: List[Dict[str, Any]]) -> str:
    """按章节模板生成初稿。hits 供语料锚定表达使用。"""
    fs = split_facts(facts)
    starter = hits[0]["phrase"] if hits else "结果显示"

    if section == "results":
        if fs:
            return "".join([f"{starter}，{fs[0]}。"] + [f"{x}。" for x in fs[1:3]])
        return f"{starter}，围绕{topic}的分析已经得到初步结果。建议补充具体数值、组间差异或显著性结果。"

    if section == "literature_review":
        body = "已有研究主要围绕不同解释机制展开。" + "".join([f"{x}。" for x in fs[:3]])
        return body + "已有研究为本文提供了重要基础，但对不同机制之间关系的讨论仍不充分。"

    if section == "method":
        if fs:
            return f"本文围绕{topic}开展分析。" + "".join([f"{x}。" for x in fs[:4]])
        return f"本文围绕{topic}开展分析。研究方法需要依次说明研究对象、变量定义、分析步骤和必要约束。"

    if section == "discussion":
        if fs:
            return f"围绕{topic}，已有结果显示，{fs[0]}。这一结果可能与研究对象所处情境及相关机制有关。"
        return f"围绕{topic}，讨论部分应先回到核心结果，再解释可能机制，并与已有研究进行比较。"

    if section == "limitations":
        if fs:
            return "本研究仍存在以下局限。" + "".join([f"{x}。" for x in fs[:3]])
        return "本研究的局限应结合数据来源、测量方式和研究设计逐项说明，避免加入与本文无关的泛化限制。"

    if section == "research_question":
        return f"围绕{topic}，本文关注的核心问题是：现有研究尚未充分解释哪些关键关系，以及这些关系如何在具体情境中表现出来。"

    return f"围绕{topic}开展写作。"
