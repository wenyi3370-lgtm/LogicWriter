"""服务层 — User Corpus：上传历史文章、切分入库、参与检索。

对应补充规划 v0.2 目标「Review + User Corpus」：上传 3-10 篇个人文章，
建立用户自己的表达库，检索时优先级最高（补充规划第七章）。
"""

import re
from typing import Any, Dict, List, Optional

from app.core import request_context
from app.core.constants import (
    USER_BASE_SCORE,
    USER_KEYWORD_SCORE,
    USER_SEGMENT_MAX_CHARS,
    USER_SEGMENT_MIN_CHARS,
)
from app.repositories import user_corpus_repository

# 文章分隔：空行或显式分隔线
_ARTICLE_SPLIT = re.compile(r"\n\s*\n|^---\s*$", re.M)
# 句子切分
_SENTENCE_SPLIT = re.compile(r"[。！？!?\n]")
# 关键词提取：连续的中英文/数字串
_TERM_SPLIT = re.compile(r"[\s，,。；;：:、（）()【】\[\]\"'“”]+")
# 二次切分：按常见虚词把长词组拆成可匹配的短词
_CONNECTIVE_SPLIT = re.compile(r"[对的与及在是由从和、]+")

_RESERVED_TERMS = {"的", "了", "和", "与", "及", "对", "在", "是", "本文", "研究", "分析", "结果"}


def split_articles(raw: str) -> List[Dict[str, str]]:
    """把多篇文章文本拆成 {title, content}。

    约定：文章之间用空行分隔，或首行以 # 开头作为标题。
    """
    articles: List[Dict[str, str]] = []
    for chunk in _ARTICLE_SPLIT.split(raw or ""):
        text = chunk.strip()
        if not text:
            continue
        title = ""
        if text.startswith("#"):
            first_line, _, rest = text.partition("\n")
            title = first_line.lstrip("#").strip()
            text = rest.strip()
        if not text:
            continue
        articles.append({"title": title or text[:20], "content": text})
    return articles


def split_sentences(paragraph: str) -> List[str]:
    """把段落切成可复用的表达片段，过滤过短/过长的句子。"""
    segments: List[str] = []
    for s in _SENTENCE_SPLIT.split(paragraph or ""):
        s = s.strip(" ，,、：:；;")
        if USER_SEGMENT_MIN_CHARS <= len(s) <= USER_SEGMENT_MAX_CHARS:
            segments.append(s)
    return segments


def extract_terms(topic: str, facts: str = "") -> List[str]:
    """从主题与事实中提取检索关键词。

    先按标点切，再按虚词二次切分；保留 2-6 字的实词片段，
    去掉常见虚词与学术套词，避免「本文」「分析结果」这类无区分度的词参与匹配。
    """
    terms: List[str] = []
    for raw in _TERM_SPLIT.split(f"{topic} {facts}"):
        if not raw:
            continue
        for piece in _CONNECTIVE_SPLIT.split(raw):
            p = piece.strip()
            if 2 <= len(p) <= 6 and p not in _RESERVED_TERMS and p not in terms:
                terms.append(p)
    return terms[:12]


def upload_articles(articles: List[Dict[str, str]], domain: str = "general_academic") -> Dict[str, Any]:
    """切分文章并写入当前用户的语料库；重复内容按指纹去重（v2 schema）。"""
    items: List[Dict[str, Any]] = []
    article_count = 0
    for article in articles:
        title = (article.get("title") or "").strip()[:80]
        content = (article.get("content") or "").strip()
        if not content:
            continue
        article_count += 1
        segments = [
            sent
            for para in _ARTICLE_SPLIT.split(content)
            for sent in split_sentences(para)
        ]
        items.append({"title": title, "segments": segments})
    inserted = user_corpus_repository.insert_articles(items, domain=domain)
    return {"articles": article_count, "segments": inserted}


def retrieve_user_segments(
    domain: str,
    terms: List[str],
    top_k: int,
) -> List[Dict[str, Any]]:
    """检索用户语料。命中关键词越多的片段排序越靠前。

    迭代 2（决策 37）：候选生成下沉到 FTS5（≥3 字词走 trigram MATCH，
    2 字词走 LIKE），overlap 计分仍在本函数完成——排序语义与全量扫描
    时期逐字一致。FTS 不可用（trigram 缺失/索引初始化失败自愈）时回退
    原全量扫描路径。domain 参数保持旧行为：不参与过滤。
    """
    user_id = request_context.require_user_id()
    if not terms:
        # 旧行为：全部片段取基础分，稳定排序后即最新优先的 top_k 条
        return [_wrap_hit(row) for row in user_corpus_repository.recent_segments(top_k, user_id)]
    if not user_corpus_repository.fts_ready():
        return _retrieve_user_segments_scan(terms, top_k, user_id)
    return _retrieve_user_segments_fts(terms, top_k, user_id)


def _wrap_hit(row: Dict[str, Any]) -> Dict[str, Any]:
    """phrase 与内置语料同键，下游 drafter / 前端无需分支。"""
    return {**row, "phrase": row["text"], "source": "user_corpus",
            "function": "user_expression", "frequency": 0, "quality": 0.0}


def _score_hits(rows: List[Dict[str, Any]], terms: List[str], top_k: int) -> List[Dict[str, Any]]:
    """按 overlap 计分排序（与全量扫描时期的语义逐字一致）。"""
    scored: List[tuple] = []
    for row in rows:
        overlap = sum(1 for t in terms if t in row["text"])
        if not terms or overlap > 0:
            scored.append((USER_BASE_SCORE + USER_KEYWORD_SCORE * overlap, _wrap_hit(row)))
    scored.sort(key=lambda x: x[0], reverse=True)
    return [item for _, item in scored[:top_k]]


def _like_pattern(term: str) -> str:
    escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _match_query(terms: List[str]) -> str:
    """≥3 字词拼成 MATCH 查询：词组引号转义后 OR 连接（trigram 短语=子串）。"""
    quoted = ['"' + t.replace('"', '""') + '"' for t in terms if len(t) >= 3]
    return " OR ".join(quoted)


def _retrieve_user_segments_fts(terms: List[str], top_k: int, user_id: str = "") -> List[Dict[str, Any]]:
    long_terms = [t for t in terms if len(t) >= 3]
    short_terms = [t for t in terms if 0 < len(t) < 3]
    candidates: Dict[int, Dict[str, Any]] = {}
    if long_terms:
        for row in user_corpus_repository.search_segments_match(_match_query(long_terms), user_id):
            candidates[row["id"]] = row
    if short_terms:
        patterns = [_like_pattern(t) for t in short_terms]
        for row in user_corpus_repository.search_segments_like(patterns, user_id):
            candidates.setdefault(row["id"], row)
    rows = sorted(candidates.values(), key=lambda r: r["id"], reverse=True)
    return _score_hits(rows, terms, top_k)


def _retrieve_user_segments_scan(terms: List[str], top_k: int, user_id: str = "") -> List[Dict[str, Any]]:
    """原全量扫描实现：FTS 不可用环境的降级路径（行为与迭代 2 之前一致）。"""
    return _score_hits(user_corpus_repository.all_segments(user_id=user_id), terms, top_k)


def corpus_stats() -> Dict[str, Any]:
    user_id = request_context.require_user_id()
    return {
        "articles": user_corpus_repository.count_articles(user_id),
        "segments": user_corpus_repository.count_segments(user_id),
    }


def clear_corpus() -> Dict[str, Any]:
    return {"deleted": user_corpus_repository.clear_segments(request_context.require_user_id())}


def segment_count_for(domain: Optional[str] = None) -> int:
    rows = user_corpus_repository.all_segments(domain)
    return len(rows)
