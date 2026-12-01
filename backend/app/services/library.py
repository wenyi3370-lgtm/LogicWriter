"""Document library and exact, inspectable evidence links.

多用户：资料按上传者归属。记录 id 由 (user_id, 文件名, 正文) 指纹派生，
同一用户重复上传仍去重，不同用户互不可见。
"""

import base64
import hashlib
import re

from app.core import request_context
from app.repositories import workspace_repository as store
from app.services import workspace


def _user_record_id(user_id: str, digest: str) -> str:
    return hashlib.sha256(f"{user_id}\n{digest}".encode()).hexdigest()[:32]


def save_source(parsed: dict, original: bytes | None = None) -> dict:
    user_id = request_context.require_user_id()
    digest = hashlib.sha256((parsed["filename"] + "\n" + parsed["text"]).encode()).hexdigest()
    record_id = _user_record_id(user_id, digest)
    existing = store.get("sources", record_id, True)
    if existing:
        if existing['deleted_at']:
            existing = store.trash("sources", record_id, True)
        if original is not None and not existing['payload'].get('original'):
            existing = store.put("sources", record_id, {**existing['payload'], 'original': base64.b64encode(original).decode('ascii')}, existing['revision'])
        return source_view(existing)
    payload = dict(parsed)
    payload["sha256"] = digest
    if original is not None:
        payload["original"] = base64.b64encode(original).decode("ascii")
    return source_view(store.put("sources", record_id, payload))


def source_view(record: dict, full: bool = True) -> dict:
    payload = {key: value for key, value in record["payload"].items() if key != "original"}
    if not full:
        payload.pop("text", None)
        payload.pop("sections", None)
        payload.pop("passages", None)
    return {**payload, "id": record["id"], "has_original": bool(record["payload"].get("original")),
            "created_at": record["created_at"], "revision": record["revision"]}


def list_sources(query: str = "") -> list[dict]:
    return [source_view(record, False) for record in store.list_records("sources")
            if query.lower() in (record["payload"]["title"] + record["payload"]["text"]).lower()]


def reparse_source(record_id: str) -> dict:
    from app.services.document_parser import parse_document

    record = store.get("sources", record_id)
    if not record:
        raise KeyError(record_id)
    original = record["payload"].get("original")
    if not original:
        raise ValueError("这份文档未保留原文件，请重新上传后解析。")
    parsed = parse_document(record["payload"]["filename"], base64.b64decode(original))
    parsed["original"] = original
    parsed["sha256"] = record["payload"]["sha256"]
    return source_view(store.put("sources", record_id, parsed, record["revision"]))


def evidence(text: str, source_ids: list[str]) -> dict:
    results = []
    missing = []
    for source_id in source_ids[:50]:
        record = store.get("sources", source_id)
        if not record:
            missing.append(source_id)
            continue
        source = record["payload"]
        passages = source.get("passages") or [
            {"paragraph": i, "page": None, "text": paragraph}
            for i, paragraph in enumerate(re.split(r"\n\s*\n", source["text"]), 1) if paragraph.strip()
        ]
        for passage in passages:
            # These links prove exact text reuse, never semantic entailment.
            for sentence in re.split(r"[。！？\n]", passage["text"]):
                sentence = sentence.strip()
                if len(sentence) >= 8 and sentence in text:
                    results.append({"id": workspace.new_id(), "source_id": source_id, "filename": source["filename"],
                                    "page": passage.get("page"), "paragraph": passage["paragraph"], "excerpt": sentence,
                                    "start": text.index(sentence), "end": text.index(sentence) + len(sentence),
                                    "kind": "exact_quote"})
    return {"items": results[:100], "missing_sources": missing,
            "notice": "仅标注逐字匹配的来源。未匹配或改写的句子仍需人工核对，匹配不代表论证已获验证。"}
