"""Durable manuscripts, library, preferences, task recovery and usage ledger.

终态冻结在 2026-10-18 的工作空间迭代（不含多用户）；多用户增量见 0004。
"""

from alembic import op

from app.core.workspace_schema import LEGACY_0003_STATEMENTS

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for statement in LEGACY_0003_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    for table in ("llm_usage", "workspace_versions", "workspace_records"):
        op.execute(f"DROP TABLE IF EXISTS {table}")
