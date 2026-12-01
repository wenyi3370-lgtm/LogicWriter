"""鉴权与会话服务：登录、用户管理、引导管理员与存量数据归属迁移。

红线：
- 密码只存 pbkdf2 散列；日志与异常不出现密码或令牌；
- 存量单用户数据在首次启动时一次性归属给引导管理员（assign_orphans），
  之后新数据总是由请求/任务上下文打上归属；
- 恢复旧备份后同样执行归属迁移，保证"升级不丢数据、归属不悬空"。
"""

import logging
import re
from pathlib import Path

from app.core import security
from app.core.config import DATA_DIR, get_settings
from app.repositories import user_repository

logger = logging.getLogger("logicwriter.auth")

BOOTSTRAP_FILE = DATA_DIR / "bootstrap_admin.txt"

_USERNAME = re.compile(r"^[A-Za-z0-9_\-]{2,32}$")

# 含 user_id 归属列、需要在迁移中认领的数据表
_ORPHAN_TABLES = (
    "workspace_records",
    "corpus_sources",
    "corpus_segments",
    "feedback_events",
    "correction_memory",
    "llm_usage",
)


class AuthError(ValueError):
    """面向用户的输入/状态错误（用户名、密码、账号状态）。"""


def validate_username(username: str) -> str:
    username = (username or "").strip()
    if not _USERNAME.match(username):
        raise AuthError("用户名需为 2-32 位字母、数字、下划线或连字符。")
    return username


def validate_password(password: str) -> str:
    if not password or len(password) < 8:
        raise AuthError("密码至少 8 位。")
    return password


def create_user(username: str, password: str, role: str = "member",
                daily_token_limit: int | None = None) -> dict:
    username = validate_username(username)
    password = validate_password(password)
    if role not in {"admin", "member"}:
        raise AuthError("角色只能是 admin 或 member。")
    if user_repository.by_username(username):
        raise AuthError("用户名已存在。")
    return user_repository.create_user(
        security.new_user_id(), username, security.hash_password(password), role, daily_token_limit
    )


def authenticate(username: str, password: str) -> dict | None:
    """校验用户名密码；账号被禁用视为认证失败（不区分提示，避免枚举）。"""
    row = user_repository.by_username((username or "").strip())
    if not row or not row["enabled"]:
        return None
    if not security.verify_password(password or "", row["password_hash"]):
        return None
    return row


def login(username: str, password: str) -> tuple[dict, str]:
    """认证成功返回 (用户, 明文令牌)；失败抛 AuthError。"""
    user = authenticate(username, password)
    if not user:
        raise AuthError("用户名或密码不正确。")
    token = security.new_session_token()
    settings = get_settings()
    user_repository.create_session(security.hash_token(token), user["id"], settings.auth_session_days)
    user_repository.purge_expired_sessions()
    return user, token


def logout(token: str) -> None:
    if token:
        user_repository.delete_session(security.hash_token(token))


def user_for_session(token: str) -> dict | None:
    if not token:
        return None
    row = user_repository.session_user(security.hash_token(token))
    if not row:
        return None
    return {
        "id": row["id"],
        "username": row["username"],
        "role": row["role"],
        "daily_token_limit": row["daily_token_limit"],
        "enabled": bool(row["enabled"]),
    }


def change_password(user_id: str, old_password: str, new_password: str, current_token: str = "") -> None:
    row = user_repository.by_id(user_id)
    if not row or not security.verify_password(old_password or "", row["password_hash"]):
        raise AuthError("当前密码不正确。")
    validate_password(new_password)
    user_repository.set_password(user_id, security.hash_password(new_password))
    user_repository.delete_user_sessions(user_id, except_hash=security.hash_token(current_token))


# ---- 管理员操作 ----

def set_enabled(user_id: str, enabled: bool) -> dict:
    row = user_repository.by_id(user_id)
    if not row:
        raise AuthError("用户不存在。")
    if row["role"] == "admin" and not enabled:
        admins = [u for u in user_repository.list_users() if u["role"] == "admin" and u["enabled"]]
        if len(admins) <= 1:
            raise AuthError("至少保留一个启用的管理员账号。")
    return user_repository.set_enabled(user_id, enabled)


def reset_password(user_id: str, new_password: str) -> None:
    validate_password(new_password)
    if not user_repository.by_id(user_id):
        raise AuthError("用户不存在。")
    user_repository.set_password(user_id, security.hash_password(new_password))
    user_repository.delete_user_sessions(user_id)


def set_daily_token_limit(user_id: str, limit: int | None) -> dict:
    if not user_repository.by_id(user_id):
        raise AuthError("用户不存在。")
    if limit is not None and limit < 0:
        raise AuthError("额度不能为负。")
    return user_repository.set_daily_token_limit(user_id, limit)


# ---- 引导与存量迁移 ----

def ensure_bootstrap() -> dict:
    """启动与备份恢复后调用：保证存在管理员，并把无归属数据认领到管理员名下。

    幂等：已有管理员时不再创建；无孤儿数据时迁移为空操作。
    """
    report = {"admin_created": False, "admin_username": "", "migrated": {}}
    if user_repository.count_users() == 0:
        username = get_settings().bootstrap_admin_username or "admin"
        password = get_settings().bootstrap_admin_password or security.new_password()
        user_repository.create_user(
            security.new_user_id(), username, security.hash_password(password), "admin", None
        )
        report["admin_created"] = True
        report["admin_username"] = username
        if not get_settings().bootstrap_admin_password:
            _write_bootstrap_file(username, password)
        logger.info("bootstrap_admin_created", extra={"event": "bootstrap_admin_created", "username": username})
    report["migrated"] = assign_orphans()
    return report


def _write_bootstrap_file(username: str, password: str) -> None:
    """首次启动且未配置密码时，把初始凭据写进 data/bootstrap_admin.txt。

    文件属于本机敏感信息：提示用户首次登录后修改密码并删除该文件。
    """
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        BOOTSTRAP_FILE.write_text(
            "LogicWriter 管理员初始登录信息（首次启动自动生成）\n"
            f"用户名：{username}\n密码：{password}\n\n"
            "请尽快登录并在「写作偏好 → 账号」中修改密码，然后删除本文件。\n",
            encoding="utf-8",
        )
        import os
        os.chmod(BOOTSTRAP_FILE, 0o600)
    except OSError:
        logger.error("bootstrap_file_write_failed", extra={"event": "bootstrap_file_failed"})


def assign_orphans(admin_id: str | None = None) -> dict[str, int]:
    """把 user_id 为空的存量行认领给（第一个）管理员，返回各表认领行数。

    用户语料的 text_hash 同步重算为按用户指纹：跨用户同文不再互斥，
    同一用户内去重行为保持不变。
    """
    if admin_id is None:
        admin = user_repository.first_admin()
        if not admin:
            return {}
        admin_id = admin["id"]
    migrated: dict[str, int] = {}
    from app.repositories import db as database
    with database.db() as conn:
        for table in _ORPHAN_TABLES:
            columns = {row[1] for row in conn.execute(f'PRAGMA table_info("{table}")')}
            if "user_id" not in columns:
                continue
            cursor = conn.execute(f"UPDATE \"{table}\" SET user_id=? WHERE user_id=''", (admin_id,))
            if cursor.rowcount:
                migrated[table] = cursor.rowcount
        if migrated.get("corpus_segments"):
            rows = conn.execute(
                "SELECT id, text FROM corpus_segments WHERE user_id=?", (admin_id,)
            ).fetchall()
            for row in rows:
                digest = security_hash_segment(admin_id, row["text"])
                conn.execute(
                    "UPDATE corpus_segments SET text_hash=? WHERE id=?",
                    (digest, row["id"]),
                )
    if migrated:
        logger.info("legacy_data_assigned", extra={"event": "legacy_migration", **migrated})
    return migrated


def security_hash_segment(user_id: str, text: str) -> str:
    """用户语料指纹：按用户作用域（与 user_corpus_repository.text_hash 一致）。"""
    from app.repositories import user_corpus_repository
    return user_corpus_repository.text_hash(text, user_id)


def ensure_test_user() -> str:
    """测试夹具：保证存在默认测试用户并返回 id（仅测试使用）。

    红线（2026-10-24 事故教训）：真实库上调用本函数会把测试账号写进
    `backend/data/logicwriter.db` 并让存量数据错误认领——因此对真实库
    直接拒绝。临时库由 use_temp_db 切换，路径必然不是默认 data 路径。
    """
    from app.repositories import db as database

    db_file = Path(database.DB_FILE)
    if db_file.resolve() == (DATA_DIR / "logicwriter.db").resolve():
        raise RuntimeError(
            "ensure_test_user 拒绝在真实数据库上运行：请先 db.use_temp_db()。"
            "（事故教训：测试账号写入真实库会导致存量数据错误认领）"
        )
    row = user_repository.by_username("tester")
    if row:
        return row["id"]
    return user_repository.create_user(
        "u-test", "tester", security.hash_password("tester-pass-1"), "admin", None
    )["id"]
