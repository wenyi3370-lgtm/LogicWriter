"""服务层 — Writer Profile：把 Correction Memory 的累计偏好显式化（v1.0）。

v0.2 起 Correction Memory 持久化每次人工修改；v1.0 把累计记录提炼为
显式的 Writer Profile：

- disliked_patterns：用户删除过的高风险词与防御性限定，按次数倒序；
  这些词再出现在候选表达中时，检索排序按 删除次数 × 权重 降权，
  让「用户反复删掉的词」逐渐退出候选。
- preferences：系统从历次修改中提炼的偏好陈述，按出现次数倒序。

Profile 为空（尚无纠错记录）时，检索行为与 v0.7 完全一致。
迭代 3 起两项累计数据还经 prompt_guidance() 进入 LLM 提示词；
Profile 为空时提示词同样保持不变。
"""

from typing import Any, Dict, List

from app.core.constants import WRITER_PROFILE_TOP_LIMIT
from app.services import preference_settings


def disliked_patterns(genre: str = "") -> List[Dict[str, Any]]:
    """聚合全部纠错记录中删除过的词，按出现次数倒序（次数相同按词序稳定排序）。"""
    removed: Dict[str, int] = {}
    for record in preference_settings.records(genre):
        for pattern in record["removed_patterns"]:
            removed[pattern] = removed.get(pattern, 0) + 1
    ordered = sorted(removed.items(), key=lambda kv: (-kv[1], kv[0]))
    return [{"pattern": p, "count": c} for p, c in ordered]


def build_profile(genre: str = "") -> Dict[str, Any]:
    """汇总 Writer Profile：纠错总数 + 删除词频 + 偏好陈述频次。"""
    records = preference_settings.records(genre)
    preferences: Dict[str, int] = {}
    for record in records:
        for pref in record["learned_preferences"]:
            preferences[pref] = preferences.get(pref, 0) + 1
    ordered_prefs = sorted(preferences.items(), key=lambda kv: (-kv[1], kv[0]))
    return {
        "total_corrections": len(records),
        "disliked_patterns": disliked_patterns(genre)[:WRITER_PROFILE_TOP_LIMIT],
        "preferences": [
            {"preference": p, "count": c} for p, c in ordered_prefs[:WRITER_PROFILE_TOP_LIMIT]
        ],
    }


def prompt_guidance(genre: str = "") -> str:
    """供 LLM 提示词使用的纠错偏好段落（迭代 3 用户纠错进提示词）。

    无纠错记录时返回空串——调用方据此整段省略，提示词与历史版本逐字节
    一致（决策 19「Profile 为空检索行为不变」的同款不变量）。有记录时
    复用 build_profile 的 TOP_LIMIT 截断，不额外放大提示词。
    """
    profile = build_profile(genre)
    custom = [item for item in preference_settings.custom(genre) if item.get("enabled")]
    if not profile["total_corrections"] and not custom:
        return ""
    lines: List[str] = []
    if profile["disliked_patterns"]:
        lines.append(
            "用户在此前成稿中删除过这些表达，请避免：" + "、".join(d["pattern"] for d in profile["disliked_patterns"])
        )
    if profile["preferences"]:
        lines.append("累计写作偏好：" + "".join(p["preference"] for p in profile["preferences"]))
    for item in custom:
        lines.append(("避免使用：" if item["kind"] == "avoid" else "表达偏好：") + item["value"])
    return "\n".join(lines)


def style_penalty(text: str) -> float:
    """候选表达包含用户删除过的词时的降权分值（负向）。

    每命中一个 disliked 词扣 权重 × 删除次数；无记录时返回 0，
    检索行为不变。
    """
    from app.core.constants import WRITER_PROFILE_PENALTY_PER_HIT

    if not text:
        return 0.0
    penalty = 0.0
    for item in disliked_patterns():
        if item["pattern"] in text:
            penalty += WRITER_PROFILE_PENALTY_PER_HIT * item["count"]
    return penalty
