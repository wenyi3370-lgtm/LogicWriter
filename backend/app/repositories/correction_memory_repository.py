"""数据访问层：Correction Memory 的 SQLite 读写。"""

import json
from typing import Any, Dict, List

from app.core import request_context
from app.repositories.db import db


def save_correction(
    original: str,
    edited: str,
    context: str,
    removed_patterns: List[str],
    learned_preferences: List[str],
    user_id: str | None = None,
) -> int:
    """写入一条纠错记录（归属当前用户），返回记录 id。"""
    uid = user_id if user_id is not None else request_context.require_user_id()
    with db() as conn:
        cursor = conn.execute(
            "INSERT INTO correction_memory (original, edited, context, removed_patterns, learned_preferences, user_id)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (
                original,
                edited,
                context,
                json.dumps(removed_patterns, ensure_ascii=False),
                json.dumps(learned_preferences, ensure_ascii=False),
                uid,
            ),
        )
    return int(cursor.lastrowid)


def recent_corrections(limit: int = 10, user_id: str | None = None) -> List[Dict[str, Any]]:
    """返回该用户最近 limit 条纠错记录，按时间倒序。"""
    with db() as conn:
        rows = conn.execute(
            "SELECT id, original, edited, context, removed_patterns, learned_preferences, created_at"
            " FROM correction_memory WHERE user_id=? ORDER BY id DESC LIMIT ?",
            (user_id if user_id is not None else request_context.require_user_id(), limit),
        ).fetchall()
    result: List[Dict[str, Any]] = []
    for r in rows:
        item = dict(r)
        item["removed_patterns"] = json.loads(item["removed_patterns"])
        item["learned_preferences"] = json.loads(item["learned_preferences"])
        result.append(item)
    return result


def all_corrections(user_id: str | None = None) -> List[Dict[str, Any]]:
    """返回该用户全部纠错记录（按时间正序），供 Writer Profile 聚合（v1.0）。"""
    with db() as conn:
        rows = conn.execute(
            "SELECT id, original, edited, context, removed_patterns, learned_preferences, created_at"
            " FROM correction_memory WHERE user_id=? ORDER BY id ASC",
            (user_id if user_id is not None else request_context.require_user_id(),),
        ).fetchall()
    result: List[Dict[str, Any]] = []
    for r in rows:
        item = dict(r)
        item["removed_patterns"] = json.loads(item["removed_patterns"])
        item["learned_preferences"] = json.loads(item["learned_preferences"])
        result.append(item)
    return result


def count_corrections(user_id: str | None = None) -> int:
    uid = user_id if user_id is not None else request_context.require_user_id()
    with db() as conn:
        row = conn.execute("SELECT COUNT(*) AS n FROM correction_memory WHERE user_id=?", (uid,)).fetchone()
    return int(row["n"])
