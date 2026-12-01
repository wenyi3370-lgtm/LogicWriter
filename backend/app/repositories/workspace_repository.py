"""SQLite storage with optimistic revisions, soft deletion and snapshots.

多用户归属：所有记录带 user_id 列。读取路径（get/list）强制按用户过滤，
写入路径（put）在创建时打上归属、更新时校验归属；系统级操作（启动恢复、
备份）必须显式传 all_users=True，不允许"没传用户就碰全部数据"。
用户身份默认取请求上下文（request_context），边界代码可显式指定。
"""

import json
from datetime import datetime, timezone

from app.core import request_context
from app.repositories.db import db


class ConflictError(ValueError):
    pass


class NotOwnedError(PermissionError):
    """目标记录不属于当前用户。路由层转 404，避免暴露他人记录 id 的存在。"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _scope(user_id: str | None, all_users: bool) -> str | None:
    """解析本次访问的归属过滤：all_users 显式放行；否则必须有用户。"""
    if all_users:
        return None
    uid = user_id if user_id is not None else request_context.current_user_id()
    if not uid:
        raise request_context.MissingUserContext("访问用户数据缺少归属用户")
    return uid


def _decode(row) -> dict:
    item = dict(row)
    item["payload"] = json.loads(item["payload"])
    return item


def get(collection: str, record_id: str, include_deleted: bool = False,
        user_id: str | None = None, all_users: bool = False) -> dict | None:
    uid = _scope(user_id, all_users)
    with db() as conn:
        if uid is None:
            row = conn.execute(
                "SELECT * FROM workspace_records WHERE collection=? AND id=?", (collection, record_id)
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT * FROM workspace_records WHERE collection=? AND id=? AND user_id=?",
                (collection, record_id, uid),
            ).fetchone()
    if not row or (row["deleted_at"] and not include_deleted):
        return None
    return _decode(row)


def list_records(collection: str, deleted: bool = False, limit: int = 1000,
                 user_id: str | None = None, all_users: bool = False) -> list[dict]:
    uid = _scope(user_id, all_users)
    predicate = "IS NOT NULL" if deleted else "IS NULL"
    with db() as conn:
        if uid is None:
            rows = conn.execute(
                f"SELECT * FROM workspace_records WHERE collection=? AND deleted_at {predicate} "
                "ORDER BY updated_at DESC LIMIT ?", (collection, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                f"SELECT * FROM workspace_records WHERE collection=? AND user_id=? AND deleted_at {predicate} "
                "ORDER BY updated_at DESC LIMIT ?", (collection, uid, limit),
            ).fetchall()
    return [_decode(row) for row in rows]


def put(collection: str, record_id: str, payload: dict, expected: int | None = None,
        reason: str = "保存", user_id: str | None = None) -> dict:
    uid = user_id if user_id is not None else request_context.require_user_id()
    stamp = now()
    import json
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM workspace_records WHERE collection=? AND id=?", (collection, record_id)).fetchone()
        if row and uid and row["user_id"] and row["user_id"] != uid:
            raise NotOwnedError("记录不属于当前用户")
        actual = row["revision"] if row else 0
        if expected is not None and actual != expected:
            raise ConflictError("文稿已有新版本，请重新打开后再保存。当前输入仍保留在浏览器中。")
        if row and row["deleted_at"]:
            raise ConflictError("此记录已移入回收站，请先恢复，避免自动保存重新创建它。")
        if row and row["payload"] == encoded:
            return _decode(row)
        revision = actual + 1
        conn.execute(
            "INSERT INTO workspace_records(collection,id,payload,revision,created_at,updated_at,user_id) VALUES(?,?,?,?,?,?,?) "
            "ON CONFLICT(collection,id) DO UPDATE SET payload=excluded.payload,revision=excluded.revision,updated_at=excluded.updated_at",
            (collection, record_id, encoded, revision, row["created_at"] if row else stamp, stamp, uid),
        )
        if collection == "manuscripts":
            conn.execute("INSERT INTO workspace_versions VALUES(?,?,?,?,?,?)", (collection, record_id, revision, encoded, reason, stamp))
    return get(collection, record_id, all_users=True)


def trash(collection: str, record_id: str, restore: bool = False,
          user_id: str | None = None, all_users: bool = False) -> dict:
    uid = _scope(user_id, all_users)
    with db() as conn:
        stamp = now()
        if uid is None:
            changed = conn.execute(
                "UPDATE workspace_records SET deleted_at=?, updated_at=?,revision=revision+1 WHERE collection=? AND id=?",
                (None if restore else stamp, stamp, collection, record_id)).rowcount
        else:
            changed = conn.execute(
                "UPDATE workspace_records SET deleted_at=?, updated_at=?,revision=revision+1 WHERE collection=? AND id=? AND user_id=?",
                (None if restore else stamp, stamp, collection, record_id, uid)).rowcount
    if not changed:
        raise KeyError(record_id)
    return get(collection, record_id, True, all_users=True)


def versions(record_id: str) -> list[dict]:
    with db() as conn:
        rows = conn.execute("SELECT revision,reason,created_at FROM workspace_versions WHERE collection='manuscripts' AND record_id=? ORDER BY revision DESC", (record_id,)).fetchall()
    return [dict(row) for row in rows]


def restore_version(record_id: str, revision: int, expected: int) -> dict:
    with db() as conn:
        row = conn.execute("SELECT payload FROM workspace_versions WHERE collection='manuscripts' AND record_id=? AND revision=?", (record_id, revision)).fetchone()
    if not row:
        raise KeyError(revision)
    return put("manuscripts", record_id, json.loads(row["payload"]), expected, f"恢复版本 {revision}")


def version(record_id: str, revision: int) -> dict:
    with db() as conn:
        row = conn.execute("SELECT payload FROM workspace_versions WHERE collection='manuscripts' AND record_id=? AND revision=?", (record_id, revision)).fetchone()
    if not row:
        raise KeyError(revision)
    return json.loads(row["payload"])


def add_usage(day: str, tokens: int, model: str = "", prompt_tokens: int = 0,
              completion_tokens: int = 0, latency_ms: int = 0, user_id: str | None = None) -> None:
    uid = user_id if user_id is not None else request_context.require_user_id()
    with db() as conn:
        conn.execute("INSERT INTO llm_usage(day,model,tokens,prompt_tokens,completion_tokens,latency_ms,created_at,user_id) VALUES(?,?,?,?,?,?,?,?)",
                     (day, model, tokens, prompt_tokens, completion_tokens, latency_ms, now(), uid))


def usage(day: str, user_id: str) -> int:
    """某用户当日的 token 用量（额度检查与展示共用）。"""
    with db() as conn:
        return conn.execute("SELECT COALESCE(SUM(tokens),0) FROM llm_usage WHERE day=? AND user_id=?", (day, user_id)).fetchone()[0]


def usage_all(day: str) -> int:
    """全体用户当日 token 总量（全局兜底限额用）。"""
    with db() as conn:
        return conn.execute("SELECT COALESCE(SUM(tokens),0) FROM llm_usage WHERE day=?", (day,)).fetchone()[0]


def usage_summary(user_id: str | None = None, all_users: bool = False) -> list[dict]:
    uid = _scope(user_id, all_users)
    with db() as conn:
        if uid is None:
            rows = conn.execute(
                "SELECT day,model,SUM(tokens) AS tokens,SUM(prompt_tokens) AS prompt_tokens,"
                "SUM(completion_tokens) AS completion_tokens,COUNT(*) AS calls FROM llm_usage "
                "GROUP BY day,model ORDER BY day DESC LIMIT 60").fetchall()
        else:
            rows = conn.execute(
                "SELECT day,model,SUM(tokens) AS tokens,SUM(prompt_tokens) AS prompt_tokens,"
                "SUM(completion_tokens) AS completion_tokens,COUNT(*) AS calls FROM llm_usage "
                "WHERE user_id=? GROUP BY day,model ORDER BY day DESC LIMIT 60", (uid,)).fetchall()
    return [dict(row) for row in rows]


def reset_usage() -> None:
    with db() as conn:
        conn.execute("DELETE FROM llm_usage")
