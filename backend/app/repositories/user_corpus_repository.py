"""数据访问层：User Corpus 的 SQLite 读写（v2 schema + 多用户归属）。

corpus_sources 存来源与授权（source_type / license / domain），
corpus_segments 存切片；重复内容靠 text_hash（sha256）去重，
quality_score 留空待评测体系填充，不再写人造值。
多用户：全部函数显式接收 user_id（服务层从请求上下文取），检索与统计
只作用于该用户自己的语料；text_hash 按 (user_id, 文本) 计算指纹，
跨用户同文不再互斥、同用户内去重不变。
上层只通过本模块访问用户语料，不直接碰 sqlite3。
"""

import hashlib
from typing import Any, Dict, List, Optional

from app.core import request_context
from app.repositories import db

SOURCE_TYPE_USER_UPLOAD = "user_upload"
LICENSE_USER_PROVIDED = "user_provided"


def text_hash(text: str, user_id: str | None = None) -> str:
    """切片指纹：用户作用域 + strip 后取 sha256。

    多用户版起指纹含 user_id：跨用户同文互不冲突，同用户去重行为不变。
    旧库由 auth_service.assign_orphans 重算为同一算法。
    """
    uid = user_id if user_id is not None else request_context.current_user_id()
    return hashlib.sha256(f"{uid}\n{text.strip()}".encode("utf-8")).hexdigest()


def insert_articles(items: List[Dict[str, Any]], domain: str = "general_academic", user_id: str | None = None) -> int:
    """写入来源与其切片，按 text_hash 去重，返回新增切片数。

    items: [{title, segments: [text, ...]}]。一条来源的全部切片都重复时，
    来源本身也不保留，避免空壳来源累积。
    """
    uid = user_id if user_id is not None else request_context.require_user_id()
    inserted = 0
    with db.db() as conn:
        for item in items:
            cur = conn.execute(
                "INSERT INTO corpus_sources (title, source_type, domain, license, user_id) VALUES (?, ?, ?, ?, ?)",
                (item.get("title", ""), SOURCE_TYPE_USER_UPLOAD, domain, LICENSE_USER_PROVIDED, uid),
            )
            source_id = int(cur.lastrowid)
            added = 0
            for text in item["segments"]:
                cur_seg = conn.execute(
                    "INSERT OR IGNORE INTO corpus_segments (source_id, text, text_hash, user_id) VALUES (?, ?, ?, ?)",
                    (source_id, text, text_hash(text, uid), uid),
                )
                added += cur_seg.rowcount
            if added == 0:
                conn.execute("DELETE FROM corpus_sources WHERE id = ?", (source_id,))
            inserted += added
    return inserted


def all_segments(domain: Optional[str] = None, user_id: str | None = None) -> List[Dict[str, Any]]:
    """某用户的全部切片（含来源 title/domain）；可按领域过滤。"""
    uid = user_id if user_id is not None else request_context.require_user_id()
    sql = """
        SELECT s.id, src.title, src.domain, s.text, s.created_at
        FROM corpus_segments s
        JOIN corpus_sources src ON src.id = s.source_id
        WHERE s.user_id = ?
    """
    params: list = [uid]
    if domain:
        sql += " AND src.domain = ?"
        params.append(domain)
    with db.db() as conn:
        rows = conn.execute(sql + " ORDER BY s.id DESC", params).fetchall()
    return [dict(r) for r in rows]


def fts_ready() -> bool:
    """FTS 索引是否可用（init_db 在 trigram 缺失/初始化失败时不会建表）。"""
    with db.db() as conn:
        return db.fts_table_exists(conn)


def search_segments_match(match_query: str, user_id: str | None = None) -> List[Dict[str, Any]]:
    """FTS MATCH 候选：≥3 字词的 trigram 短语匹配（等价子串命中），id 倒序。

    FTS 索引为全体用户共享，命中后按归属列过滤，不跨用户取词。
    """
    sql = """
        SELECT s.id, src.title, src.domain, s.text, s.created_at
        FROM corpus_segments_fts f
        JOIN corpus_segments s ON s.id = f.rowid
        JOIN corpus_sources src ON src.id = s.source_id
        WHERE corpus_segments_fts MATCH ? AND s.user_id = ?
        ORDER BY s.id DESC
    """
    uid = user_id if user_id is not None else request_context.require_user_id()
    with db.db() as conn:
        rows = conn.execute(sql, (match_query, uid)).fetchall()
    return [dict(r) for r in rows]


def search_segments_like(patterns: List[str], user_id: str | None = None) -> List[Dict[str, Any]]:
    """短词候选：LIKE 子串（trigram 索引对 <3 字符 pattern 无优化，
    退化为内容表扫描——与旧全量扫描同复杂度，但只发生在候选查询层）。"""
    where = " OR ".join("s.text LIKE ? ESCAPE '\\'" for _ in patterns)
    sql = f"""
        SELECT s.id, src.title, src.domain, s.text, s.created_at
        FROM corpus_segments s
        JOIN corpus_sources src ON src.id = s.source_id
        WHERE s.user_id = ? AND ({where})
        ORDER BY s.id DESC
    """
    uid = user_id if user_id is not None else request_context.require_user_id()
    with db.db() as conn:
        rows = conn.execute(sql, [uid, *patterns]).fetchall()
    return [dict(r) for r in rows]


def recent_segments(limit: int, user_id: str | None = None) -> List[Dict[str, Any]]:
    """某用户最新 limit 条切片（terms 为空时检索退化为最新优先，与旧行为一致）。"""
    sql = """
        SELECT s.id, src.title, src.domain, s.text, s.created_at
        FROM corpus_segments s
        JOIN corpus_sources src ON src.id = s.source_id
        WHERE s.user_id = ?
        ORDER BY s.id DESC LIMIT ?
    """
    uid = user_id if user_id is not None else request_context.require_user_id()
    with db.db() as conn:
        rows = conn.execute(sql, (uid, limit)).fetchall()
    return [dict(r) for r in rows]


def count_segments(user_id: str | None = None) -> int:
    uid = user_id if user_id is not None else request_context.require_user_id()
    with db.db() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM corpus_segments WHERE user_id=?", (uid,)
        ).fetchone()
    return int(row["n"])


def count_articles(user_id: str | None = None) -> int:
    uid = user_id if user_id is not None else request_context.require_user_id()
    with db.db() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM corpus_sources WHERE user_id=?", (uid,)
        ).fetchone()
    return int(row["n"])


def clear_segments(user_id: str | None = None) -> int:
    """清空某用户的语料（删来源，切片级联删除），返回删除的切片数。

    级联删除会触发 FTS 同步触发器（实测确认）；全部用户数据清空时再
    兜底 delete-all 一次索引，保证任何路径下都不留幽灵索引条目。
    """
    uid = user_id if user_id is not None else request_context.require_user_id()
    with db.db() as conn:
        deleted = int(conn.execute(
            "SELECT COUNT(*) AS n FROM corpus_segments WHERE user_id=?", (uid,)
        ).fetchone()["n"])
        conn.execute("DELETE FROM corpus_sources WHERE user_id=?", (uid,))
        remaining = int(conn.execute("SELECT COUNT(*) AS n FROM corpus_segments").fetchone()["n"])
        if db.fts_table_exists(conn) and not remaining:
            conn.execute("INSERT INTO corpus_segments_fts(corpus_segments_fts) VALUES ('delete-all')")
    return deleted
