"""数据访问层：users 与 sessions 的唯一读写入口。

鉴权是边界代码，不走请求上下文归属——所有函数都显式按主键或用户名访问。
"""

from datetime import datetime, timedelta, timezone

from app.repositories.db import db


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _public(row) -> dict:
    return {
        "id": row["id"],
        "username": row["username"],
        "role": row["role"],
        "daily_token_limit": row["daily_token_limit"],
        "enabled": bool(row["enabled"]),
        "created_at": row["created_at"],
    }


def create_user(user_id: str, username: str, password_hash: str, role: str = "member",
                daily_token_limit: int | None = None) -> dict:
    stamp = _now()
    with db() as conn:
        conn.execute(
            "INSERT INTO users(id, username, password_hash, role, daily_token_limit, enabled, created_at, updated_at)"
            " VALUES(?,?,?,?,?,?,?,?)",
            (user_id, username, password_hash, role, daily_token_limit, 1, stamp, stamp),
        )
    return by_id(user_id)


def by_username(username: str) -> dict | None:
    with db() as conn:
        row = conn.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
    return dict(row) if row else None


def by_id(user_id: str) -> dict | None:
    with db() as conn:
        row = conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
    return dict(row) if row else None


def count_users() -> int:
    with db() as conn:
        return int(conn.execute("SELECT COUNT(*) AS n FROM users").fetchone()["n"])


def first_admin() -> dict | None:
    with db() as conn:
        row = conn.execute("SELECT * FROM users WHERE role='admin' ORDER BY created_at LIMIT 1").fetchone()
    return dict(row) if row else None


def list_users() -> list[dict]:
    with db() as conn:
        rows = conn.execute("SELECT * FROM users ORDER BY created_at").fetchall()
    return [_public(row) for row in rows]


def set_enabled(user_id: str, enabled: bool) -> dict | None:
    with db() as conn:
        conn.execute("UPDATE users SET enabled=?, updated_at=? WHERE id=?", (1 if enabled else 0, _now(), user_id))
    return by_id(user_id)


def set_password(user_id: str, password_hash: str) -> dict | None:
    with db() as conn:
        conn.execute("UPDATE users SET password_hash=?, updated_at=? WHERE id=?", (password_hash, _now(), user_id))
    return by_id(user_id)


def set_daily_token_limit(user_id: str, limit: int | None) -> dict | None:
    with db() as conn:
        conn.execute("UPDATE users SET daily_token_limit=?, updated_at=? WHERE id=?", (limit, _now(), user_id))
    return by_id(user_id)


# ---- sessions ----

def create_session(token_hash: str, user_id: str, days: int) -> None:
    now = datetime.now(timezone.utc)
    expires = now + timedelta(days=days)
    with db() as conn:
        conn.execute(
            "INSERT INTO sessions(token_hash, user_id, created_at, expires_at) VALUES(?,?,?,?)",
            (token_hash, user_id, now.isoformat(timespec="microseconds"), expires.isoformat(timespec="microseconds")),
        )


def session_user(token_hash: str) -> dict | None:
    """按令牌指纹取会话用户；过期或被禁用视为无效。"""
    with db() as conn:
        row = conn.execute(
            "SELECT u.*, s.expires_at FROM sessions s JOIN users u ON u.id = s.user_id WHERE s.token_hash=?",
            (token_hash,),
        ).fetchone()
    if not row:
        return None
    if row["expires_at"] <= _now() or not row["enabled"]:
        return None
    return dict(row)


def delete_session(token_hash: str) -> None:
    with db() as conn:
        conn.execute("DELETE FROM sessions WHERE token_hash=?", (token_hash,))


def delete_user_sessions(user_id: str, except_hash: str | None = None) -> None:
    with db() as conn:
        if except_hash:
            conn.execute("DELETE FROM sessions WHERE user_id=? AND token_hash<>?", (user_id, except_hash))
        else:
            conn.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))


def clear_all_sessions() -> int:
    """恢复备份后强制全员重新登录（旧令牌指纹不再可信）。"""
    with db() as conn:
        return conn.execute("DELETE FROM sessions").rowcount


def purge_expired_sessions() -> int:
    with db() as conn:
        return conn.execute("DELETE FROM sessions WHERE expires_at <= ?", (_now(),)).rowcount


def counts() -> dict:
    """诊断用汇总（不含任何用户内容）。"""
    with db() as conn:
        return {
            "users": int(conn.execute("SELECT COUNT(*) AS n FROM users").fetchone()["n"]),
            "sessions": int(conn.execute("SELECT COUNT(*) AS n FROM sessions").fetchone()["n"]),
        }
