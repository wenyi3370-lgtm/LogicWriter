"""pytest 公共配置：保证 `app` 包可被导入，并把 SQLite 切到临时文件。"""

import sys
import tempfile
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import pytest

from app.core import request_context, rate_limit
from app.repositories import db

# Redirect before test-module collection can import app.main and call init_db.
_collection_db = tempfile.TemporaryDirectory(prefix="logicwriter-pytest-collection-")
db.use_temp_db(Path(_collection_db.name) / "collection.db")


@pytest.fixture(autouse=True)
def _offline_llm(monkeypatch):
    """A real local .env must never make automated tests call a paid provider."""
    from app.core.config import get_settings
    from app.services import llm_writer

    monkeypatch.setenv("LW_LLM_ENABLED", "false")
    for name, value in {"PROVIDER": "openai_compatible", "BASE_URL": "", "MODEL": "", "API_KEY": ""}.items():
        monkeypatch.setenv("LW_LLM_" + name, value)
    get_settings.cache_clear()
    llm_writer.reset_client()
    yield
    get_settings.cache_clear()
    llm_writer.reset_client()


@pytest.fixture(autouse=True)
def _temp_db(tmp_path):
    """所有测试自动使用临时数据库，不污染 backend/data。"""
    db.use_temp_db(tmp_path / "test.db")
    db.init_db()
    yield


@pytest.fixture(autouse=True)
def _user_context(_temp_db):
    """每个测试默认携带一个管理员级测试用户的上下文。

    单用户语义的既有测试无需感知多用户；多用户隔离测试用 as_user 显式
    切换或创建第二个用户。限流窗口同步清空，避免用例间串扰。
    """
    from app.services import auth_service

    rate_limit.clear()
    token = request_context.set_user_id(auth_service.ensure_test_user())
    yield
    request_context.reset(token)
    rate_limit.clear()


@pytest.fixture(autouse=True)
def _api_auth_override():
    """API 层测试默认以测试用户身份直连（覆盖登录依赖）。

    依赖覆盖函数在应用线程内执行，会同时写入请求上下文——与真实依赖
    current_user 的语义一致。鉴权/隔离的端到端行为在 test_auth_multiuser.py
    用 raw_client（无覆盖）专测。
    """
    from app.api.deps import admin_user, current_user, writer_user
    from app.main import app

    def _fake_user():
        from app.services import auth_service
        uid = request_context.current_user_id() or auth_service.ensure_test_user()
        request_context.set_user_id(uid)
        return {"id": uid, "username": "tester", "role": "admin",
                "daily_token_limit": None, "enabled": True}

    app.dependency_overrides[current_user] = _fake_user
    app.dependency_overrides[writer_user] = _fake_user
    app.dependency_overrides[admin_user] = _fake_user
    yield
    app.dependency_overrides.pop(current_user, None)
    app.dependency_overrides.pop(writer_user, None)
    app.dependency_overrides.pop(admin_user, None)


@pytest.fixture()
def as_user():
    """在用例内切换请求上下文用户：as_user(user_id, 块内生效)。"""

    def _switch(user_id: str):
        return request_context.set_user_id(user_id)

    return _switch


@pytest.fixture()
def member_user():
    """新建一个普通成员用户并切换上下文，返回其信息。"""
    from app.core import security
    from app.repositories import user_repository

    row = user_repository.create_user(
        security.new_user_id(), "member_" + security.new_user_id()[:6],
        security.hash_password("member-pass-1"), "member", None,
    )
    token = request_context.set_user_id(row["id"])
    yield row
    request_context.reset(token)


@pytest.fixture
def confirmed_kb():
    """Explicit TEST source for API/AST integration; never a production fallback."""
    from app.services import catalog_seed, knowledge_base, prompt_versions
    catalog_seed.ensure_official_catalog()
    prompt_versions.seed_official_prompts()
    uid = request_context.require_user_id()
    library = knowledge_base.create_library(uid, "public_management", "academic", "TEST 受控表达库")
    for kind in ("body", "abstract"):
        item = knowledge_base.add_item(uid, library["id"], "template", {
            "text": "材料记载【事实】。", "kind": kind,
            "source_title": "TEST 原句式资料", "source_location": "测试段落1"})
        knowledge_base.confirm_item(uid, item["id"])
    word = knowledge_base.add_item(uid, library["id"], "word", {
        "term": "材料", "source_title": "TEST 原句式资料", "source_location": "测试段落1"})
    knowledge_base.confirm_item(uid, word["id"])
    return library


@pytest.fixture
def controlled_kb(monkeypatch, confirmed_kb):
    from app.services import llm_writer
    def draft(*args, **kwargs):
        from app.services.kb_extraction import source_sentences
        facts = args[2] if len(args) > 2 else kwargs.get("facts", "")
        sentences = [s.rstrip("。！？!?") for _, _, s in source_sentences(facts)] or ["【事实】"]
        return {"text": "\n".join("T1: 材料记载" + s + "。" for s in sentences), "source": "llm"}
    monkeypatch.setattr(llm_writer, "write_draft", draft)
    return confirmed_kb
