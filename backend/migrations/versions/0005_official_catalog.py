"""第一部分改造：官方文体/细分类/分层规则目录表（official_catalog）。

Additive only：新表由 init_db 与本迁移同时登记（双轨同款模式）；内容
由应用启动时的 services/catalog_seed.ensure_official_catalog() 幂等写入，
迁移本身不写业务数据，同一代码路径覆盖旧备份恢复。
"""

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

_OFFICIAL_CATALOG_DDL = """
CREATE TABLE IF NOT EXISTS official_catalog (
    kind       TEXT NOT NULL,
    id         TEXT NOT NULL,
    version    TEXT NOT NULL DEFAULT '',
    payload    TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    PRIMARY KEY (kind, id)
)
"""


def upgrade() -> None:
    op.execute(_OFFICIAL_CATALOG_DDL)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS official_catalog")
