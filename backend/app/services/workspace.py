"""Manuscript operations and canonical edited AST composition."""

import copy
import uuid

from app.repositories import workspace_repository as store
from app.services import document_ast


def manuscript_view(record: dict) -> dict:
    return {**record["payload"], "id": record["id"], "revision": record["revision"],
            "updatedAt": record["updated_at"], "deleted_at": record["deleted_at"]}


def list_manuscripts(deleted: bool = False) -> list[dict]:
    return [manuscript_view(record) for record in store.list_records("manuscripts", deleted, 10000)]


def save_manuscript(record_id: str, payload: dict, expected: int | None = None, reason: str = "自动保存") -> dict:
    if not record_id or len(record_id) > 80:
        raise ValueError("文稿编号不合法。")
    payload = copy.deepcopy(payload)
    for key in ("id", "revision", "updatedAt", "deleted_at", "_revision"):
        payload.pop(key, None)
    if payload.get("kind") not in {"single", "multi"}:
        raise ValueError("文稿模式不合法。")
    payload["title"] = str(payload.get("title") or "未命名文稿")[:200]
    return manuscript_view(store.put("manuscripts", record_id, payload, expected, reason))


def compose(document_type: str, sections: list[dict], previous_ast: dict | None = None) -> dict:
    if not sections or len(sections) > 12:
        raise ValueError("文稿需要 1 至 12 个章节。")
    names = [section["id"] for section in sections]
    if len(set(names)) != len(names):
        raise ValueError("章节编号不可重复。")
    if any(len(section["text"]) > 50000 for section in sections):
        raise ValueError("单章正文不得超过 50000 字。")
    previous_ast = previous_ast or {}
    artifacts = []
    for section in previous_ast.get("sections", []):
        for node in section.get("nodes", []):
            if node.get("type") in {"table", "figure", "formula"}:
                artifacts.append({"kind": node["type"], "label": node["label"], "section": section["section"],
                                  "after_paragraph": -1, "artifact": node["artifact"]})
    ast, problems = document_ast.build_ast(document_type, {s["id"]: s["text"] for s in sections},
                                           previous_ast.get("citations", []), artifacts)
    ast["sections"].sort(key=lambda section: names.index(section["section"]))
    previous_sections = {s["section"]: s for s in previous_ast.get("sections", [])}
    for section in ast["sections"]:
        supplied = next(s for s in sections if s["id"] == section["section"])
        previous = previous_sections.get(section["section"], {})
        title = supplied.get("title")
        if title is None:
            title = previous.get("title", "")
        section["title"] = title
        # Preserve annotations only on unchanged paragraphs. Changed text must
        # receive fresh evidence, never inherit a previous claim's pass.
        for node in section["nodes"]:
            if node.get("type") != "paragraph":
                continue
            unchanged = next((n for n in previous.get("nodes", []) if n.get("type") == "paragraph" and
                              n.get("text") == node["text"]), {})
            for key in ("citation_evidence", "formula_definitions"):
                if key in unchanged:
                    node[key] = copy.deepcopy(unchanged[key])
    for key in ('writing_skill', 'title'):
        if key in previous_ast:
            ast[key] = previous_ast[key]
    return {"ast": ast, "problems": problems}


def new_id() -> str:
    return str(uuid.uuid4())


def get_record(collection: str, record_id: str, include_deleted: bool = False) -> dict:
    record = store.get(collection, record_id, include_deleted)
    if not record:
        raise KeyError(record_id)
    return record


def save_record(collection: str, record_id: str, payload: dict) -> dict:
    return store.put(collection, record_id, payload)


def delete_record(collection: str, record_id: str, restore: bool = False) -> dict:
    return store.trash(collection, record_id, restore)


def history(record_id: str) -> list[dict]:
    get_record("manuscripts", record_id, True)
    return store.versions(record_id)


def restore(record_id: str, revision: int, expected: int) -> dict:
    return manuscript_view(store.restore_version(record_id, revision, expected))


def version(record_id: str, revision: int) -> dict:
    return store.version(record_id, revision)


def usage_summary() -> list[dict]:
    return store.usage_summary()
