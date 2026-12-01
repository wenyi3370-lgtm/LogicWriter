"""0002:用户语料 FTS5 索引（外部内容表 + 触发器 + 全量回填）。

- FTS DDL 与 app.repositories.db.init_db 保持一致（终态一致性有测试
  锁定）；trigram tokenizer 需要 SQLite ≥ 3.34，两侧使用相同的探测
  逻辑，不可用时跳过建表（检索层自动回退全量扫描），迁移仍标记完成；
- 外部内容表不复制文本，回填用 rebuild 命令从内容表重建索引；
- downgrade 按依赖顺序先删 FTS（触发器 + 虚拟表，shadow 表随虚拟表
  一并删除），再由 0001 的 downgrade 删除内容表。
"""

import sqlite3

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

# 与 app.repositories.db._FTS_SCHEMA 同步维护（op.execute 不支持多语句，拆为列表）
_FTS_STATEMENTS = [
    """
    CREATE VIRTUAL TABLE IF NOT EXISTS corpus_segments_fts USING fts5(
        text,
        content='corpus_segments',
        content_rowid='id',
        tokenize='trigram'
    )
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_corpus_segments_fts_ai AFTER INSERT ON corpus_segments BEGIN
        INSERT INTO corpus_segments_fts(rowid, text) VALUES (new.id, new.text);
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_corpus_segments_fts_ad AFTER DELETE ON corpus_segments BEGIN
        INSERT INTO corpus_segments_fts(corpus_segments_fts, rowid, text) VALUES ('delete', old.id, old.text);
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_corpus_segments_fts_au AFTER UPDATE ON corpus_segments BEGIN
        INSERT INTO corpus_segments_fts(corpus_segments_fts, rowid, text) VALUES ('delete', old.id, old.text);
        INSERT INTO corpus_segments_fts(rowid, text) VALUES (new.id, new.text);
    END
    """,
]

# 回填用 FTS5 官方 rebuild 命令。实测教训：不要用
# 「INSERT..SELECT + WHERE id NOT IN (SELECT rowid FROM fts)」回填——在 INSERT 的
# SELECT 里读目标 FTS 表自身会导致词索引静默损坏（rowid 在、词不在，MATCH 永远为空）。
_FTS_REBUILD = "INSERT INTO corpus_segments_fts(corpus_segments_fts) VALUES ('rebuild')"


def _trigram_supported() -> bool:
    """与 app.repositories.db.fts_trigram_supported 相同的探测逻辑。"""
    probe = sqlite3.connect(":memory:")
    try:
        probe.execute("CREATE VIRTUAL TABLE fts_probe USING fts5(x, tokenize='trigram')")
        return True
    except sqlite3.Error:
        return False
    finally:
        probe.close()


def upgrade() -> None:
    if not _trigram_supported():
        return
    for statement in _FTS_STATEMENTS:
        op.execute(statement)
    op.execute(_FTS_REBUILD)


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_corpus_segments_fts_au")
    op.execute("DROP TRIGGER IF EXISTS trg_corpus_segments_fts_ad")
    op.execute("DROP TRIGGER IF EXISTS trg_corpus_segments_fts_ai")
    op.execute("DROP TABLE IF EXISTS corpus_segments_fts")
