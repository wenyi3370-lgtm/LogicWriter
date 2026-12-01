"""启动守护回归：单实例锁与 ensure_test_user 的真实库红线。"""

import pytest

from app.core.config import DATA_DIR
from app.core.single_instance import SingleInstanceError, SingleInstanceLock
from app.repositories import db


def test_single_instance_lock_excludes_second_holder(tmp_path):
    lock = SingleInstanceLock()
    lock.acquire(tmp_path)
    try:
        second = SingleInstanceLock()
        with pytest.raises(SingleInstanceError):
            second.acquire(tmp_path)
    finally:
        lock.release()
    # 释放后可重新获取（进程退出后 OS 释放的等价语义）
    lock.acquire(tmp_path)
    lock.release()


def test_single_instance_error_names_the_lock_path(tmp_path):
    first = SingleInstanceLock()
    first.acquire(tmp_path)
    try:
        second = SingleInstanceLock()
        with pytest.raises(SingleInstanceError) as exc_info:
            second.acquire(tmp_path)
        assert "logicwriter.lock" in str(exc_info.value)
    finally:
        first.release()


def test_lock_follows_database_directory(tmp_path):
    """锁跟随数据库目录：不同库目录互不阻塞（测试/验收的隔离前提）。"""
    first = SingleInstanceLock()
    first.acquire(tmp_path)
    try:
        second = SingleInstanceLock()
        second.acquire(tmp_path / "other-db")  # 不同目录：不抛错
        second.release()
    finally:
        first.release()


def test_ensure_test_user_refuses_real_database(monkeypatch):
    """事故回归：测试助手在真实库上必须直接拒绝（防测试账号写进生产库）。"""
    from app.services import auth_service

    monkeypatch.setattr(db, "DB_FILE", DATA_DIR / "logicwriter.db")
    with pytest.raises(RuntimeError, match="真实数据库"):
        auth_service.ensure_test_user()


def test_ensure_test_user_works_on_temp_db():
    """临时库上照常工作（conftest 的正常路径）。"""
    from app.services import auth_service

    uid = auth_service.ensure_test_user()
    assert uid == "u-test"
