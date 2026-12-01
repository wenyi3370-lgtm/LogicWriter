"""v2 schema 测试：去重、外键级联、连接参数、feedback_events 与 Alembic 迁移。"""

import sqlite3
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config

from app.repositories import db, feedback_repository, user_corpus_repository
from app.services import user_corpus

BACKEND_DIR = Path(__file__).resolve().parents[1]

# v0 平铺表（与迁移前线上库一致）
V0_SCHEMA = """
CREATE TABLE IF NOT EXISTS user_segments (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    title      TEXT NOT NULL DEFAULT '',
    domain     TEXT NOT NULL DEFAULT 'general_academic',
    text       TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE TABLE IF NOT EXISTS correction_memory (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    original            TEXT NOT NULL,
    edited              TEXT NOT NULL,
    context             TEXT NOT NULL DEFAULT '',
    removed_patterns    TEXT NOT NULL DEFAULT '[]',
    learned_preferences TEXT NOT NULL DEFAULT '[]',
    created_at          TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
"""


def _schema_signature(path) -> dict:
    """表 -> 列与索引的规范化签名，用于 init_db 与迁移终态的一致性比较。

    alembic_version 只存在于迁移过的库，比较时排除。
    """
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        tables = sorted(
            r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%' AND name != 'alembic_version'"
            )
        )
        sig = {}
        for table in tables:
            cols = [
                (r["name"], r["type"], r["notnull"], r["dflt_value"], r["pk"])
                for r in conn.execute(f"PRAGMA table_info({table})")
            ]
            indexes = sorted(
                (r["name"], r["unique"]) for r in conn.execute(f"PRAGMA index_list({table})")
            )
            sig[table] = {"columns": cols, "indexes": indexes}
        return sig
    finally:
        conn.close()


# ---- 连接参数与 schema ----

def test_wal_busy_timeout_and_foreign_keys_enabled():
    with db.db() as conn:
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == 5000
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1


def test_v2_tables_exist():
    with db.db() as conn:
        tables = {
            r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )
        }
    assert {"corpus_sources", "corpus_segments", "feedback_events", "correction_memory"} <= tables
    assert "user_segments" not in tables


# ---- 去重与来源 ----

def test_upload_dedupes_by_text_hash():
    first = user_corpus.upload_articles(
        [{"title": "文A", "content": "这是第一句话，长度足够入库。这是第二句话，也不算短。"}]
    )
    assert first["segments"] == 2
    assert first["articles"] == 1

    second = user_corpus.upload_articles([{"title": "文B", "content": "这是第一句话，长度足够入库。"}])
    assert second["segments"] == 0, "重复内容不应再次入库"
    assert second["articles"] == 1, "提交计数与之前口径一致"

    assert user_corpus_repository.count_segments() == 2
    assert user_corpus_repository.count_articles() == 1, "全部切片重复的来源不保留"


def test_clear_removes_sources_and_segments():
    user_corpus.upload_articles([{"title": "文A", "content": "这是一段足够长的测试内容。"}])
    deleted = user_corpus.clear_corpus()
    assert deleted == {"deleted": 1}
    assert user_corpus_repository.count_segments() == 0
    assert user_corpus_repository.count_articles() == 0


def test_foreign_key_enforced():
    from app.repositories.db import db as db_ctx

    with pytest.raises(sqlite3.IntegrityError):
        with db_ctx() as conn:
            conn.execute(
                "INSERT INTO corpus_segments (source_id, text, text_hash) VALUES (999, '孤儿切片', 'hash-orphan')"
            )


# ---- feedback_events ----

def test_feedback_events_roundtrip():
    assert feedback_repository.count_events() == 0
    event_id = feedback_repository.add_event(
        "accepted",
        section="results",
        document_type="academic_paper",
        payload={"issue": "sentence-1", "action": "keep"},
    )
    events = feedback_repository.recent_events()
    assert feedback_repository.count_events() == 1
    assert events[0]["id"] == event_id
    assert events[0]["event_type"] == "accepted"
    assert events[0]["payload"] == {"issue": "sentence-1", "action": "keep"}


# ---- Alembic 迁移 ----

def _run_alembic_upgrade(db_path, monkeypatch) -> None:
    monkeypatch.setenv("LW_DB_PATH", str(db_path))
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    command.upgrade(config, "head")


def test_migration_moves_dedupes_and_drops_old_table(tmp_path, monkeypatch):
    old_db = tmp_path / "old.db"
    conn = sqlite3.connect(old_db)
    conn.executescript(V0_SCHEMA)
    # 两条不同来源；第三条与第一条内容重复（跨来源去重）
    conn.executemany(
        "INSERT INTO user_segments (title, domain, text) VALUES (?, ?, ?)",
        [
            ("文章一", "public_management", "制度压力显著影响地方行为选择，这一点已有充分证据。"),
            ("文章二", "general_academic", "技术采纳的路径依赖特征值得进一步研究与分析。"),
            ("文章三", "public_management", "制度压力显著影响地方行为选择，这一点已有充分证据。"),
        ],
    )
    conn.commit()
    conn.close()

    _run_alembic_upgrade(old_db, monkeypatch)

    conn = sqlite3.connect(old_db)
    conn.row_factory = sqlite3.Row
    try:
        tables = {
            r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )
        }
        assert "user_segments" not in tables
        assert {"corpus_sources", "corpus_segments", "feedback_events", "correction_memory"} <= tables

        segments = [r["text"] for r in conn.execute("SELECT text FROM corpus_segments ORDER BY id")]
        assert len(segments) == 2, "跨来源重复切片应去重"
        sources = conn.execute("SELECT COUNT(*) FROM corpus_sources").fetchone()[0]
        assert sources == 2, "来源按 (title, domain) 归并"
        # 授权与来源类型字段已带上
        license_value = conn.execute("SELECT DISTINCT license FROM corpus_sources").fetchone()[0]
        assert license_value == "user_provided"
    finally:
        conn.close()


def test_migration_endpoint_matches_init_db_schema(tmp_path, monkeypatch):
    upgraded = tmp_path / "upgraded.db"
    conn = sqlite3.connect(upgraded)
    conn.executescript(V0_SCHEMA)
    conn.commit()
    conn.close()

    _run_alembic_upgrade(upgraded, monkeypatch)

    fresh = tmp_path / "fresh.db"
    db.use_temp_db(fresh)
    db.init_db()

    assert _schema_signature(upgraded) == _schema_signature(fresh), (
        "Alembic 迁移终态与 init_db 建出的 schema 必须一致"
    )


def test_downgrade_recreates_flat_table(tmp_path, monkeypatch):
    old_db = tmp_path / "old.db"
    conn = sqlite3.connect(old_db)
    conn.executescript(V0_SCHEMA)
    conn.execute(
        "INSERT INTO user_segments (title, domain, text) VALUES ('文一', 'public_management', '一段足够长的测试内容。')"
    )
    conn.commit()
    conn.close()

    _run_alembic_upgrade(old_db, monkeypatch)

    monkeypatch.setenv("LW_DB_PATH", str(old_db))
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    command.downgrade(config, "base")

    conn = sqlite3.connect(old_db)
    conn.row_factory = sqlite3.Row
    try:
        tables = {
            r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )
        }
        assert "corpus_segments" not in tables
        rows = [dict(r) for r in conn.execute("SELECT title, domain, text FROM user_segments")]
        assert rows == [{"title": "文一", "domain": "public_management", "text": "一段足够长的测试内容。"}]
    finally:
        conn.close()


# ---- FTS5 索引（0002 / 决策 37）----

_FTS_MATCH_HIT = (
    "SELECT s.id FROM corpus_segments_fts f JOIN corpus_segments s ON s.id = f.rowid "
    "WHERE corpus_segments_fts MATCH '\"制度压力\"'"
)


def test_fts_index_synced_by_triggers_on_upload():
    user_corpus.upload_articles([{"title": "文A", "content": "制度压力显著影响地方行为选择。"}])
    with db.db() as conn:
        assert db.fts_table_exists(conn)
        hits = conn.execute(_FTS_MATCH_HIT).fetchall()
    assert len(hits) == 1, "上传后 INSERT 触发器应把切片写入 FTS 索引"


def test_fts_index_cleared_with_corpus():
    user_corpus.upload_articles([{"title": "文A", "content": "这是一段足够长的测试内容。"}])
    user_corpus.clear_corpus()
    with db.db() as conn:
        n = conn.execute("SELECT COUNT(*) FROM corpus_segments_fts").fetchone()[0]
    assert n == 0, "清空语料后索引不应残留条目"


def test_init_db_backfills_fts_for_preexisting_segments(tmp_path):
    """模拟「0001 时代建库、升级到带 FTS 的代码」：init_db 应幂等回填。"""
    legacy = tmp_path / "legacy.db"
    conn = sqlite3.connect(legacy)
    conn.executescript("""
        CREATE TABLE corpus_sources (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL DEFAULT '',
            source_type TEXT NOT NULL DEFAULT 'user_upload',
            domain TEXT NOT NULL DEFAULT 'general_academic',
            license TEXT NOT NULL DEFAULT 'user_provided',
            created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
        );
        CREATE TABLE corpus_segments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_id INTEGER NOT NULL REFERENCES corpus_sources(id) ON DELETE CASCADE,
            text TEXT NOT NULL,
            text_hash TEXT NOT NULL UNIQUE,
            genre TEXT NOT NULL DEFAULT '',
            section TEXT NOT NULL DEFAULT '',
            quality_score REAL,
            created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
        );
        INSERT INTO corpus_segments (source_id, text, text_hash)
        VALUES (1, '旧库遗留的制度压力片段。', 'hash-legacy');
    """)
    conn.commit()
    conn.close()

    db.use_temp_db(legacy)
    db.init_db()

    with db.db() as conn:
        n = conn.execute("SELECT COUNT(*) FROM corpus_segments_fts").fetchone()[0]
    assert n == 1, "init_db 应把升级前已存在的切片回填进索引"


def test_fts_unavailable_skips_table(monkeypatch, tmp_path):
    """trigram 不可用的环境：init_db 跳过 FTS，主表照常（检索层据此降级）。"""
    monkeypatch.setattr(db, "fts_trigram_supported", lambda: False)
    db.use_temp_db(tmp_path / "nof.db")
    db.init_db()
    with db.db() as conn:
        assert not db.fts_table_exists(conn)
        tables = {
            r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )
        }
    assert {"corpus_sources", "corpus_segments", "feedback_events", "correction_memory"} <= tables


def test_migration_0002_creates_backfills_and_syncs_fts(tmp_path, monkeypatch):
    old_db = tmp_path / "old.db"
    conn = sqlite3.connect(old_db)
    conn.executescript(V0_SCHEMA)
    conn.execute(
        "INSERT INTO user_segments (title, domain, text) VALUES ('文一', 'public_management', '旧数据里的制度压力片段。')"
    )
    conn.commit()
    conn.close()

    _run_alembic_upgrade(old_db, monkeypatch)

    conn = sqlite3.connect(old_db)
    conn.row_factory = sqlite3.Row
    try:
        assert conn.execute("SELECT COUNT(*) FROM corpus_segments_fts").fetchone()[0] == 1, "0002 应回填既有数据"
        assert len(conn.execute(_FTS_MATCH_HIT).fetchall()) == 1
        # 迁移侧触发器就位：新写入同步进索引
        conn.execute("INSERT INTO corpus_sources (title) VALUES ('文二')")
        conn.execute(
            "INSERT INTO corpus_segments (source_id, text, text_hash) VALUES (1, '新追加的技术采纳路径片段。', 'hash-new')"
        )
        conn.commit()
        assert conn.execute("SELECT COUNT(*) FROM corpus_segments_fts").fetchone()[0] == 2
    finally:
        conn.close()


def test_migration_0002_downgrade_drops_fts(tmp_path, monkeypatch):
    old_db = tmp_path / "old.db"
    conn = sqlite3.connect(old_db)
    conn.executescript(V0_SCHEMA)
    conn.execute(
        "INSERT INTO user_segments (title, domain, text) VALUES ('文一', 'public_management', '一段足够长的测试内容。')"
    )
    conn.commit()
    conn.close()

    _run_alembic_upgrade(old_db, monkeypatch)

    monkeypatch.setenv("LW_DB_PATH", str(old_db))
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    command.downgrade(config, "0001")

    conn = sqlite3.connect(old_db)
    conn.row_factory = sqlite3.Row
    try:
        tables = {
            r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )
        }
        assert "corpus_segments_fts" not in tables, "downgrade 应删除 FTS 虚拟表"
        assert conn.execute("SELECT COUNT(*) FROM corpus_segments").fetchone()[0] == 1, "内容表数据不受影响"
    finally:
        conn.close()
