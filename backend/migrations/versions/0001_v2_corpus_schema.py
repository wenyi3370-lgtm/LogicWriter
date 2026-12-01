"""v2 语料 schema：corpus_sources / corpus_segments / feedback_events。

- 新库（经 init_db）与旧库（经本迁移）的终态 schema 一致（测试锁定）；
- 旧 user_segments 数据按 (title, domain) 归并为来源，切片以 sha256
  去重后迁移，之后删除旧表；内容指纹算法与
  app.repositories.user_corpus_repository.text_hash 相同（strip 后 sha256）；
- downgrade 把切片拼回平铺的 user_segments，指纹与 quality_score 丢失。
"""

import hashlib

from alembic import op
from sqlalchemy import text

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

_CORRECTION_MEMORY = """
CREATE TABLE IF NOT EXISTS correction_memory (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    original            TEXT NOT NULL,
    edited              TEXT NOT NULL,
    context             TEXT NOT NULL DEFAULT '',
    removed_patterns    TEXT NOT NULL DEFAULT '[]',
    learned_preferences TEXT NOT NULL DEFAULT '[]',
    created_at          TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
)
"""

_CREATE_STATEMENTS = [
    """
    CREATE TABLE IF NOT EXISTS corpus_sources (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        title       TEXT NOT NULL DEFAULT '',
        source_type TEXT NOT NULL DEFAULT 'user_upload',
        domain      TEXT NOT NULL DEFAULT 'general_academic',
        license     TEXT NOT NULL DEFAULT 'user_provided',
        created_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS corpus_segments (
        id            INTEGER PRIMARY KEY AUTOINCREMENT,
        source_id     INTEGER NOT NULL REFERENCES corpus_sources(id) ON DELETE CASCADE,
        text          TEXT NOT NULL,
        text_hash     TEXT NOT NULL UNIQUE,
        genre         TEXT NOT NULL DEFAULT '',
        section       TEXT NOT NULL DEFAULT '',
        quality_score REAL,
        created_at    TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_corpus_segments_source ON corpus_segments(source_id)",
    """
    CREATE TABLE IF NOT EXISTS feedback_events (
        id            INTEGER PRIMARY KEY AUTOINCREMENT,
        event_type    TEXT NOT NULL,
        section       TEXT NOT NULL DEFAULT '',
        document_type TEXT NOT NULL DEFAULT '',
        payload       TEXT NOT NULL DEFAULT '{}',
        created_at    TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
    )
    """,
    _CORRECTION_MEMORY,
]

_USER_SEGMENTS = """
CREATE TABLE IF NOT EXISTS user_segments (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    title      TEXT NOT NULL DEFAULT '',
    domain     TEXT NOT NULL DEFAULT 'general_academic',
    text       TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
)
"""


def _hash(text_value: str) -> str:
    return hashlib.sha256(text_value.strip().encode("utf-8")).hexdigest()


def upgrade() -> None:
    for statement in _CREATE_STATEMENTS:
        op.execute(statement)

    bind = op.get_bind()
    old_table = bind.execute(
        text("SELECT name FROM sqlite_master WHERE type='table' AND name='user_segments'")
    ).fetchone()
    if old_table is None:
        return

    rows = bind.execute(
        text("SELECT title, domain, text FROM user_segments ORDER BY id")
    ).fetchall()
    sources: dict = {}
    for row in rows:
        key = (row.title or "", row.domain or "general_academic")
        if key not in sources:
            result = bind.execute(
                text(
                    "INSERT INTO corpus_sources (title, source_type, domain, license) "
                    "VALUES (:title, 'user_upload', :domain, 'user_provided')"
                ),
                {"title": key[0], "domain": key[1]},
            )
            sources[key] = int(result.lastrowid)
        bind.execute(
            text(
                "INSERT OR IGNORE INTO corpus_segments (source_id, text, text_hash) "
                "VALUES (:source_id, :text, :hash)"
            ),
            {"source_id": sources[key], "text": row.text, "hash": _hash(row.text)},
        )
    # 全部切片重复的来源不保留
    bind.execute(
        text("DELETE FROM corpus_sources WHERE id NOT IN (SELECT DISTINCT source_id FROM corpus_segments)")
    )
    op.drop_table("user_segments")


def downgrade() -> None:
    op.execute(_USER_SEGMENTS)
    bind = op.get_bind()
    rows = bind.execute(
        text(
            "SELECT s.text, src.title, src.domain FROM corpus_segments s "
            "JOIN corpus_sources src ON src.id = s.source_id ORDER BY s.id"
        )
    ).fetchall()
    for row in rows:
        bind.execute(
            text("INSERT INTO user_segments (title, domain, text) VALUES (:title, :domain, :text)"),
            {"title": row.title, "domain": row.domain, "text": row.text},
        )
    op.drop_table("corpus_segments")
    op.drop_table("corpus_sources")
    op.drop_table("feedback_events")
