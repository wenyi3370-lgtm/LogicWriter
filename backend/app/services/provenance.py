"""服务层 — Language Provenance：统计最终成稿有多少真实来自语料层。

迭代 2 起（docs/HANDOFF.md 决策 32）：归因基于成稿与语料片段的**真实重合**——
把成稿按字符标记归属，某片段（≥4 字）在成稿中出现，其覆盖字符计入所属语料层；
同一字符被多层命中时归入优先级最高的层（用户语料 > 领域语料 > 通用语料），
未被任何片段覆盖的字符计入自由生成。份额用最大余数法取整，总和恒为 100。

替换 v0.1-v1.x 的固定份额公式（55/35 与 40/35/25）——那是按命中条数估算的
演示值，与成稿内容无关。
"""

from collections import Counter
from typing import Any, Dict, List

# 短于该长度的片段不参与归因，避免碎片误归因
_MIN_PHRASE_CHARS = 4

_LAYER_PRIORITY = {"user_corpus": 0, "domain_corpus": 1, "general_corpus": 2}
_SCOPES = ("user_corpus", "domain_corpus", "general_corpus", "free_generation")


def _layer_of(hit: Dict[str, Any]) -> str | None:
    """把一条语料命中映射到归因层。"""
    source = hit.get("source", "")
    if source in _LAYER_PRIORITY:
        return source
    if source:  # 其他来源类型（如 demo 语料）按领域归入领域/通用层
        return "domain_corpus" if hit.get("domain") != "general_academic" else "general_corpus"
    return None


def _largest_remainder(counts: Counter, total: int) -> Dict[str, int]:
    """把字符计数转成总和为 100 的整数百分比（最大余数法，四层一起取整）。

    未被任何片段覆盖的字符属于 free_generation，其份额 = (total - 覆盖数)。
    """
    if total <= 0:
        return {scope: 0 for scope in _SCOPES[:-1]} | {"free_generation": 100}
    covered = sum(counts.values())
    raw = {scope: counts.get(scope, 0) * 100 / total for scope in _SCOPES[:-1]}
    raw["free_generation"] = (total - covered) * 100 / total
    shares = {scope: int(value) for scope, value in raw.items()}
    leftover = 100 - sum(shares.values())
    # 按小数部分从大到小补足
    order = sorted(_SCOPES, key=lambda s: raw[s] - shares[s], reverse=True)
    for scope in order[:leftover]:
        shares[scope] += 1
    return shares


def provenance(text: str, hits: List[Dict[str, Any]]) -> Dict[str, int]:
    """按成稿与语料片段的真实重合计算 Corpus Scope 结构。"""
    text = (text or "").strip()
    coverage: Dict[int, str] = {}
    if text and hits:
        for hit in hits:
            layer = _layer_of(hit)
            phrase = (hit.get("phrase") or "").strip()
            if layer is None or len(phrase) < _MIN_PHRASE_CHARS:
                continue
            start = 0
            while True:
                idx = text.find(phrase, start)
                if idx < 0:
                    break
                for i in range(idx, idx + len(phrase)):
                    current = coverage.get(i)
                    if current is None or _LAYER_PRIORITY[layer] < _LAYER_PRIORITY[current]:
                        coverage[i] = layer
                start = idx + 1  # 允许重叠出现

    counts = Counter(coverage.values())
    shares = _largest_remainder(counts, len(text))
    return {
        "user_corpus": shares["user_corpus"],
        "domain_corpus": shares["domain_corpus"],
        "general_corpus": shares["general_corpus"],
        "free_generation": shares["free_generation"],
    }
