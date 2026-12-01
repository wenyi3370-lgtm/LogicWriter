"""Maintenance guards; original contents and API keys are never diagnostic data."""

from app.repositories import backup_repository
from app.repositories import db as database
from app.repositories import workspace_repository as store
from app.services import tasks

MAX_BACKUP_BYTES = backup_repository.MAX_BACKUP_BYTES


def diagnostics() -> dict:
    """系统级诊断（管理员）：统计全体用户的数据规模，不返回任何用户内容。"""
    with database.db() as conn:
        integrity = conn.execute("PRAGMA quick_check").fetchone()[0]
    return {"database_integrity": integrity, "manuscripts": len(store.list_records("manuscripts", limit=100000, all_users=True)),
            "library_documents": len(store.list_records("sources", limit=100000, all_users=True)), "active_tasks": tasks.active(),
            "accounts": database_counts()}


def database_counts() -> dict:
    from app.repositories import user_repository
    return user_repository.counts()


def backup() -> bytes:
    return backup_repository.backup_bytes()


def restore(content: bytes) -> dict:
    with tasks.maintenance_guard(), database.ACCESS_LOCK:
        return backup_repository.restore_bytes(content)
