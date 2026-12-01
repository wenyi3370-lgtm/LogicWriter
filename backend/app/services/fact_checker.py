"""服务层 — Fact Checker：核对输出中的数值与实体是否来自用户给的材料。

产品原则（docs/HANDOFF.md 第 6 节）：不编造数据。输出中的数值与拉丁实体
必须能在 facts / topic 中找到，否则记「疑似编造」（fabrication）issue；
该类 issue 进入规则链与修复循环，剩余的如实报告给用户。

- 数值：十进制数字串（支持 3,264 分组写法，按数值比对，防止「0.87」
  被 facts 中的「0.872」子串误放行——四舍五入过的数同样算编造）；
- 实体：长度 ≥2 且（全大写或含数字）的拉丁词（GDP / F1 / GPT）；
  中文实体无 NER，暂不检查（已知局限，迭代 2 后续补）。

issue 携带 rule_id / start / end / suggestion，与其它类一致。
"""

import re
import unicodedata
from decimal import Decimal
from typing import Any, Dict, List

from app.services.linter import build_issue

_NUMBER = re.compile(r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?")
_LATIN_TOKEN = re.compile(r"[A-Za-z][A-Za-z0-9]*")


def _number_value(value: str, suffix: str = "") -> Decimal:
    normalized = unicodedata.normalize("NFKC", value).replace(",", "")
    scale = {"万": 10000, "亿": 100000000, "千": 1000}.get(suffix[:1], 1)
    return Decimal(normalized) * scale


def _quantities(text: str) -> list:
    # NFKC is used only for numeric tokens, preserving the original offsets.
    return list(re.finditer(r"(?:[0-9０-９]{1,3}(?:[,，][0-9０-９]{3})+|[0-9０-９]+)(?:[.．][0-9０-９]+)?", text))


def _is_entity(token: str) -> bool:
    if len(token) < 2:
        return False
    return token.isupper() or any(ch.isdigit() for ch in token)


def check(text: str, facts: str, topic: str = "") -> List[Dict[str, Any]]:
    """返回疑似编造的 issue 列表。facts 与 topic 共同构成允许出现的白名单。"""
    allowed = f"{facts or ''}\n{topic or ''}"
    allowed_matches = _quantities(allowed)
    allowed_numbers = {_number_value(match.group(0).replace("，", ","), allowed[match.end():match.end() + 1])
                       for match in allowed_matches}
    issues: List[Dict[str, Any]] = []
    seen: set = set()

    for match in _quantities(text):
        value = unicodedata.normalize("NFKC", match.group(0)).replace(",", "")
        canonical = _number_value(value, text[match.end():match.end() + 1])
        if canonical in seen or canonical in allowed_numbers:
            continue
        seen.add(canonical)
        issues.append(
            build_issue(
                "fabrication",
                "error",
                f"数值 {value} 不在用户提供的可用事实中，疑似编造。",
                f"fabrication:number:{value}",
                (match.start(), match.end()),
                "删除该数值，或改写为可用事实中的原始数据",
            )
        )

    for match in _LATIN_TOKEN.finditer(text):
        token = match.group(0)
        if not _is_entity(token) or token in seen or token in allowed:
            continue
        seen.add(token)
        issues.append(
            build_issue(
                "fabrication",
                "warning",
                f"实体 {token} 未出现在可用事实或主题中，疑似编造。",
                f"fabrication:entity:{token}",
                (match.start(), match.end()),
                "删除该实体，或确认它来自可用事实/主题",
            )
        )
    # Unit and direction checks are conservative review suggestions, not proof
    # of fabrication: two different metrics can legitimately use the same value.
    unit_pattern = r"\s*(%|％|个百分点|元|人|条|次|天|小时|分钟|公里|千米|万元|亿元)"
    for match in _quantities(text):
        unit_match = re.match(unit_pattern, text[match.end():])
        if not unit_match:
            continue
        value = _number_value(match.group(0).replace("，", ","))
        units = set()
        for original in allowed_matches:
            if _number_value(original.group(0).replace("，", ",")) == value:
                suffix = re.match(unit_pattern, allowed[original.end():])
                if suffix:
                    units.add(suffix.group(1).replace("％", "%"))
        current = unit_match.group(1).replace("％", "%")
        if units and current not in units:
            issues.append(build_issue("fabrication", "warning", f"数值 {match.group(0)} 的单位与材料不同，请核对指标和单位。",
                                      "fabrication:unit", (match.start(), match.end() + unit_match.end()),
                                      "人工确认单位换算或修正单位，不能仅凭数字相同判断事实一致"))
    directions = {"提高": "up", "增长": "up", "上升": "up", "增加": "up",
                  "下降": "down", "降低": "down", "减少": "down"}
    pattern = re.compile(r"(提高|增长|上升|增加|下降|降低|减少)[了约达为\s]*([\d.]+)")
    for match in pattern.finditer(text):
        original = [item for item in pattern.finditer(allowed) if item.group(2) == match.group(2)]
        if original and all(directions[item.group(1)] != directions[match.group(1)] for item in original):
            issues.append(build_issue("fabrication", "warning", "相同数值的变化方向与材料不同，请核对比较对象。",
                                      "fabrication:direction", match.span(), "核对提高或下降及其对应指标，不自动改动原意"))
    # Limited contextual assertions are surfaced for review. This is deliberately
    # not a claim of general Chinese entity recognition or semantic entailment.
    contexts = [
        ("literature", r"(?:现有|已有|既有)研究.{0,45}?(?:集中|不足|表明|发现|显示|一致|证明|关注)",
         r"文献|已有研究|现有研究|既有研究|参考研究|论文|作者", "文献结论或研究缺口"),
        ("policy", r"(?:上级|中央|国家|省级).{0,20}?(?:要求|部署|规定|政策)",
         r"上级|中央|国家|省级|政策|文件|部署", "政策依据或上级要求"),
    ]
    for key, claim_pattern, source_pattern, label in contexts:
        if re.search(source_pattern, facts or ""):
            continue
        for match in re.finditer(claim_pattern, text):
            prefix = text[max(0, match.start() - 8):match.start()]
            if re.search(r"未提供|尚无|没有|缺少|不涉及|不能|不可|不得|无法|并未|未能", prefix):
                continue
            issues.append(build_issue("fabrication", "warning", f"材料未提供{label}，本句需要补充来源或删改。",
                                      f"fabrication:context:{key}", match.span(), "只保留材料支持的内容，不用写作要求补足缺失事实"))
    return issues
