"""Consistent SQLite backups and validation before restoring any user data."""

import hashlib
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from app.repositories import db as database
from app.core.workspace_schema import WORKSPACE_STATEMENTS, ensure_columns

MAX_BACKUP_BYTES = 200 * 1024 * 1024


def backup_bytes() -> bytes:
    with tempfile.TemporaryDirectory(prefix="lw-backup-") as directory:
        target = Path(directory) / "workspace.sqlite3"
        with database.db() as source, closing(sqlite3.connect(target)) as destination:
            source.backup(destination)
        return target.read_bytes()


def restore_bytes(content: bytes) -> dict:
    if not content.startswith(b"SQLite format 3\x00") or len(content) > MAX_BACKUP_BYTES:
        raise ValueError("请选择有效的 LogicWriter SQLite 备份文件，大小不得超过 200 MB。")
    with tempfile.TemporaryDirectory(prefix="lw-restore-") as directory:
        source_path = Path(directory) / "restore.sqlite3"
        source_path.write_bytes(content)
        with closing(sqlite3.connect(source_path)) as source:
            if source.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise ValueError("备份完整性检查失败，当前数据未改变。")
            tables = {row[0] for row in source.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            core = {"corpus_sources", "corpus_segments", "correction_memory", "feedback_events"}
            if not core <= tables:
                raise ValueError("备份缺少必要的数据表，当前数据未改变。")
            # Stage additive schema upgrades on the temporary copy, allowing
            # pre-workspace backups without mutating the original backup file.
            # 顺序与 init_db 一致：先补列再建引用 user_id 的索引。
            try:
                ensure_columns(source)
                database.ensure_user_columns(source)
                for statement in WORKSPACE_STATEMENTS:
                    source.execute(statement)
            except sqlite3.DatabaseError as exc:
                raise ValueError("备份数据结构不完整，当前数据未改变。") from exc
            source.commit()
            required = core | {"workspace_records", "workspace_versions", "llm_usage"}
            with database.db() as live:
                for table in required:
                    expected = {row[1] for row in live.execute(f'PRAGMA table_info("{table}")')}
                    actual = {row[1] for row in source.execute(f'PRAGMA table_info("{table}")')}
                    if not expected <= actual:
                        raise ValueError("备份数据结构不完整，当前数据未改变。")
            # Preserve a consistent rollback copy before replacing the live DB.
            previous = backup_bytes()
            backups = database.DB_FILE.parent / "backups"
            backups.mkdir(exist_ok=True)
            digest = hashlib.sha256(previous).hexdigest()[:16]
            rollback = backups / f"before-restore-{digest}.sqlite3"
            rollback.write_bytes(previous)
            with database.db() as destination:
                source.backup(destination)
    database.init_db()
    # 恢复后：旧会话令牌全部作废（备份内容不可信为新状态），再执行
    # 归属迁移——旧版备份（无 user_id）的数据认领到管理员名下，不悬空。
    from app.repositories import user_repository
    from app.services import auth_service
    user_repository.clear_all_sessions()
    auth_service.ensure_bootstrap()
    # 第一部分改造：官方目录与官方提示词版本重新种子（幂等；用户自建数据
    # 已随整库备份恢复，不重建、不覆盖归属）。
    from app.services import catalog_seed, prompt_versions
    catalog_seed.ensure_official_catalog()
    prompt_versions.seed_official_prompts()
    return {"restored": True, "rollback_file": rollback.name}


def automatic_backup() -> str | None:
    if not database.DB_FILE.exists():
        return None
    from datetime import date

    folder = database.DB_FILE.parent / "backups"
    folder.mkdir(exist_ok=True)
    target = folder / f"workspace-{date.today().isoformat()}.sqlite3"
    if not target.exists():
        target.write_bytes(backup_bytes())
    return target.name
