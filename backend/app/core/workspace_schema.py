"""Shared, additive DDL for startup and Alembic migrations.

多用户内测（docs/BETA_MULTIUSER.md）：users / sessions 表与各数据表的
user_id 归属列都是**增量**变更——新建库直接带全字段；已有库由
ensure_columns() 在启动与备份恢复时补列，Alembic 迁移 0004 同步登记。
"""

WORKSPACE_STATEMENTS = [
    """CREATE TABLE IF NOT EXISTS workspace_records (
        collection TEXT NOT NULL,
        id TEXT NOT NULL,
        payload TEXT NOT NULL,
        revision INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        deleted_at TEXT,
        user_id TEXT NOT NULL DEFAULT '',
        PRIMARY KEY (collection, id)
    )""",
    """CREATE TABLE IF NOT EXISTS workspace_versions (
        collection TEXT NOT NULL,
        record_id TEXT NOT NULL,
        revision INTEGER NOT NULL,
        payload TEXT NOT NULL,
        reason TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        PRIMARY KEY (collection, record_id, revision)
    )""",
    """CREATE TABLE IF NOT EXISTS llm_usage (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        day TEXT NOT NULL,
        model TEXT NOT NULL DEFAULT '',
        tokens INTEGER NOT NULL,
        prompt_tokens INTEGER NOT NULL DEFAULT 0,
        completion_tokens INTEGER NOT NULL DEFAULT 0,
        latency_ms INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL,
        user_id TEXT NOT NULL DEFAULT ''
    )""",
    """CREATE TABLE IF NOT EXISTS users (
        id TEXT PRIMARY KEY,
        username TEXT NOT NULL UNIQUE,
        password_hash TEXT NOT NULL,
        role TEXT NOT NULL DEFAULT 'member',
        daily_token_limit INTEGER,
        enabled INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS sessions (
        token_hash TEXT PRIMARY KEY,
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        created_at TEXT NOT NULL,
        expires_at TEXT NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS ix_workspace_updated ON workspace_records(collection, deleted_at, updated_at)",
    "CREATE INDEX IF NOT EXISTS ix_workspace_user ON workspace_records(collection, user_id, deleted_at)",
    "CREATE INDEX IF NOT EXISTS ix_usage_day ON llm_usage(day)",
    "CREATE INDEX IF NOT EXISTS ix_usage_user_day ON llm_usage(user_id, day)",
    "CREATE INDEX IF NOT EXISTS ix_sessions_user ON sessions(user_id)",
]

# 迁移 0003（工作空间迭代）时代的语句快照：该迁移的终态不能随后续
# WORKSPACE_STATEMENTS 演进而变化，否则 0002→head 的升级链会在缺列的
# 旧表上建引用 user_id 的索引而失败。多用户增量全部由 0004 负责。
LEGACY_0003_STATEMENTS = [
    """CREATE TABLE IF NOT EXISTS workspace_records (
        collection TEXT NOT NULL,
        id TEXT NOT NULL,
        payload TEXT NOT NULL,
        revision INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        deleted_at TEXT,
        PRIMARY KEY (collection, id)
    )""",
    """CREATE TABLE IF NOT EXISTS workspace_versions (
        collection TEXT NOT NULL,
        record_id TEXT NOT NULL,
        revision INTEGER NOT NULL,
        payload TEXT NOT NULL,
        reason TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        PRIMARY KEY (collection, record_id, revision)
    )""",
    """CREATE TABLE IF NOT EXISTS llm_usage (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        day TEXT NOT NULL,
        model TEXT NOT NULL DEFAULT '',
        tokens INTEGER NOT NULL,
        prompt_tokens INTEGER NOT NULL DEFAULT 0,
        completion_tokens INTEGER NOT NULL DEFAULT 0,
        latency_ms INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS ix_workspace_updated ON workspace_records(collection, deleted_at, updated_at)",
    "CREATE INDEX IF NOT EXISTS ix_usage_day ON llm_usage(day)",
]

# 旧库补列：建表语句带 user_id，老库靠这里 ALTER（幂等）。
# (表, 列, 列定义) —— 列定义必须与建表语句一致。
ENSURE_COLUMNS = [
    ("workspace_records", "user_id", "TEXT NOT NULL DEFAULT ''"),
    ("llm_usage", "user_id", "TEXT NOT NULL DEFAULT ''"),
]


def ensure_columns(conn) -> None:
    """对已有库补齐增量列（新建库建表已含全字段，此处为幂等空操作）。"""
    for table, column, definition in ENSURE_COLUMNS:
        existing = {row[1] for row in conn.execute(f'PRAGMA table_info("{table}")')}
        if existing and column not in existing:
            conn.execute(f'ALTER TABLE "{table}" ADD COLUMN "{column}" {definition}')
