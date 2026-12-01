"""多用户内测专项回归：登录鉴权、数据隔离、存量迁移、接口权限、限流与额度。

与既有测试不同，这里用 raw_client（无依赖覆盖）走真实登录流程；
单用户语义的既有测试由 conftest 的依赖覆盖保持不变。
"""

import sqlite3

import pytest
from fastapi.testclient import TestClient

from app.core import rate_limit, request_context
from app.main import app
from app.repositories import user_corpus_repository, workspace_repository as store
from app.services import auth_service, quota
from app.services.llm_client import LLMError


@pytest.fixture()
def raw_client():
    """无依赖覆盖的客户端：依赖覆盖在 autouse 夹具里，每个用例前重装。"""
    app.dependency_overrides.clear()
    client = TestClient(app)
    yield client
    client.close()


def _login(client, username, password):
    res = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert res.status_code == 200, res.text
    return res


def _create_user_via_api(client, username, password, role="member"):
    res = client.post("/api/v1/auth/register",
                      json={"username": username, "password": password, "role": role})
    assert res.status_code == 200, res.text
    return res.json()


@pytest.fixture()
def two_users(raw_client):
    """管理员 + 成员，各自持有已登录客户端；返回 (admin_client, member_client, admin_id, member_id)。"""
    _login(raw_client, "tester", "tester-pass-1")
    me = raw_client.get("/api/v1/auth/me").json()
    _create_user_via_api(raw_client, "member-a", "member-pass-1")
    admin_client = TestClient(app)
    _login(admin_client, "tester", "tester-pass-1")
    member_client = TestClient(app)
    _login(member_client, "member-a", "member-pass-1")
    raw_client.close()
    yield admin_client, member_client, me["id"], member_client.get("/api/v1/auth/me").json()["id"]
    admin_client.close()
    member_client.close()


# ---------------- 登录与会话 ----------------

def test_password_hash_roundtrip_and_reject():
    stored = auth_service.create_user("hash-user", "hash-pass-1")
    assert auth_service.authenticate("hash-user", "hash-pass-1") is not None
    assert auth_service.authenticate("hash-user", "wrong-pass") is None
    assert stored["password_hash"].startswith("pbkdf2_sha256$")


def test_anonymous_requests_are_rejected(raw_client):
    protected_get = ["/api/v1/manuscripts", "/api/v1/system/backup",
                     "/api/v1/system/diagnostics", "/api/v1/system/usage"]
    for path in protected_get:
        assert raw_client.get(path).status_code == 401, f"{path} 匿名应 401"
    for path in ["/api/v1/generate", "/api/v1/system/restore"]:
        res = raw_client.post(path, json={} if path.endswith("generate") else None)
        assert res.status_code in (401, 422), f"{path} 匿名应 401/422，实际 {res.status_code}"
    # 健康检查与登录保持匿名可用
    assert raw_client.get("/api/health").status_code == 200
    assert raw_client.get("/api/v1/system/health").status_code == 200


def test_login_logout_me_flow(raw_client):
    res = _login(raw_client, "tester", "tester-pass-1")
    assert res.json()["role"] == "admin"
    assert "lw_session" in raw_client.cookies
    me = raw_client.get("/api/v1/auth/me")
    assert me.status_code == 200 and me.json()["username"] == "tester"
    assert raw_client.post("/api/v1/auth/logout").status_code == 200
    assert raw_client.get("/api/v1/auth/me").status_code == 401


def test_login_rejects_bad_credentials_and_disabled_user(raw_client):
    assert raw_client.post("/api/v1/auth/login",
                           json={"username": "tester", "password": "nope-nope"}).status_code == 401
    _login(raw_client, "tester", "tester-pass-1")
    created = _create_user_via_api(raw_client, "member-b", "member-pass-1")
    res = raw_client.post(f"/api/v1/auth/users/{created['id']}/enabled", json={"enabled": False})
    assert res.status_code == 200
    assert raw_client.post("/api/v1/auth/login",
                           json={"username": "member-b", "password": "member-pass-1"}).status_code == 401


def test_last_admin_cannot_be_disabled(raw_client):
    _login(raw_client, "tester", "tester-pass-1")
    me = raw_client.get("/api/v1/auth/me").json()
    res = raw_client.post(f"/api/v1/auth/users/{me['id']}/enabled", json={"enabled": False})
    assert res.status_code == 400


def test_member_cannot_manage_users(raw_client):
    _login(raw_client, "tester", "tester-pass-1")
    _create_user_via_api(raw_client, "member-c", "member-pass-1")
    member = TestClient(app)
    _login(member, "member-c", "member-pass-1")
    assert member.post("/api/v1/auth/register",
                       json={"username": "member-d", "password": "member-pass-1"}).status_code == 403
    assert member.get("/api/v1/auth/users").status_code == 403
    member.close()


def test_change_password_invalidates_other_sessions(raw_client):
    _login(raw_client, "tester", "tester-pass-1")
    second = TestClient(app)
    _login(second, "tester", "tester-pass-1")
    res = raw_client.post("/api/v1/auth/change-password",
                          json={"old_password": "tester-pass-1", "new_password": "tester-pass-2"})
    assert res.status_code == 200
    assert second.get("/api/v1/auth/me").status_code == 401, "改密后旧会话应失效"
    assert raw_client.get("/api/v1/auth/me").status_code == 200, "当前会话保留"
    second.close()


# ---------------- 数据隔离 ----------------

def test_manuscripts_are_isolated_between_users(two_users):
    admin_client, member_client, admin_id, member_id = two_users
    res = member_client.put("/api/v1/manuscripts/doc-member",
                            json={"payload": {"kind": "single", "title": "成员文稿", "data": {"final_text": "正文"}}, "expected_revision": 0})
    assert res.status_code == 200, res.text
    admin_client.put("/api/v1/manuscripts/doc-admin",
                     json={"payload": {"kind": "single", "title": "管理员文稿", "data": {"final_text": "正文"}}, "expected_revision": 0})
    member_titles = [item["title"] for item in member_client.get("/api/v1/manuscripts").json()["items"]]
    admin_titles = [item["title"] for item in admin_client.get("/api/v1/manuscripts").json()["items"]]
    assert member_titles == ["成员文稿"]
    assert admin_titles == ["管理员文稿"]
    # 跨用户按 id 访问一律 404（不暴露存在性）
    assert member_client.get("/api/v1/manuscripts/doc-admin").status_code == 404
    assert admin_client.get("/api/v1/manuscripts/doc-member").status_code == 404


def test_same_document_uploaded_by_two_users_stays_separate(two_users):
    admin_client, member_client, _, _ = two_users
    import base64
    files = {"file": ("a.txt", base64.b64encode("同一段材料文本。".encode()), "text/plain")}
    res = admin_client.post("/api/v1/documents/parse", files=files,
                            data={"save_to_library": "true"})
    assert res.status_code == 200, res.text
    admin_library = admin_client.get("/api/v1/library").json()["items"]
    assert len(admin_library) == 1
    assert member_client.get("/api/v1/library").json()["items"] == []


def test_corpus_corrections_feedback_and_preferences_are_isolated(two_users):
    admin_client, member_client, admin_id, member_id = two_users
    res = member_client.post("/api/v1/corpus/upload", json={
        "articles": [{"title": "成员文章", "content": "这是成员的个人表达片段，足够长可以被切分入库。"}]})
    assert res.status_code == 200 and res.json()["segments"] >= 1
    member_stats = member_client.get("/api/v1/corpus/stats").json()
    admin_stats = admin_client.get("/api/v1/corpus/stats").json()
    assert member_stats["segments"] >= 1 and admin_stats == {"articles": 0, "segments": 0}

    member_client.post("/api/v1/corrections", json={"original": "技术赋能治理。", "edited": "技术帮助治理。"})
    assert member_client.get("/api/v1/corrections/recent").json()["total"] == 1
    assert admin_client.get("/api/v1/corrections/recent").json()["total"] == 0

    member_client.post("/api/v1/feedback", json={
        "decision": "accept", "issue": {"rule_id": "punctuation:quotation_marks", "type": "punctuation"},
        "section": "results", "document_type": "academic_paper"})
    assert member_client.get("/api/v1/feedback/recent").json()["total"] == 1
    assert admin_client.get("/api/v1/feedback/recent").json()["total"] == 0

    member_client.post("/api/v1/preferences", json={"kind": "avoid", "value": "赋能", "genre": ""})
    member_values = [item["value"] for item in member_client.get("/api/v1/preferences").json()["items"]]
    admin_values = [item["value"] for item in admin_client.get("/api/v1/preferences").json()["items"]]
    assert "赋能" in member_values and "赋能" not in admin_values


def test_tasks_and_usage_are_isolated(two_users):
    admin_client, member_client, admin_id, member_id = two_users
    res = member_client.post("/api/v1/tasks", json={
        "kind": "single",
        "payload": {"topic": "成员主题", "section": "results", "domain": "general_academic",
                    "facts": "数值 12", "negative_constraints": [], "document_type": "academic_paper"}})
    assert res.status_code == 200, res.text
    quota.record(member_id, 500, "test-model")
    quota.record(admin_id, 900, "test-model")
    member_usage = member_client.get("/api/v1/system/usage").json()
    assert member_usage["today"]["used"] == 500
    admin_usage = admin_client.get("/api/v1/system/usage").json()
    assert admin_usage["today"]["used"] == 900
    member_llm = member_client.get("/api/v1/llm/status").json()
    assert member_llm["daily_tokens_used"] == 500


def test_task_records_invisible_across_users(two_users):
    admin_client, member_client, _, _ = two_users
    res = member_client.post("/api/v1/tasks", json={
        "kind": "single",
        "payload": {"topic": "隔离主题", "section": "results", "domain": "general_academic",
                    "facts": "", "negative_constraints": [], "document_type": "academic_paper"}})
    task_id = res.json()["id"]
    assert member_client.get(f"/api/v1/tasks/{task_id}").status_code == 200
    assert admin_client.get(f"/api/v1/tasks/{task_id}").status_code == 404


# ---------------- 存量数据迁移 ----------------

@pytest.fixture()
def fresh_legacy_db(monkeypatch):
    """清空账号表模拟"从未有过鉴权"的旧库，并固定引导管理员密码（不写引导文件）。"""
    from app.repositories import db as database
    with database.db() as conn:
        conn.execute("DELETE FROM users")
        conn.execute("DELETE FROM sessions")
    monkeypatch.setenv("LW_BOOTSTRAP_ADMIN_PASSWORD", "legacy-admin-pass")
    from app.core.config import get_settings
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_bootstrap_creates_admin_and_assigns_legacy_rows(fresh_legacy_db):
    """旧单用户库（user_id=''）在首次启动后全部归属引导管理员。"""
    store.put("manuscripts", "legacy-doc", {"kind": "single", "title": "旧稿", "data": {}}, user_id="")
    user_corpus_repository.insert_articles([{"title": "旧语料", "segments": ["旧的表达片段内容。"]}], user_id="")
    report = auth_service.ensure_bootstrap()
    assert report["admin_created"] is True
    admin = store.list_records("manuscripts", all_users=True)[0]
    assert admin["user_id"] != ""
    admin_id = admin["user_id"]
    assert store.get("manuscripts", "legacy-doc", user_id=admin_id) is not None
    assert user_corpus_repository.count_segments(admin_id) == 1
    # 幂等：再次执行不再新增归属
    second = auth_service.ensure_bootstrap()
    assert second["admin_created"] is False
    assert second["migrated"] == {}


def test_restore_of_legacy_backup_assigns_ownership(raw_client, monkeypatch, tmp_path):
    """旧版（无 user_id 列）备份可恢复，恢复后数据归属管理员、旧会话全部失效。"""
    monkeypatch.setenv("LW_BOOTSTRAP_ADMIN_PASSWORD", "legacy-admin-pass")
    from app.core.config import get_settings
    get_settings.cache_clear()
    _login(raw_client, "tester", "tester-pass-1")
    # 构造旧版结构备份：与 0003 时代一致，没有 user_id 列与 users 表
    legacy = tmp_path / "legacy.sqlite3"
    conn = sqlite3.connect(legacy)
    conn.executescript("""
        CREATE TABLE corpus_sources (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL DEFAULT '',
            source_type TEXT NOT NULL DEFAULT 'user_upload', domain TEXT NOT NULL DEFAULT 'general_academic',
            license TEXT NOT NULL DEFAULT 'user_provided', created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')));
        CREATE TABLE corpus_segments (id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_id INTEGER NOT NULL REFERENCES corpus_sources(id) ON DELETE CASCADE,
            text TEXT NOT NULL, text_hash TEXT NOT NULL UNIQUE, genre TEXT NOT NULL DEFAULT '',
            section TEXT NOT NULL DEFAULT '', quality_score REAL,
            created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')));
        CREATE TABLE correction_memory (id INTEGER PRIMARY KEY AUTOINCREMENT, original TEXT NOT NULL, edited TEXT NOT NULL,
            context TEXT NOT NULL DEFAULT '', removed_patterns TEXT NOT NULL DEFAULT '[]',
            learned_preferences TEXT NOT NULL DEFAULT '[]', created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')));
        CREATE TABLE feedback_events (id INTEGER PRIMARY KEY AUTOINCREMENT, event_type TEXT NOT NULL,
            section TEXT NOT NULL DEFAULT '', document_type TEXT NOT NULL DEFAULT '',
            payload TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')));
        CREATE TABLE workspace_records (collection TEXT NOT NULL, id TEXT NOT NULL, payload TEXT NOT NULL,
            revision INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
            deleted_at TEXT, PRIMARY KEY (collection, id));
        CREATE TABLE workspace_versions (collection TEXT NOT NULL, record_id TEXT NOT NULL, revision INTEGER NOT NULL,
            payload TEXT NOT NULL, reason TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL,
            PRIMARY KEY (collection, record_id, revision));
        CREATE TABLE llm_usage (id INTEGER PRIMARY KEY AUTOINCREMENT, day TEXT NOT NULL, model TEXT NOT NULL DEFAULT '',
            tokens INTEGER NOT NULL, prompt_tokens INTEGER NOT NULL DEFAULT 0, completion_tokens INTEGER NOT NULL DEFAULT 0,
            latency_ms INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL);
        INSERT INTO workspace_records(collection,id,payload,revision,created_at,updated_at)
            VALUES('manuscripts','old-doc','{"kind": "single", "title": "旧版文稿"}',1,'2026-01-01','2026-01-01');
    """)
    conn.commit()
    conn.close()
    content = legacy.read_bytes()
    res = raw_client.post("/api/v1/system/restore", files={"file": ("legacy.sqlite3", content)})
    assert res.status_code == 200, res.text
    admin = store.list_records("manuscripts", all_users=True)[0]
    assert admin["id"] == "old-doc" and admin["user_id"] != ""
    # 旧会话已作废：当前 Cookie 失效
    assert raw_client.get("/api/v1/auth/me").status_code == 401
    # 引导管理员可以登录并看到迁移过来的数据
    assert raw_client.post("/api/v1/auth/login",
                           json={"username": "admin", "password": "legacy-admin-pass"}).status_code == 200
    titles = [item["title"] for item in raw_client.get("/api/v1/manuscripts").json()["items"]]
    assert "旧版文稿" in titles


# ---------------- 接口权限 ----------------

def test_backup_and_restore_require_admin(two_users):
    admin_client, member_client, _, _ = two_users
    assert member_client.get("/api/v1/system/backup").status_code == 403
    assert member_client.get("/api/v1/system/diagnostics").status_code == 403
    res = admin_client.get("/api/v1/system/backup")
    assert res.status_code == 200 and res.content.startswith(b"SQLite format 3\x00")
    admin_id = admin_client.get("/api/v1/auth/me").json()["id"]
    admin_client.put(f"/api/v1/auth/users/{admin_id}/quota", json={"daily_token_limit": 123})
    me = admin_client.get("/api/v1/auth/me").json()
    assert me["daily_token_limit"] == 123


def test_original_document_download_requires_owner(two_users):
    admin_client, member_client, _, _ = two_users
    import base64
    files = {"file": ("own.txt", base64.b64encode("原始材料内容。".encode()), "text/plain")}
    res = admin_client.post("/api/v1/documents/parse", files=files,
                            data={"save_to_library": "true", "keep_original": "true"})
    assert res.status_code == 200
    source_id = admin_client.get("/api/v1/library").json()["items"][0]["id"]
    assert admin_client.get(f"/api/v1/library/{source_id}/original").status_code == 200
    assert member_client.get(f"/api/v1/library/{source_id}/original").status_code == 404
    assert member_client.get(f"/api/v1/library/{source_id}").status_code == 404


# ---------------- 限流与额度 ----------------

def test_rate_limit_buckets_block_excess(monkeypatch):
    rate_limit.clear()
    assert rate_limit.hit("write:u1", 2)
    assert rate_limit.hit("write:u1", 2)
    assert not rate_limit.hit("write:u1", 2)
    assert rate_limit.hit("write:u2", 2), "不同用户互不影响"
    rate_limit.clear()


def test_write_endpoints_rate_limited_per_user(raw_client, monkeypatch):
    monkeypatch.setenv("LW_RATE_LIMIT_WRITE", "2")
    from app.core.config import get_settings
    get_settings.cache_clear()
    rate_limit.clear()
    try:
        _login(raw_client, "tester", "tester-pass-1")
        payload = {"topic": "限流", "section": "results", "domain": "general_academic",
                   "facts": "", "negative_constraints": [], "document_type": "academic_paper"}
        assert raw_client.post("/api/v1/generate", json=payload).status_code == 400
        assert raw_client.post("/api/v1/generate", json=payload).status_code == 400
        third = raw_client.post("/api/v1/generate", json=payload)
        assert third.status_code == 429
        assert third.json()["error"]["code"] == "rate_limited"
    finally:
        rate_limit.clear()
        get_settings.cache_clear()


def test_per_user_daily_quota_blocks_llm_call():
    from app.core import security
    from app.repositories import user_repository
    user = user_repository.create_user(security.new_user_id(), "quota-user",
                                       security.hash_password("quota-pass-1"), "member", 100)
    uid = user["id"]
    token = request_context.set_user_id(uid)
    try:
        quota.check_llm_quota(uid)
        quota.record(uid, 90, "test-model")
        quota.check_llm_quota(uid)
        quota.record(uid, 20, "test-model")
        with pytest.raises(LLMError) as exc_info:
            quota.check_llm_quota(uid)
        assert exc_info.value.code == "quota_exceeded"
        # 用户覆盖额度为 0 表示不限额
        user_repository.set_daily_token_limit(uid, 0)
        quota.check_llm_quota(uid)
    finally:
        request_context.reset(token)


def test_user_scoped_text_hash_keeps_dedup_within_user():
    from app.core import security
    from app.repositories import user_repository
    a = user_repository.create_user(security.new_user_id(), "hash-a", security.hash_password("hash-pass-1"), "member", None)
    b = user_repository.create_user(security.new_user_id(), "hash-b", security.hash_password("hash-pass-1"), "member", None)
    text = "同一句表达片段，长度足够入库。"
    assert user_corpus_repository.insert_articles([{"title": "a", "segments": [text]}], user_id=a["id"]) == 1
    # 同用户重复上传去重
    assert user_corpus_repository.insert_articles([{"title": "a", "segments": [text]}], user_id=a["id"]) == 0
    # 跨用户同文不互斥
    assert user_corpus_repository.insert_articles([{"title": "b", "segments": [text]}], user_id=b["id"]) == 1
    assert user_corpus_repository.count_segments(a["id"]) == 1
    assert user_corpus_repository.count_segments(b["id"]) == 1
