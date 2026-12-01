"""Multi-user beta: per-user ownership columns, accounts and sessions.

Additive only: user_id columns are backfilled empty here; assigning the
orphaned legacy rows to the bootstrap admin happens at application startup
(auth_service.ensure_bootstrap), not in the migration, so the same code path
covers restores of older backups.
"""

from alembic import op
from sqlalchemy import text

from app.core.workspace_schema import WORKSPACE_STATEMENTS

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def _column_exists(bind, table: str, column: str) -> bool:
    rows = bind.execute(text(f'PRAGMA table_info("{table}")')).fetchall()
    return any(row[1] == column for row in rows)


def upgrade() -> None:
    bind = op.get_bind()
    # 1) 旧表补 user_id 列（幂等；新库由 init_db 建表已含）。
    for table in ("workspace_records", "llm_usage"):
        if not _column_exists(bind, table, "user_id"):
            bind.execute(text(f'ALTER TABLE "{table}" ADD COLUMN "user_id" TEXT NOT NULL DEFAULT \'\''))
    for table in ("corpus_sources", "corpus_segments", "feedback_events", "correction_memory"):
        if not _column_exists(bind, table, "user_id"):
            bind.execute(text(f'ALTER TABLE "{table}" ADD COLUMN "user_id" TEXT NOT NULL DEFAULT \'\''))
    # 2) users / sessions 与引用 user_id 的索引（列就位后再建）。
    for statement in WORKSPACE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    # SQLite 3.35+ 支持DROP COLUMN；归属列保留数据不可复原，索引与账号表可撤。
    op.execute("DROP INDEX IF EXISTS ix_sessions_user")
    op.execute("DROP INDEX IF EXISTS ix_usage_user_day")
    op.execute("DROP INDEX IF EXISTS ix_workspace_user")
    op.execute("DROP TABLE IF EXISTS sessions")
    op.execute("DROP TABLE IF EXISTS users")
