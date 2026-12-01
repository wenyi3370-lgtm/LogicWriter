"""Alembic 迁移环境。

数据库地址优先级：环境变量 LW_DB_PATH（测试用）> alembic.ini 的
sqlalchemy.url > app.core.config.DB_FILE（默认库）。
迁移为纯 SQL（无 ORM 元数据），target_metadata 保持为 None。
"""

import os
import sys
from logging.config import fileConfig
from pathlib import Path

# 保证可以导入 app 包（alembic CLI 不一定把 backend 加入 sys.path）
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from alembic import context  # noqa: E402
from sqlalchemy import engine_from_config, pool  # noqa: E402

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = None


def _database_url() -> str:
    raw = os.environ.get("LW_DB_PATH", "")
    if raw:
        return raw if "://" in raw else f"sqlite:///{Path(raw).as_posix()}"
    configured = config.get_main_option("sqlalchemy.url")
    if configured:
        return configured
    from app.core.config import DB_FILE

    return f"sqlite:///{DB_FILE.as_posix()}"


def run_migrations_offline() -> None:
    context.configure(url=_database_url(), literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    section = config.get_section(config.config_ini_section, {})
    section["sqlalchemy.url"] = _database_url()
    connectable = engine_from_config(section, prefix="sqlalchemy.", poolclass=pool.NullPool)
    with connectable.connect() as connection:
        context.configure(connection=connection)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
