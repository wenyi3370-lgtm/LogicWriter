"""数据访问层：feedback_events（反馈事件）读写。

迭代 1 只提供表与仓储；事件的产生方（逐条接受/拒绝、候选规则确认）
在迭代 3 反馈闭环中接入。
"""

import json
from typing import Any, Dict, List

from app.core import request_context
from app.repositories.db import db


def add_event(
    event_type: str,
    section: str = "",
    document_type: str = "",
    payload: Dict[str, Any] | None = None,
    user_id: str | None = None,
) -> int:
    """记录一次反馈事件（归属当前用户），返回事件 id。payload 序列化为 JSON 存储。"""
    uid = user_id if user_id is not None else request_context.require_user_id()
    with db() as conn:
        cur = conn.execute(
            "INSERT INTO feedback_events (event_type, section, document_type, payload, user_id) VALUES (?, ?, ?, ?, ?)",
            (event_type, section, document_type, json.dumps(payload or {}, ensure_ascii=False), uid),
        )
    return int(cur.lastrowid)


def recent_events(limit: int = 20, user_id: str | None = None) -> List[Dict[str, Any]]:
    """该用户最近的事件，payload 反序列化为对象。"""
    with db() as conn:
        rows = conn.execute(
            "SELECT id, event_type, section, document_type, payload, created_at "
            "FROM feedback_events WHERE user_id=? ORDER BY id DESC LIMIT ?",
            (user_id if user_id is not None else request_context.require_user_id(), limit),
        ).fetchall()
    events: List[Dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        try:
            item["payload"] = json.loads(item["payload"])
        except ValueError:
            pass
        events.append(item)
    return events


def count_events(user_id: str | None = None) -> int:
    uid = user_id if user_id is not None else request_context.require_user_id()
    with db() as conn:
        row = conn.execute("SELECT COUNT(*) AS n FROM feedback_events WHERE user_id=?", (uid,)).fetchone()
    return int(row["n"])
