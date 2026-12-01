"""Durable per-user/category staging, checkpoints and explicit KB confirmation."""
import base64
import hashlib
import json
import re
import threading
import uuid
from contextlib import contextmanager
from dataclasses import asdict

from app.repositories import workspace_repository as store
from app.repositories.db import ACCESS_LOCK, db
from app.services import genre_catalog, kb_extraction, knowledge_base
from app.services.research_adapters import AcquisitionError, Source, resolve

_running: set[tuple[str, str]] = set()
_lock = threading.RLock()
LEVELS = {"bibliography", "abstract", "full_text", "post", "comment", "subtitle", "automatic_transcript"}


def active() -> bool:
    with _lock:
        return bool(_running)


@contextmanager
def maintenance_guard():
    with _lock:
        if _running:
            raise ValueError("请等待或取消资料获取任务后再恢复备份。")
        yield


def recover_interrupted() -> None:
    for record in store.list_records("research_jobs", all_users=True):
        if record["payload"].get("status") == "running":
            store.put("research_jobs", record["id"], {**record["payload"], "status": "interrupted"},
                      user_id=record["user_id"])


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _get(collection: str, user_id: str, record_id: str) -> dict:
    record = store.get(collection, record_id, user_id=user_id)
    if not record:
        raise ValueError("记录不存在或没有权限。")
    return record["payload"]


def save_source(user_id: str, category_id: str, source: Source) -> dict:
    genre_catalog.get_category(user_id, category_id)
    if source.content_level not in LEVELS:
        raise ValueError("未知内容层级。")
    payload = asdict(source)
    if not source.source_metadata:
        # Keep the same identity and content fingerprint for existing adapters.
        payload.pop("source_metadata")
    payload["content_hash"] = _hash(source.text)
    payload["raw_hash"] = hashlib.sha256(base64.b64decode(source.raw)).hexdigest()
    # Immutable revisions. Dedupe includes user/category and does not leak existence.
    identity = source.external_id.lower().removeprefix("https://doi.org/") or source.url
    if source.source_metadata.get("capture_method") == "user_copy":
        identity = f"{source.provider}:{source.content_level}:{source.external_id}"
        if source.content_level in {"subtitle", "automatic_transcript"}:
            identity += ":" + source.language.lower()
    payload["identity"] = identity
    record_id = "rs_" + _hash(json.dumps([user_id, category_id, identity, payload], sort_keys=True))[:40]
    with ACCESS_LOCK:
        previous = store.get("research_sources", record_id, user_id=user_id)
        if previous:
            return {"id": record_id, **previous["payload"], "duplicate": True}
        with db() as conn:
            latest = conn.execute("SELECT COALESCE(MAX(json_extract(payload,'$.version')),0) FROM workspace_records "
                                  "WHERE collection='research_sources' AND user_id=? "
                                  "AND json_extract(payload,'$.identity')=? AND json_extract(payload,'$.category_id')=?",
                                  (user_id, identity, category_id)).fetchone()[0]
        payload.update({"category_id": category_id, "acquired_at": store.now(), "version": latest + 1,
                        "verification_status": "not_verified", "confirmation_status": "pending",
                        "reading_status": "not_read", "imports": {}})
        # Exact positions refer to the immutable parsed text, with raw snapshot retained.
        if not source.positions:
            payload["positions"] = [{"start": m.start(), "end": m.end(), "text": m.group(),
                                     "locator": f"解析文本字符 {m.start()}-{m.end()}"}
                                    for m in re.finditer(r"[^\n]+", source.text)]
        store.put("research_sources", record_id, payload, user_id=user_id)
    return {"id": record_id, **payload, "duplicate": False}


def sources(user_id: str, category_id: str) -> list:
    genre_catalog.get_category(user_id, category_id)
    return [{"id": r["id"], **{k: v for k, v in r["payload"].items()
                              if k not in {"raw", "text", "positions", "imports"}},
             "confirmation_status": _confirmation_status(user_id, r["id"])}
            for r in store.list_records("research_sources", user_id=user_id)
            if r["payload"].get("category_id") == category_id]


def preview(user_id: str, source_id: str) -> dict:
    data = _get("research_sources", user_id, source_id)
    return {"id": source_id, **{k: v for k, v in data.items() if k != "raw"},
            "confirmation_status": _confirmation_status(user_id, source_id)}


def _confirmation_status(user_id: str, source_id: str) -> str:
    # Main KB confirmation and research confirmation share one authoritative state.
    with db() as conn:
        found = conn.execute("SELECT 1 FROM workspace_records WHERE collection='kb_item' AND user_id=? "
                             "AND deleted_at IS NULL AND json_extract(payload,'$.content.source_id')=? "
                             "AND json_extract(payload,'$.status')='confirmed' LIMIT 1", (user_id, source_id)).fetchone()
    return "user_confirmed_selection" if found else "pending"


def create_job(user_id: str, category_id: str, provider: str, query: str, urls: list, limit: int,
               reference_source_id: str = "") -> dict:
    genre_catalog.get_category(user_id, category_id)
    resolve(provider, user_id)
    if not 1 <= limit <= 20:
        raise ValueError("请选择可用只读来源，数量必须为 1 至 20。")
    if len(urls) > limit or (not query.strip() and not urls):
        raise ValueError("请填写检索词或获取链接，链接数不能超过上限。")
    # Reject credential-bearing URLs before they can be persisted or logged.
    from app.services.research_adapters import public_url
    for url in urls:
        public_url(url)
    if reference_source_id:
        parent = _get("research_sources", user_id, reference_source_id)
        if parent["category_id"] != category_id or not urls:
            raise ValueError("题录与获取任务必须属于相同细分类。")
    job_id = "rj_" + uuid.uuid4().hex
    data = {"id": job_id, "category_id": category_id, "provider": provider, "query": query,
            "urls": urls, "limit": limit, "status": "queued", "cursor": 0, "completed": [],
            "failures": [], "source_ids": [], "attempts": 0, "search_done": False}
    data["reference_source_id"] = reference_source_id
    store.put("research_jobs", job_id, data, user_id=user_id)
    return data


def job(user_id: str, job_id: str) -> dict:
    return _get("research_jobs", user_id, job_id)


def jobs(user_id: str, category_id: str) -> list:
    return [r["payload"] for r in store.list_records("research_jobs", user_id=user_id)
            if r["payload"].get("category_id") == category_id]


def cancel(user_id: str, job_id: str) -> dict:
    with ACCESS_LOCK:
        data = job(user_id, job_id)
        if data["status"] != "completed":
            data["status"] = "cancelled"
            store.put("research_jobs", job_id, data, user_id=user_id)
        return data


def _checkpoint(user_id: str, job_id: str, data: dict) -> bool:
    with ACCESS_LOCK:
        if job(user_id, job_id)["status"] == "cancelled":
            return False
        store.put("research_jobs", job_id, data, user_id=user_id)
        return True


def run(user_id: str, job_id: str) -> dict:
    key = (user_id, job_id)
    with _lock:
        if key in _running:
            return job(user_id, job_id)
        _running.add(key)
    try:
        with ACCESS_LOCK:
            data = job(user_id, job_id)
            if data["status"] in {"completed", "cancelled"}:
                return data
            data.update(status="running", attempts=data["attempts"] + 1, failures=[])
            store.put("research_jobs", job_id, data, user_id=user_id)
        adapter = resolve(data["provider"], user_id)
        if data["urls"]:
            work = list(enumerate(data["urls"]))
        elif data["search_done"]:
            work = []
        else:
            work = [(0, None)]
        for index, url in work:
            if index in data["completed"]:
                continue
            if job(user_id, job_id)["status"] == "cancelled":
                break
            try:
                batch = [adapter.fetch(url)] if url else adapter.search(data["query"], data["limit"])
                if data.get("reference_source_id"):
                    parent = _get("research_sources", user_id, data["reference_source_id"])
                    for source in batch:
                        selected = next((a for a in parent.get("attachments", []) if a.get("url") == url), {})
                        source.bibliographic_metadata = {k: parent[k] for k in (
                            "provider", "external_id", "url", "title", "authors", "publisher", "published_at", "language", "license")}
                        source.bibliographic_metadata["selected_attachment"] = selected
                        source.external_id = parent["external_id"]
                        # OA locations can have different licenses and versions. A
                        # publisher's license must not be assigned to an unknown preprint.
                        if not source.license:
                            source.license = selected.get("license") or ""
                        for field in ("title", "authors", "publisher", "published_at", "language"):
                            if not getattr(source, field) or (field == "title" and source.title == "source"):
                                setattr(source, field, parent[field])
                if not batch:
                    raise AcquisitionError("no_results", "来源没有返回资料。")
                for source in batch[:data["limit"]]:
                    with ACCESS_LOCK:
                        if job(user_id, job_id)["status"] == "cancelled":
                            return job(user_id, job_id)
                        saved = save_source(user_id, data["category_id"], source)
                        if saved["id"] not in data["source_ids"]:
                            data["source_ids"].append(saved["id"])
                        _checkpoint(user_id, job_id, data)
                if any(s.parse_status != "parsed" for s in batch):
                    data["failures"].append({"index": index, "code": "parse_partial", "message": "只解析了部分内容，请核对或手动导入。"})
                else:
                    data["completed"].append(index)
                data["cursor"] = index + 1
                if not url and index in data["completed"]:
                    data["search_done"] = True
            except AcquisitionError as exc:
                data["failures"].append({"index": index, "code": exc.code, "message": str(exc)})
            except Exception:
                # Adapter errors must not leave a job apparently complete or leak secrets.
                data["failures"].append({"index": index, "code": "adapter_error", "message": "解析失败，可恢复或手动导入。"})
            if not _checkpoint(user_id, job_id, data):
                return job(user_id, job_id)
        data["status"] = ("partial" if data["source_ids"] else "waiting_auth"
                          if any(e["code"] == "waiting_auth" for e in data["failures"]) else "failed") if data["failures"] else "completed"
        _checkpoint(user_id, job_id, data)
        return job(user_id, job_id)
    finally:
        with _lock:
            _running.discard(key)


def import_upload(user_id: str, category_id: str, upload_id: str, original_url: str = "") -> dict:
    data = _get("sources", user_id, upload_id)
    text = data.get("text", "")
    if not text:
        raise ValueError("上传资料没有解析正文。")
    if original_url:
        from app.services.research_adapters import public_url
        public_url(original_url)
    return save_source(user_id, category_id, Source(
        "manual_upload", upload_id, original_url, title=data.get("title") or data.get("filename", ""),
        text=text, content_level="full_text", raw=data.get("original") or base64.b64encode(text.encode()).decode(),
        mime={"pdf": "application/pdf", "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}.get(data.get("format"), "text/plain"),
        positions=data.get("passages", []), warnings=data.get("warnings", []),
        parse_status="partial" if any("未提取到文字" in w for w in data.get("warnings", [])) else "parsed"))


def timed_locations(source: dict, start: int, end: int) -> list[str]:
    return [position["locator"] for position in source["positions"] if "start_seconds" in position
            and start < position["end"] and end > position["start"]]


def extract(user_id: str, source_id: str, library_id: str) -> dict:
    # A source version can be imported once per target library, even after retries.
    with ACCESS_LOCK:
        source = _get("research_sources", user_id, source_id)
        library = knowledge_base._get_library(user_id, library_id)["payload"]
        if library["category_id"] != source["category_id"]:
            raise ValueError("资料与目标知识库必须属于同一细分类。")
        if library_id in source["imports"]:
            return source["imports"][library_id]
        if source["content_level"] == "bibliography" or not source["text"]:
            raise ValueError("仅取得题录，没有可提取的原文。请获取摘要、全文或手动上传。")
        candidates = kb_extraction.extract_candidates(source["text"])
        # Exact quote positions: mask candidates are matched back against original spans.
        from app.services.kb_expression import match_template
        result = {"material_id": "", "candidate_ids": [], "source_id": source_id}
        material = knowledge_base.add_item(user_id, library_id, "material", {
            "title": source["title"], "text": source["text"], "source_note": source["url"],
            "source_snapshot": source, "source_id": source_id, "created_via": "research"},
            item_id="kbi_" + _hash(source_id + library_id + "material")[:40])
        result["material_id"] = material["id"]
        sentences = list(kb_extraction.source_sentences(source["text"]))
        for candidate in candidates["templates"] + candidates["words"]:
            content = candidate["content"]
            if candidate["type"] == "template":
                found = next(((s, e, t) for s, e, t in sentences if match_template(t, content["text"]) is not None), None)
            else:
                start = source["text"].find(content["term"])
                found = (start, start + len(content["term"]), content["term"]) if start >= 0 else None
            if not found:
                continue
            start, end, excerpt = found
            locations = timed_locations(source, start, end)
            source_location = f"{source['url']}#字符{start}-{end}"
            if locations:
                source_location = "；".join([source["url"], *locations])
            item = knowledge_base.add_item(user_id, library_id, candidate["type"], {
                **content, "source_title": source["title"], "source_id": source_id, "source_hash": source["content_hash"],
                "source_version": source["version"], "source_url": source["url"], "source_excerpt": excerpt,
                "source_position": {"start": start, "end": end},
                "source_snapshot": {k: source[k] for k in ("text", "title", "url", "content_hash", "version")},
                "source_location": source_location, "created_via": "research"},
                item_id="kbi_" + _hash(source_id + library_id + json.dumps(candidate, sort_keys=True))[:40])
            result["candidate_ids"].append(item["id"])
        source["imports"][library_id] = result
        store.put("research_sources", source_id, source, user_id=user_id)
        return result
