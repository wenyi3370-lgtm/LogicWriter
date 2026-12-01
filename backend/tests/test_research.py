import base64
import threading

import pytest
from fastapi.testclient import TestClient

from app.core import request_context
from app.repositories import backup_repository, workspace_repository as store
from app.services import auth_service, catalog_seed, genre_catalog, knowledge_base as kb, research, source_validation
from app.services.research_adapters import ADAPTERS, AcquisitionError, Source, public_url


@pytest.fixture
def scope():
    catalog_seed.ensure_official_catalog()
    uid = request_context.require_user_id()
    category = genre_catalog.create_category(uid, "media", "测试类别")
    library = kb.create_library(uid, category["id"], "media", "测试库")
    return uid, category["id"], library["id"]


def source(text="本研究采用访谈法分析2024年公共服务。公共服务与公共服务。", level="full_text"):
    return Source("test", "test-1", "https://example.org/paper", title="真实流程测试材料（测试夹具）",
                  text=text, content_level=level, raw=base64.b64encode(text.encode()).decode())


class FakeAdapter:
    transport = "rest"
    def __init__(self):
        self.calls = []
        self.fail = set()
    def fetch(self, url):
        self.calls.append(url)
        if url in self.fail:
            raise AcquisitionError("network_error", "模拟网络失败")
        return source(url + "。")
    def search(self, query, limit):
        return [source()]


@pytest.fixture
def adapter(monkeypatch):
    fake = FakeAdapter()
    monkeypatch.setitem(ADAPTERS, "crossref", fake)
    monkeypatch.setattr("app.services.research_adapters.public_url", lambda url: url)
    return fake


def test_source_versions_and_private_dedup(scope):
    uid, cat, _ = scope
    a = research.save_source(uid, cat, source())
    assert research.save_source(uid, cat, source())["id"] == a["id"]
    changed = research.save_source(uid, cat, source("更新后的原文。"))
    assert changed["version"] == 2
    assert research.preview(uid, a["id"])["text"] == source().text
    other = auth_service.create_user("research_other", "password123", role="member")["id"]
    with pytest.raises(ValueError):
        research.preview(other, a["id"])
    cat2 = genre_catalog.create_category(other, "media", "测试类别")
    b = research.save_source(other, cat2["id"], source())
    assert b["id"] != a["id"] and b["version"] == 1


def test_category_isolation_and_unconfirmed_exclusion(scope):
    uid, cat, library = scope
    s = research.save_source(uid, cat, source())
    other = genre_catalog.create_category(uid, "media", "其他类别")
    other_lib = kb.create_library(uid, other["id"], "media", "其他库")
    with pytest.raises(ValueError):
        research.extract(uid, s["id"], other_lib["id"])
    research.extract(uid, s["id"], library)
    assert kb.confirmed_context(uid, cat)["templates"] == []
    assert not research.sources(uid, other["id"])


def test_pending_candidates_positions_idempotent_and_backup(scope):
    uid, cat, library = scope
    s = research.save_source(uid, cat, source())
    first = research.extract(uid, s["id"], library)
    assert first["candidate_ids"]
    assert research.extract(uid, s["id"], library) == first
    count = len(kb.list_items(uid, library))
    for item in kb.list_items(uid, library):
        assert item["status"] == "pending"
        content = item["content"]
        if content["type"] in {"template", "word"}:
            pos = content["source_position"]
            assert s["text"][pos["start"]:pos["end"]].strip() == content["source_excerpt"]
            kb.confirm_item(uid, item["id"])
    blob = backup_repository.backup_bytes()
    store.trash("research_sources", s["id"], user_id=uid)
    backup_repository.restore_bytes(blob)
    assert research.preview(uid, s["id"])["raw_hash"] == s["raw_hash"]
    restored = research._get("research_sources", uid, s["id"])
    assert restored["raw"] == s["raw"] and restored["text"] == s["text"]
    assert research.preview(uid, s["id"])["confirmation_status"] == "user_confirmed_selection"
    assert len(kb.list_items(uid, library)) == count
    assert research.extract(uid, s["id"], library) == first


def test_crash_between_candidate_writes_does_not_duplicate(scope, monkeypatch):
    uid, cat, library = scope
    s = research.save_source(uid, cat, source())
    original = kb.add_item
    count = 0
    def crash(*a, **kw):
        nonlocal count
        count += 1
        if count == 2:
            raise RuntimeError("interrupted")
        return original(*a, **kw)
    monkeypatch.setattr(kb, "add_item", crash)
    with pytest.raises(RuntimeError):
        research.extract(uid, s["id"], library)
    monkeypatch.setattr(kb, "add_item", original)
    result = research.extract(uid, s["id"], library)
    assert len(kb.list_items(uid, library)) == 1 + len(result["candidate_ids"])


def test_bibliography_is_not_fulltext(scope):
    uid, cat, library = scope
    s = research.save_source(uid, cat, source("", "bibliography"))
    with pytest.raises(ValueError, match="题录"):
        research.extract(uid, s["id"], library)
    assert s["reading_status"] == "not_read"
    assert s["verification_status"] == "not_verified"


def test_partial_resume_and_no_repeated_success(scope, adapter):
    uid, cat, _ = scope
    urls = ["https://example.org/1", "https://example.org/2"]
    adapter.fail.add(urls[1])
    j = research.create_job(uid, cat, "crossref", "", urls, 2)
    partial = research.run(uid, j["id"])
    assert partial["status"] == "partial" and len(partial["source_ids"]) == 1
    adapter.fail.clear()
    done = research.run(uid, j["id"])
    assert done["status"] == "completed" and len(done["source_ids"]) == 2
    assert adapter.calls.count(urls[0]) == 1
    assert research.run(uid, j["id"]) == done


@pytest.mark.parametrize("code,status", [("waiting_auth", "waiting_auth"), ("network_error", "failed")])
def test_failures_not_success(scope, adapter, monkeypatch, code, status):
    uid, cat, _ = scope
    def fail(*a):
        raise AcquisitionError(code, "失败")
    monkeypatch.setattr(adapter, "search", fail)
    j = research.create_job(uid, cat, "crossref", "检索", [], 1)
    assert research.run(uid, j["id"])["status"] == status


def test_cancel_inflight_and_resume(scope, adapter, monkeypatch):
    uid, cat, _ = scope
    entered, release = threading.Event(), threading.Event()
    def wait(url):
        entered.set()
        assert release.wait(5)
        return source()
    monkeypatch.setattr(adapter, "fetch", wait)
    j = research.create_job(uid, cat, "crossref", "", ["https://example.org/1"], 1)
    t = threading.Thread(target=research.run, args=(uid, j["id"]))
    t.start()
    assert entered.wait(5)
    research.cancel(uid, j["id"])
    release.set()
    t.join(5)
    assert not t.is_alive()
    assert research.job(uid, j["id"])["status"] == "cancelled"
    assert research.sources(uid, cat) == []
    assert research.run(uid, j["id"])["status"] == "cancelled"


@pytest.mark.parametrize("url", ["http://127.0.0.1/a", "http://[::1]/a", "file:///etc/passwd", "https://a:b@example.org", "https://example.org/?api_key=secret"])
def test_no_internal_or_credential_urls(url):
    with pytest.raises(AcquisitionError):
        public_url(url)


def test_validation_binds_current_ast_user_and_current_library(scope):
    uid, cat, library = scope
    for kind, text in [("viral_title", "关于【主题】的报道"), ("body", "本研究采用【方法】。")]:
        i = kb.add_item(uid, library, "template", {"text": text, "kind": kind,
                        "source_title": "测试来源", "source_location": "第1段"})
        kb.confirm_item(uid, i["id"])
    w = kb.add_item(uid, library, "word", {"term": "访谈法", "source_title": "测试来源", "source_location": "第1段"})
    kb.confirm_item(uid, w["id"])
    doc = {"document_type": "media_article", "sections": [
        {"section": sid, "nodes": [{"type": "paragraph", "text": "本研究采用访谈法。"}]}
        for sid in ("lead", "body", "closing")]}
    v = source_validation.validate(uid, doc, "关于访谈法的报道", cat, "访谈法")
    assert v["complete"], v["gaps"]
    assert source_validation.for_export(uid, doc, "关于访谈法的报道", v["validation_id"])["complete"]
    assert not source_validation.for_export("other", doc, "关于访谈法的报道", v["validation_id"])["complete"]
    from app.services import docx_export
    assert docx_export.export_docx(doc, "final", title_text="关于访谈法的报道", validation_id=v["validation_id"])["compliance"]["is_compliant_final"]
    doc["sections"][0]["nodes"][0]["text"] = "编辑后的自由正文。"
    assert not source_validation.for_export(uid, doc, "关于访谈法的报道", v["validation_id"])["complete"]
    doc["sections"][0]["nodes"][0]["text"] = "本研究采用访谈法。"
    kb.update_item(uid, i["id"], {"text": "修改后的模板。"})
    assert not source_validation.for_export(uid, doc, "关于访谈法的报道", v["validation_id"])["complete"]


def test_real_auth_two_users_and_acquisition_api(scope, adapter):
    from app.main import app
    uid, cat, _ = scope
    a = auth_service.create_user("research_api_a", "password123", role="member")
    b = auth_service.create_user("research_api_b", "password123", role="member")
    overrides = dict(app.dependency_overrides)
    app.dependency_overrides.clear()
    try:
        with TestClient(app) as client:
            assert client.get("/api/v1/research/adapters").status_code == 401
            assert client.post("/api/v1/auth/login", json={"username": a["username"], "password": "password123"}).status_code == 200
            category = genre_catalog.create_category(a["id"], "media", "A的类别")
            req = {"category_id": category["id"], "provider": "crossref", "query": "测试", "limit": 1}
            j = client.post("/api/v1/research/jobs", json=req).json()
            assert client.post(f"/api/v1/research/jobs/{j['id']}/run").status_code == 200
            assert client.get(f"/api/v1/research/jobs/{j['id']}").json()["status"] == "completed"
            assert client.post("/api/v1/research/jobs", json={**req, "cookie": "do-not-store"}).status_code == 422
            client.post("/api/v1/auth/logout")
            client.post("/api/v1/auth/login", json={"username": b["username"], "password": "password123"})
            assert client.get(f"/api/v1/research/jobs/{j['id']}").status_code == 400
            assert client.post("/api/v1/research/jobs", json=req).status_code == 400
    finally:
        app.dependency_overrides.update(overrides)


def test_registered_cli_mcp_tools_are_read_only_and_user_scoped(scope, monkeypatch):
    from app.services import research_adapters as adapters
    monkeypatch.setattr(adapters, "_READ_TOOLS", {})
    seen = []
    def search(uid, arguments):
        seen.append((uid, arguments))
        return [source()]
    for transport in ("cli", "mcp"):
        adapters.register_read_tools("test_" + transport, transport, {"search": search})
        assert adapters.resolve("test_" + transport, scope[0]).search("关键词", 2)
    assert all(uid == scope[0] and args == {"query": "关键词", "limit": 2} for uid, args in seen)
    with pytest.raises(ValueError):
        adapters.register_read_tools("unsafe", "mcp", {"publish": search})
    with pytest.raises(AcquisitionError):
        adapters.resolve("test_cli", scope[0]).fetch("https://example.org")


def test_interrupted_job_keeps_checkpoint_and_resumes(scope, adapter):
    uid, cat, _ = scope
    j = research.create_job(uid, cat, "crossref", "关键词", [], 1)
    store.put("research_jobs", j["id"], {**j, "status": "running"}, user_id=uid)
    research.recover_interrupted()
    assert research.job(uid, j["id"])["status"] == "interrupted"
    assert research.run(uid, j["id"])["status"] == "completed"


def test_source_original_upload_is_kept_and_unconfirmed(scope):
    from app.services import document_parser, library
    uid, cat, _ = scope
    raw = "用户有权提供的原始材料2026年。".encode()
    uploaded = library.save_source(document_parser.parse_document("本地材料.txt", raw), raw)
    staged = research.import_upload(uid, cat, uploaded["id"])
    assert base64.b64decode(staged["raw"]) == raw
    assert staged["confirmation_status"] == "pending"


def test_partial_parse_is_not_completed(scope, adapter, monkeypatch):
    uid, cat, _ = scope
    partial = source()
    partial.parse_status = "partial"
    monkeypatch.setattr(adapter, "search", lambda *a: [partial])
    j = research.create_job(uid, cat, "crossref", "关键词", [], 1)
    result = research.run(uid, j["id"])
    assert result["status"] == "partial" and result["failures"][0]["code"] == "parse_partial"


def test_english_candidates_keep_original_words():
    from app.services import kb_extraction
    text = "Government services improved in 2024. Government services remained available in 2025."
    candidates = kb_extraction.extract_candidates(text)
    assert any(i["content"]["term"] == "Government" for i in candidates["words"])
    assert any("Government services" in i["content"]["text"] for i in candidates["templates"])


def test_public_article_parser_selects_content_container(monkeypatch):
    from app.services import research_adapters as adapters
    raw = '<html><title>机构原文</title><nav>导航导航导航</nav><div id="UCAP-CONTENT"><p>这是一份原始公开资料的正文。正文包含发布机构的完整信息以及足够的内容供用户检查和确认。</p></div><footer>页脚</footer></html>'.encode()
    monkeypatch.setattr(adapters, "read_url", lambda url: (raw, "text/html", url))
    result = adapters.PublicWeb().fetch("https://example.org/article")
    assert "导航" not in result.text and "页脚" not in result.text
    assert result.bibliographic_metadata["html_container"] == "UCAP-CONTENT"


def test_paper_metadata_travels_to_selected_fulltext(scope, adapter, monkeypatch):
    uid, cat, _ = scope
    parent = research.save_source(uid, cat, source("摘要", "abstract"))
    full = source("原始全文")
    full.title = "source"
    monkeypatch.setattr(adapter, "fetch", lambda url: full)
    j = research.create_job(uid, cat, "crossref", "", ["https://example.org/full.pdf"], 1, parent["id"])
    finished = research.run(uid, j["id"])
    saved = research.preview(uid, finished["source_ids"][0])
    assert saved["title"] == parent["title"] and saved["version"] == 2
    assert saved["bibliographic_metadata"]["external_id"] == parent["external_id"]


def test_public_reader_retries_transient_errors_only_once(monkeypatch):
    from urllib.error import URLError
    from app.services import research_adapters as adapters
    monkeypatch.setattr(adapters, "public_url", lambda url: url)
    calls = []
    class Broken:
        def open(self, *a, **k):
            calls.append(1)
            raise URLError("simulated transport failure")
    monkeypatch.setattr(adapters, "build_opener", lambda *a: Broken())
    with pytest.raises(AcquisitionError, match="连接失败"):
        adapters.read_url("https://example.org")
    assert len(calls) == 2


def test_selected_fulltext_does_not_inherit_other_versions_license(scope, adapter, monkeypatch):
    uid, cat, _ = scope
    metadata = source("摘要", "abstract")
    metadata.license = "cc-by"
    metadata.attachments = [{"url": "https://example.org/preprint.pdf", "license": "", "version": "submittedVersion"}]
    parent = research.save_source(uid, cat, metadata)
    full = source("实际下载的预印本正文。")
    monkeypatch.setattr(adapter, "fetch", lambda url: full)
    j = research.create_job(uid, cat, "crossref", "", ["https://example.org/preprint.pdf"], 1, parent["id"])
    finished = research.run(uid, j["id"])
    saved = research.preview(uid, finished["source_ids"][0])
    assert saved["license"] == ""
    assert saved["bibliographic_metadata"]["license"] == "cc-by"
    assert saved["bibliographic_metadata"]["selected_attachment"]["version"] == "submittedVersion"
