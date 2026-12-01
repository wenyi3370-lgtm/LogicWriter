"""独立知识库：细分类下的资料、原句式模板、词语、规则与学习记录（第一部分改造）。

存储复用 workspace_records（自带用户归属、软删除回收站与乐观锁），三个集合：
- kb_library   知识库（私有；官方预设库未来由管理员写入同一集合、owner 为管理员）
- kb_item      库内条目：material / template / word / rule / learning
- kb_snapshot  用户主动提交的共享快照（整库冻结副本）

长期保存要求（执行提示词第二节）逐条对应：
1. 无自动过期：没有任何按时间清理的逻辑；关闭窗口/退出/切换文体/更新不触碰数据。
2. 删除先进回收站（workspace 的 deleted_at），可恢复；永久删除需要再次明确确认
   （purge 要求库名或条目摘要把手确认）。
3. 发布快照是复制冻结，原私有库与其后续编辑不受影响。
4. 从快照复制得到的是自己名下的新库，条目保留 cloned_from 来源记录；上游库
   下架、删除或更新不会连带删除或覆盖用户副本。
5. 备份恢复走整库 SQLite backup，天然覆盖本集合全部内容与归属。
"""

import uuid
from typing import Any, Dict, List, Optional

from app.repositories import workspace_repository as store

_LIBRARY = "kb_library"
_ITEM = "kb_item"
_SNAPSHOT = "kb_snapshot"

ITEM_TYPES = ("material", "template", "word", "rule", "learning")
# 原句式模板的用途：正文 / 标题 / 摘要 / 过渡段 / 图表题
TEMPLATE_KINDS = ("body", "title", "abstract", "transition", "table_caption", "figure_caption",
                  "viral_title", "institution_title")
WORD_KINDS = ("content", "function", "connective")


class KBError(ValueError):
    pass


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:20]}"


# ---------- 库 ----------

def create_library(user_id: str, category_id: str, genre_id: str, name: str,
                   description: str = "") -> Dict[str, Any]:
    if not name.strip():
        raise KBError("知识库名称不能为空。")
    library_id = _new_id("kbl")
    record = store.put(
        _LIBRARY,
        library_id,
        {
            "name": name.strip(),
            "description": description.strip(),
            "category_id": category_id,
            "genre_id": genre_id,
            "version": 1,
            "owner": user_id,
        },
        user_id=user_id,
    )
    return library_view(record)


def library_view(record: Dict[str, Any]) -> Dict[str, Any]:
    payload = record["payload"]
    return {
        "id": record["id"],
        "name": payload.get("name", ""),
        "description": payload.get("description", ""),
        "category_id": payload.get("category_id", ""),
        "genre_id": payload.get("genre_id", ""),
        "version": payload.get("version", 1),
        "owner": record.get("user_id", ""),
        "deleted": bool(record.get("deleted_at")),
        "updated_at": record.get("updated_at", ""),
    }


def list_libraries(user_id: str, category_id: str = "", include_deleted: bool = False) -> List[Dict[str, Any]]:
    rows = store.list_records(_LIBRARY, deleted=include_deleted, user_id=user_id)
    views = [library_view(r) for r in rows]
    if category_id:
        views = [v for v in views if v["category_id"] == category_id]
    return views


def _get_library(user_id: str, library_id: str, include_deleted: bool = False) -> Dict[str, Any]:
    record = store.get(_LIBRARY, library_id, include_deleted=include_deleted, user_id=user_id)
    if not record:
        raise KBError("知识库不存在或没有权限访问。")
    return record


def update_library(user_id: str, library_id: str, name: str = "", description: str = "") -> Dict[str, Any]:
    record = _get_library(user_id, library_id)
    payload = record["payload"]
    if name.strip():
        payload["name"] = name.strip()
    if description.strip():
        payload["description"] = description.strip()
    store.put(_LIBRARY, library_id, payload, user_id=user_id)
    return library_view(_get_library(user_id, library_id))


def delete_library(user_id: str, library_id: str) -> None:
    """整库删除：先进回收站，可恢复（长期保存要求 2）。"""
    _get_library(user_id, library_id)
    store.trash(_LIBRARY, library_id, user_id=user_id)


def restore_library(user_id: str, library_id: str) -> None:
    store.trash(_LIBRARY, library_id, restore=True, user_id=user_id)


def purge_library(user_id: str, library_id: str, confirm_name: str) -> None:
    """永久删除：回收站中的库再次确认（须提供与库一致的名称）后才物理删除。"""
    record = _get_library(user_id, library_id, include_deleted=True)
    if not record.get("deleted_at"):
        raise KBError("请先把知识库移入回收站，再执行永久删除。")
    if (confirm_name or "").strip() != record["payload"].get("name", ""):
        raise KBError("永久删除需要再次输入知识库名称确认。")
    for item in store.list_records(_ITEM, user_id=user_id):
        if item["payload"].get("library_id") == library_id:
            store.trash(_ITEM, item["id"], user_id=user_id)
    # 二次确认后才物理清除：库与库内条目一起删除
    _hard_delete(_LIBRARY, library_id)
    for item in store.list_records(_ITEM, deleted=True, user_id=user_id):
        if item["payload"].get("library_id") == library_id:
            _hard_delete(_ITEM, item["id"])


def _hard_delete(collection: str, record_id: str) -> None:
    from app.repositories.db import db

    with db() as conn:
        conn.execute(
            "DELETE FROM workspace_records WHERE collection=? AND id=?", (collection, record_id)
        )


# ---------- 条目 ----------

def _validate_item_payload(item_type: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    data: Dict[str, Any] = {"type": item_type}
    if item_type == "template":
        text = (payload.get("text") or "").strip()
        if not text:
            raise KBError("原句式模板不能为空。")
        kind = payload.get("kind") or "body"
        if kind not in TEMPLATE_KINDS:
            raise KBError(f"未知的模板用途：{kind}")
        slots = payload.get("slots") or []
        for slot in text.replace("{{", "【").replace("}}", "】").split("【")[1:]:
            name = slot.split("】")[0].strip()
            if name and name not in {s.get("name") for s in slots}:
                slots.append({"name": name, "description": ""})
        data.update(
            {
                "text": text,
                "kind": kind,
                "slots": slots,
                "source_title": (payload.get("source_title") or "").strip(),
                "source_location": (payload.get("source_location") or "").strip(),
                "source_excerpt": (payload.get("source_excerpt") or "").strip(),
            }
        )
    elif item_type == "word":
        term = (payload.get("term") or "").strip()
        if not term:
            raise KBError("词条不能为空。")
        kind = payload.get("kind") or "content"
        if kind not in WORD_KINDS:
            raise KBError(f"未知的词条类型：{kind}")
        data.update(
            {
                "term": term,
                "kind": kind,
                "gloss": (payload.get("gloss") or "").strip(),
                "source_title": (payload.get("source_title") or "").strip(),
                "source_location": (payload.get("source_location") or "").strip(),
            }
        )
    elif item_type == "material":
        text = (payload.get("text") or "").strip()
        if not text:
            raise KBError("资料内容不能为空。")
        data.update(
            {
                "title": (payload.get("title") or "").strip(),
                "text": text,
                "source_note": (payload.get("source_note") or "").strip(),
            }
        )
    elif item_type == "rule":
        text = (payload.get("text") or "").strip()
        if not text:
            raise KBError("规则内容不能为空。")
        data.update({"text": text, "source_note": (payload.get("source_note") or "").strip()})
    elif item_type == "learning":
        data.update(
            {
                "note": (payload.get("note") or "").strip(),
                "source_note": (payload.get("source_note") or "").strip(),
            }
        )
    else:
        raise KBError(f"未知的条目类型：{item_type}")
    # Source snapshots and exact offsets travel with private copies and backups.
    for field in ("source_id", "source_hash", "source_url", "source_version", "source_position",
                  "source_snapshot", "source_excerpt", "abstract_role"):
        if field in payload:
            data[field] = payload[field]
    return data


def add_item(user_id: str, library_id: str, item_type: str, payload: Dict[str, Any],
             status: str = "pending", *, item_id: str = "") -> Dict[str, Any]:
    """新增条目。自动提取与手工新增一律先 pending——确认入库前不能用于写作
    （执行提示词第四节）。显式 status='confirmed' 仅保留给管理任务，常规
    入口一律待确认。"""
    if status != "pending":
        raise KBError("新条目必须以待确认状态入库，确认使用条目确认接口。")
    _get_library(user_id, library_id)
    data = _validate_item_payload(item_type, payload)
    item_id = item_id or _new_id("kbi")
    existing = store.get(_ITEM, item_id, user_id=user_id)
    if existing:
        return item_view(existing)
    record = store.put(
        _ITEM,
        item_id,
        {
            "library_id": library_id,
            "status": "pending",
            "content": data,
            "created_via": payload.get("created_via", "manual"),
        },
        user_id=user_id,
    )
    return item_view(record)


def item_view(record: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": record["id"],
        "library_id": record["payload"].get("library_id", ""),
        "status": record["payload"].get("status", "pending"),
        "created_via": record["payload"].get("created_via", "manual"),
        "content": record["payload"].get("content", {}),
        "deleted": bool(record.get("deleted_at")),
        "updated_at": record.get("updated_at", ""),
    }


def _get_item(user_id: str, item_id: str, include_deleted: bool = False) -> Dict[str, Any]:
    record = store.get(_ITEM, item_id, include_deleted=include_deleted, user_id=user_id)
    if not record:
        raise KBError("条目不存在或没有权限访问。")
    return record


def _bump_library_version(user_id: str, library_id: str) -> None:
    """确认入库等影响写作口径的变更递增库版本，任务来源映射记录该版本。"""
    record = store.get(_LIBRARY, library_id, user_id=user_id)
    if not record:
        return
    payload = record["payload"]
    payload["version"] = int(payload.get("version", 1)) + 1
    store.put(_LIBRARY, library_id, payload, user_id=user_id)


def list_items(user_id: str, library_id: str, item_type: str = "",
               status: str = "", include_deleted: bool = False) -> List[Dict[str, Any]]:
    _get_library(user_id, library_id, include_deleted=include_deleted)
    rows = store.list_records(_ITEM, deleted=include_deleted, user_id=user_id)
    views = [item_view(r) for r in rows if r["payload"].get("library_id") == library_id]
    if item_type:
        views = [v for v in views if v["content"].get("type") == item_type]
    if status:
        views = [v for v in views if v["status"] == status]
    return views


def confirm_item(user_id: str, item_id: str) -> Dict[str, Any]:
    """确认入库：pending → confirmed，库版本递增。确认后才能参与写作。"""
    record = _get_item(user_id, item_id)
    payload = record["payload"]
    content = payload.get("content", {})
    if content.get("source_snapshot") and content.get("type") in {"template", "word"}:
        from app.services.kb_expression import match_template
        snapshot = content["source_snapshot"]
        pos = content.get("source_position", {})
        excerpt = snapshot["text"][pos.get("start", 0):pos.get("end", 0)].strip()
        if ((content["type"] == "template" and match_template(excerpt, content["text"]) is None)
                or (content["type"] == "word" and content["term"] not in excerpt)):
            raise KBError("候选内容已偏离保存的原文位置，请重新提取或核对。")
    if payload.get("status") == "confirmed":
        return item_view(record)
    payload["status"] = "confirmed"
    store.put(_ITEM, item_id, payload, user_id=user_id)
    _bump_library_version(user_id, payload["library_id"])
    return item_view(_get_item(user_id, item_id))


def reject_item(user_id: str, item_id: str) -> Dict[str, Any]:
    record = _get_item(user_id, item_id)
    payload = record["payload"]
    payload["status"] = "rejected"
    store.put(_ITEM, item_id, payload, user_id=user_id)
    return item_view(_get_item(user_id, item_id))


def update_item(user_id: str, item_id: str, content: Dict[str, Any]) -> Dict[str, Any]:
    """修改待确认条目的内容；已确认条目修改后回到待确认（内容变了必须重新确认）。"""
    record = _get_item(user_id, item_id)
    payload = record["payload"]
    previous = payload.get("content", {})
    merged = {**previous, **content}
    data = _validate_item_payload(previous.get("type", ""), merged)
    payload["content"] = data
    payload["status"] = "pending"
    store.put(_ITEM, item_id, payload, user_id=user_id)
    return item_view(_get_item(user_id, item_id))


def delete_item(user_id: str, item_id: str) -> None:
    _get_item(user_id, item_id)
    store.trash(_ITEM, item_id, user_id=user_id)


def restore_item(user_id: str, item_id: str) -> None:
    store.trash(_ITEM, item_id, restore=True, user_id=user_id)


def purge_item(user_id: str, item_id: str, confirm_excerpt: str) -> None:
    record = _get_item(user_id, item_id, include_deleted=True)
    if not record.get("deleted_at"):
        raise KBError("请先把条目移入回收站，再执行永久删除。")
    content = record["payload"].get("content", {})
    handle = content.get("text") or content.get("term") or content.get("title") or content.get("note") or ""
    if (confirm_excerpt or "").strip() != handle.strip():
        raise KBError("永久删除需要再次输入条目内容确认。")
    _hard_delete(_ITEM, item_id)


def list_trash(user_id: str) -> Dict[str, Any]:
    libraries = [library_view(r) for r in store.list_records(_LIBRARY, deleted=True, user_id=user_id)]
    items = [item_view(r) for r in store.list_records(_ITEM, deleted=True, user_id=user_id)]
    return {"libraries": libraries, "items": items}


# ---------- 共享快照 ----------

def publish_snapshot(user_id: str, library_id: str, note: str = "") -> Dict[str, Any]:
    """用户主动提交并确认一个版本的快照：整库冻结复制。原私有库不受影响
    （长期保存要求 3）。快照默认仅保存，供站内复制；不自动公开给其他用户。"""
    record = _get_library(user_id, library_id)
    library_payload = record["payload"]
    items = [
        item["payload"]
        for item in store.list_records(_ITEM, user_id=user_id)
        if item["payload"].get("library_id") == library_id
    ]
    snapshot_id = _new_id("kbs")
    store.put(
        _SNAPSHOT,
        snapshot_id,
        {
            "source_library_id": library_id,
            "source_library_name": library_payload.get("name", ""),
            "category_id": library_payload.get("category_id", ""),
            "genre_id": library_payload.get("genre_id", ""),
            "source_library_version": library_payload.get("version", 1),
            "note": note.strip(),
            "publisher": user_id,
            "items": items,
        },
        user_id=user_id,
    )
    return {"snapshot_id": snapshot_id, "source_library_version": library_payload.get("version", 1),
            "item_count": len(items)}


def list_snapshots(user_id: str) -> List[Dict[str, Any]]:
    rows = store.list_records(_SNAPSHOT, user_id=user_id)
    return [
        {
            "id": r["id"],
            "source_library_id": r["payload"].get("source_library_id", ""),
            "source_library_name": r["payload"].get("source_library_name", ""),
            "category_id": r["payload"].get("category_id", ""),
            "source_library_version": r["payload"].get("source_library_version", 1),
            "note": r["payload"].get("note", ""),
            "item_count": len(r["payload"].get("items", [])),
            "updated_at": r.get("updated_at", ""),
        }
        for r in rows
    ]


def copy_snapshot(user_id: str, snapshot_id: str, name: str = "") -> Dict[str, Any]:
    """把快照复制为自己的私有库：新库新条目，保留 cloned_from 来源。
    上游库/快照后续删除或更新不影响这份副本（长期保存要求 4）。"""
    record = store.get(_SNAPSHOT, snapshot_id, user_id=user_id)
    if not record:
        raise KBError("共享快照不存在或没有权限访问。")
    payload = record["payload"]
    library = create_library(
        user_id,
        payload.get("category_id", ""),
        payload.get("genre_id", ""),
        name.strip() or f"{payload.get('source_library_name', '知识库')}（副本）",
        f"复制自快照 {snapshot_id}，来源库版本 v{payload.get('source_library_version', 1)}",
    )
    for item in payload.get("items", []):
        item_id = _new_id("kbi")
        store.put(
            _ITEM,
            item_id,
            {
                "library_id": library["id"],
                "status": item.get("status", "pending"),
                "content": item.get("content", {}),
                "created_via": "snapshot_copy",
                "cloned_from": {"snapshot_id": snapshot_id, "origin_library_id": payload.get("source_library_id", "")},
            },
            user_id=user_id,
        )
    return library


# ---------- 写作取用 ----------

def confirmed_context(user_id: str, category_id: str,
                      extra_library_ids: Optional[List[str]] = None) -> Dict[str, Any]:
    """当前任务可用的已确认表达：当前细分类的私有库 + 用户显式选定的
    文体表达库（extra_library_ids，必须属于同一用户）。其他细分类、其他
    用户、待确认条目一律不参与（执行提示词第二、四节）。"""
    library_ids: List[str] = []
    libraries: List[Dict[str, Any]] = []
    for view in list_libraries(user_id):
        if view["category_id"] == category_id:
            library_ids.append(view["id"])
            libraries.append(view)
    for library_id in extra_library_ids or []:
        record = store.get(_LIBRARY, library_id, user_id=user_id)
        if not record:
            raise KBError("所选的文体表达库不存在或没有权限使用。")
        view = library_view(record)
        if view["id"] not in library_ids:
            library_ids.append(view["id"])
            libraries.append(view)

    templates: List[Dict[str, Any]] = []
    words: List[Dict[str, Any]] = []
    materials: List[Dict[str, Any]] = []
    for item in store.list_records(_ITEM, user_id=user_id):
        payload = item["payload"]
        if payload.get("library_id") not in library_ids or payload.get("status") != "confirmed":
            continue
        content = payload.get("content", {})
        entry = {
            "item_id": item["id"],
            "library_id": payload["library_id"],
            **content,
        }
        if content.get("type") == "template":
            templates.append(entry)
        elif content.get("type") == "word":
            words.append(entry)
        elif content.get("type") == "material":
            materials.append(entry)
    return {
        "category_id": category_id,
        "libraries": [
            {"id": v["id"], "name": v["name"], "version": v["version"]} for v in libraries
        ],
        "templates": templates,
        "words": words,
        "materials": materials,
    }
