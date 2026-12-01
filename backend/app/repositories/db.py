"""数据访问层：SQLite 连接、建表与连接参数。

v2 schema（迭代 1，docs/HANDOFF.md 第 5 节）：语料拆为 corpus_sources
（来源与授权）与 corpus_segments（切片，text_hash 全局去重），新增
feedback_events（反馈事件，迭代 3 消费）；correction_memory 保留。
已有 v0 库通过 Alembic 迁移（backend/migrations）；init_db 只负责
新建库与测试库的当前 schema，两者终态一致（有测试锁定）。

迭代 2（决策 37）：用户语料加 FTS5 外部内容索引（trigram tokenizer），
触发器保持同步；trigram 需要 SQLite ≥ 3.34，不可用时整体跳过，
检索层自动回退全量扫描（与 LLM 模板降级同哲学，不隐瞒）。
"""

import logging
import sqlite3
import threading
from contextlib import contextmanager
from typing import Iterator

from app.core.config import DB_FILE
from app.core.workspace_schema import WORKSPACE_STATEMENTS, ensure_columns

logger = logging.getLogger("logicwriter.db")
ACCESS_LOCK = threading.RLock()

_SCHEMA = """
CREATE TABLE IF NOT EXISTS corpus_sources (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    title       TEXT NOT NULL DEFAULT '',
    source_type TEXT NOT NULL DEFAULT 'user_upload',
    domain      TEXT NOT NULL DEFAULT 'general_academic',
    license     TEXT NOT NULL DEFAULT 'user_provided',
    created_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    user_id     TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS corpus_segments (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    source_id     INTEGER NOT NULL REFERENCES corpus_sources(id) ON DELETE CASCADE,
    text          TEXT NOT NULL,
    text_hash     TEXT NOT NULL UNIQUE,
    genre         TEXT NOT NULL DEFAULT '',
    section       TEXT NOT NULL DEFAULT '',
    quality_score REAL,
    created_at    TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    user_id       TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_corpus_segments_source ON corpus_segments(source_id);

CREATE TABLE IF NOT EXISTS feedback_events (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    event_type    TEXT NOT NULL,
    section       TEXT NOT NULL DEFAULT '',
    document_type TEXT NOT NULL DEFAULT '',
    payload       TEXT NOT NULL DEFAULT '{}',
    created_at    TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    user_id       TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS correction_memory (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    original            TEXT NOT NULL,
    edited              TEXT NOT NULL,
    context             TEXT NOT NULL DEFAULT '',
    removed_patterns    TEXT NOT NULL DEFAULT '[]',
    learned_preferences TEXT NOT NULL DEFAULT '[]',
    created_at          TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    user_id             TEXT NOT NULL DEFAULT ''
);

-- 第一部分改造：官方文体/细分类/分层规则与官方提示词版本的落库目录。
-- 内容由 services/catalog_seed.py 从 seed_data 幂等写入；管理员维护的官方
-- 新版本也落在这里。用户自建数据仍走 workspace_records（自带归属/回收站）。
CREATE TABLE IF NOT EXISTS official_catalog (
    kind       TEXT NOT NULL,
    id         TEXT NOT NULL,
    version    TEXT NOT NULL DEFAULT '',
    payload    TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    PRIMARY KEY (kind, id)
);
"""

# 多用户增量列：新建库建表已含 user_id；旧库启动与备份恢复时幂等补列。
# text_hash 唯一约束保持全局，但指纹自多用户版起按 (user_id, 文本) 计算，
# 跨用户同文不再互斥（旧库由迁移步骤重算，见 auth_service.assign_orphans）。
_USER_SCHEMA_ENSURE = [
    ("corpus_sources", "user_id", "TEXT NOT NULL DEFAULT ''"),
    ("corpus_segments", "user_id", "TEXT NOT NULL DEFAULT ''"),
    ("feedback_events", "user_id", "TEXT NOT NULL DEFAULT ''"),
    ("correction_memory", "user_id", "TEXT NOT NULL DEFAULT ''"),
]

# FTS5 外部内容索引（决策 37）：content 指向 corpus_segments，零文本冗余；
# 触发器按 SQLite 官方模式同步（外部内容表的删除需带旧值走 'delete' 命令）。
# 迁移 0002 使用同一组 DDL——两侧必须同步修改（终态一致性有测试锁定）。
_FTS_SCHEMA = """
CREATE VIRTUAL TABLE IF NOT EXISTS corpus_segments_fts USING fts5(
    text,
    content='corpus_segments',
    content_rowid='id',
    tokenize='trigram'
);
CREATE TRIGGER IF NOT EXISTS trg_corpus_segments_fts_ai AFTER INSERT ON corpus_segments BEGIN
    INSERT INTO corpus_segments_fts(rowid, text) VALUES (new.id, new.text);
END;
CREATE TRIGGER IF NOT EXISTS trg_corpus_segments_fts_ad AFTER DELETE ON corpus_segments BEGIN
    INSERT INTO corpus_segments_fts(corpus_segments_fts, rowid, text) VALUES ('delete', old.id, old.text);
END;
CREATE TRIGGER IF NOT EXISTS trg_corpus_segments_fts_au AFTER UPDATE ON corpus_segments BEGIN
    INSERT INTO corpus_segments_fts(corpus_segments_fts, rowid, text) VALUES ('delete', old.id, old.text);
    INSERT INTO corpus_segments_fts(rowid, text) VALUES (new.id, new.text);
END;
"""

# 回填用 FTS5 官方 rebuild 命令（从内容表全量重建索引）。实测教训：
# 不要用「INSERT..SELECT + WHERE id NOT IN (SELECT rowid FROM fts)」做增量回填——
# 在 INSERT 的 SELECT 里读目标 FTS 表自身会导致词索引静默损坏（rowid 在、词不在，
# MATCH 永远为空）；rebuild 幂等且从内容表重建，计数相等时跳过以省启动开销。
_FTS_REBUILD = "INSERT INTO corpus_segments_fts(corpus_segments_fts) VALUES ('rebuild')"


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_FILE)
    conn.row_factory = sqlite3.Row
    # 每连接开启外键与忙等；WAL 是库文件级持久设置，init_db 时设置一次
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


@contextmanager
def db() -> Iterator[sqlite3.Connection]:
    """短连接上下文。用完即关，避免跨线程共享连接。"""
    with ACCESS_LOCK:
        conn = _connect()
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()


def fts_trigram_supported() -> bool:
    """当前 SQLite 是否支持 FTS5 trigram tokenizer（需要 ≥ 3.34）。"""
    probe = sqlite3.connect(":memory:")
    try:
        probe.execute("CREATE VIRTUAL TABLE fts_probe USING fts5(x, tokenize='trigram')")
        return True
    except sqlite3.Error:
        return False
    finally:
        probe.close()


def fts_table_exists(conn: sqlite3.Connection) -> bool:
    """corpus_segments_fts 是否已建（降级路径探测用）。"""
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='corpus_segments_fts'"
    ).fetchone()
    return row is not None


def ensure_user_columns(conn) -> None:
    """幂等补齐旧库的用户归属列（新库建表已含全字段，此处为空操作）。"""
    for table, column, definition in _USER_SCHEMA_ENSURE:
        existing = {row[1] for row in conn.execute(f'PRAGMA table_info("{table}")')}
        if existing and column not in existing:
            conn.execute(f'ALTER TABLE "{table}" ADD COLUMN "{column}" {definition}')


def init_db() -> None:
    """建表并启用 WAL。幂等，应用启动时调用一次。

    顺序：内容表 → 旧库补 user_id 列 → workspace 表与索引（索引引用
    user_id，必须发生在补列之后，否则旧库上报 no such column）。
    """
    DB_FILE.parent.mkdir(parents=True, exist_ok=True)
    with db() as conn:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(_SCHEMA)
        ensure_user_columns(conn)
        ensure_columns(conn)
        for statement in WORKSPACE_STATEMENTS:
            conn.execute(statement)
        if not fts_trigram_supported():
            logger.warning(
                "SQLite 缺少 FTS5 trigram tokenizer，用户语料检索退化为全量扫描",
                extra={"event": "fts_unavailable"},
            )
            return
        try:
            conn.executescript(_FTS_SCHEMA)
            needs_rebuild = conn.execute(
                "SELECT (SELECT COUNT(*) FROM corpus_segments) != (SELECT COUNT(*) FROM corpus_segments_fts)"
            ).fetchone()[0]
            if needs_rebuild:
                # 「0001 时代建库、升级到带 FTS 的代码」的旧库：计数差说明索引缺失
                conn.executescript(_FTS_REBUILD)
        except sqlite3.Error as exc:
            # 索引建不起来时自愈为无 FTS 状态：保证「FTS 表存在 ⟺ 索引可用」，
            # 检索层据此回退全量扫描，应用不因可选索引而不可启动。
            logger.warning(
                "FTS 索引初始化失败，用户语料检索退化为全量扫描",
                extra={"event": "fts_init_failed", "error": str(exc)},
            )
            conn.executescript(
                "DROP TRIGGER IF EXISTS trg_corpus_segments_fts_au;"
                "DROP TRIGGER IF EXISTS trg_corpus_segments_fts_ad;"
                "DROP TRIGGER IF EXISTS trg_corpus_segments_fts_ai;"
                "DROP TABLE IF EXISTS corpus_segments_fts;"
            )


def use_temp_db(path) -> None:
    """测试专用：把数据库切到临时文件。"""
    global DB_FILE  # noqa: F824 - 模块级单例，测试需可替换
    DB_FILE = path
