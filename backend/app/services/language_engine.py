"""服务层 2/5 — Attested Language Engine：从真实语料中检索可用表达。

优先级（补充规划第七章）：用户语料 > 领域优秀论文 > 同体裁文章 > 通用学术语料 > 自由生成。
v0.2 起用户语料参与检索：相关用户表达（USER_BASE_SCORE 起步）压过普通内置语料；
无用户语料或无关键词命中时，行为与 v0.1 完全一致。
v1.0 起 Writer Profile 参与用户语料排序：候选片段包含用户累计删除过的词时，
按 删除次数 × WRITER_PROFILE_PENALTY_PER_HIT 降权；无纠错记录时行为不变。
"""

from typing import Any, Dict, List

from app.core.config import RETRIEVE_TOP_K
from app.core.constants import USER_BASE_SCORE, USER_KEYWORD_SCORE, WRITER_PROFILE_PENALTY_PER_HIT
from app.repositories.corpus_repository import retrieve_rows
from app.services import user_corpus, writer_profile

_FREQ_NORM = 1500.0

_BONUS_SECTION_MATCH = 4
_BONUS_DOMAIN_MATCH = 2
_BONUS_GENERAL = 1


def _score(row: Dict[str, Any], domain: str, section: str) -> float:
    score = row["quality"] * 10 + min(row["frequency"], 1500) / _FREQ_NORM
    if row["section"] == section:
        score += _BONUS_SECTION_MATCH
    if row["domain"] == domain:
        score += _BONUS_DOMAIN_MATCH
    elif row["domain"] == "general_academic":
        score += _BONUS_GENERAL
    return score


def _user_segment_score(text: str, query_terms: List[str], disliked: List[Dict[str, Any]]) -> float:
    """用户语料片段得分：基础分 + 关键词命中 - Writer Profile 降权。"""
    score = USER_BASE_SCORE + USER_KEYWORD_SCORE * sum(1 for t in query_terms if t in text)
    for item in disliked:
        if item["pattern"] and item["pattern"] in text:
            score -= WRITER_PROFILE_PENALTY_PER_HIT * item["count"]
    return score


def retrieve(
    domain: str,
    section: str,
    top_k: int = RETRIEVE_TOP_K,
    query_terms: List[str] | None = None,
    genre: str = "",
) -> List[Dict[str, Any]]:
    """按 用户语料命中 > 章节匹配 > 领域匹配 > 质量 × 频次 排序，返回 top_k 条语料。

    query_terms 来自主题与事实的关键词；为空时仅内置语料参与排序。
    用户片段命中 Writer Profile 的 disliked 词时降权（v1.0）。
    """
    scored = [(_score(row, domain, section), row) for row in retrieve_rows()]
    if query_terms:
        disliked = writer_profile.disliked_patterns(genre)
        scored.extend(
            (_user_segment_score(seg["text"], query_terms, disliked), seg)
            for seg in user_corpus.retrieve_user_segments(domain, query_terms, top_k)
        )
    scored.sort(key=lambda pair: pair[0], reverse=True)
    return [row for _, row in scored[:top_k]]
