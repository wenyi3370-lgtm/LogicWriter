"""文体与细分类目录：官方三文体九细分类 + 用户自建类别（第一部分改造）。

官方目录（三文体、九细分类）来自 official_catalog（catalog_seed 落库），
对全体用户只读；用户自建类别存 workspace_records（collection=genre_category），
带归属、软删除（回收站）与修改记录，默认私有。

兼容边界：旧任务使用的 document_type（academic_paper / policy_report）与
genre_pack 体系原样保留、可读取，不无依据改名或转类；旧个人语料的 domain
若不能可靠对应到新细分类，列表里以 pending_assignment 标注待分配，不悄悄
归入其他类别。
"""

import uuid
from typing import Any, Dict, List

from app.repositories import workspace_repository as store
from app.services import catalog_seed

_COLLECTION = "genre_category"
# 旧个人语料 domain 的可靠映射：其余 domain 值一律视为待分配
_KNOWN_LEGACY_DOMAINS = {"public_management": "public_management", "general_academic": ""}


class CatalogError(ValueError):
    pass


def official_genres() -> List[Dict[str, Any]]:
    """三份官方文体（学术论文 / 媒体文章 / 机构宣传稿）。"""
    genres = []
    for row in catalog_seed.list_official("genre"):
        payload = row["payload"]
        genres.append(
            {
                "id": row["id"],
                "name": payload.get("name", row["id"]),
                "version": row["version"],
                "prompt_id": f"prompt:genre:{row['id']}:{row['version']}",
                "user_editable": payload.get("user_editable", True),
                "confirmed": payload.get("confirmed", False),
            }
        )
    return genres


def official_categories() -> List[Dict[str, Any]]:
    """九份官方细分类（挂在所属文体下）。"""
    categories = []
    for row in catalog_seed.list_official("category"):
        payload = row["payload"]
        categories.append(
            {
                "id": row["id"],
                "genre_id": payload.get("genre_id", ""),
                "name": payload.get("name", row["id"]),
                "version": row["version"],
                "prompt_id": f"prompt:category:{row['id']}:{row['version']}",
                "user_editable": payload.get("user_editable", True),
                "confirmed": payload.get("confirmed", False),
                "official": True,
            }
        )
    return categories


def _user_categories(user_id: str, include_deleted: bool = False) -> List[Dict[str, Any]]:
    rows = store.list_records(_COLLECTION, deleted=include_deleted, user_id=user_id)
    result = []
    for row in rows:
        payload = row["payload"]
        result.append(
            {
                "id": row["id"],
                "genre_id": payload.get("genre_id", ""),
                "name": payload.get("name", ""),
                "description": payload.get("description", ""),
                "version": payload.get("version", 1),
                "official": False,
                "deleted": bool(row.get("deleted_at")),
                "updated_at": row.get("updated_at", ""),
            }
        )
    return result


def list_categories(user_id: str, include_deleted: bool = False) -> Dict[str, Any]:
    """按文体分组的目录：官方类别在前，用户自建类别随后。"""
    genres = official_genres()
    official = official_categories()
    custom = _user_categories(user_id, include_deleted=include_deleted)
    grouped = []
    for genre in genres:
        cats = [c for c in official if c["genre_id"] == genre["id"]]
        cats += [c for c in custom if c["genre_id"] == genre["id"] and not c["deleted"]]
        grouped.append({**genre, "categories": cats})
    return {
        "genres": grouped,
        "custom_deleted": [c for c in custom if c["deleted"]],
        "legacy_document_types": [
            {"id": "academic_paper", "name": "学术论文（旧标识，历史任务兼容）"},
            {"id": "policy_report", "name": "政策报告（旧文体，历史任务保留）"},
        ],
    }


def get_category(user_id: str, category_id: str) -> Dict[str, Any]:
    """按 id 取类别；官方类别全体可见，自建类别只对属主可见（跨用户视为不存在）。"""
    for row in catalog_seed.list_official("category"):
        if row["id"] == category_id:
            payload = row["payload"]
            return {
                "id": row["id"],
                "genre_id": payload.get("genre_id", ""),
                "name": payload.get("name", ""),
                "version": row["version"],
                "official": True,
            }
    record = store.get(_COLLECTION, category_id, user_id=user_id)
    if not record:
        raise CatalogError("类别不存在或没有权限访问。")
    payload = record["payload"]
    return {
        "id": record["id"],
        "genre_id": payload.get("genre_id", ""),
        "name": payload.get("name", ""),
        "description": payload.get("description", ""),
        "version": payload.get("version", 1),
        "official": False,
    }


def create_category(user_id: str, genre_id: str, name: str, description: str = "") -> Dict[str, Any]:
    """在所属文体下新建自建类别（默认私有，可改可删）。"""
    if not name.strip():
        raise CatalogError("类别名称不能为空。")
    genre_ids = {g["id"] for g in official_genres()}
    if genre_id not in genre_ids:
        raise CatalogError("所属文体不存在，只能在三个官方文体下新建类别。")
    custom = _user_categories(user_id)
    if any(c["genre_id"] == genre_id and c["name"] == name.strip() for c in custom):
        raise CatalogError("同一文体下已有同名自建类别。")
    category_id = f"cat_{uuid.uuid4().hex[:20]}"
    store.put(
        _COLLECTION,
        category_id,
        {"genre_id": genre_id, "name": name.strip(), "description": description.strip(), "version": 1},
        user_id=user_id,
    )
    return get_category(user_id, category_id)


def update_category(user_id: str, category_id: str, name: str, description: str = "") -> Dict[str, Any]:
    """修改自建类别的名称与说明（官方类别不可改）。"""
    record = store.get(_COLLECTION, category_id, user_id=user_id)
    if not record:
        raise CatalogError("自建类别不存在，官方类别名称不可修改。")
    payload = record["payload"]
    if not name.strip():
        raise CatalogError("类别名称不能为空。")
    payload["name"] = name.strip()
    payload["description"] = description.strip()
    payload["version"] = int(payload.get("version", 1)) + 1
    store.put(_COLLECTION, category_id, payload, user_id=user_id)
    return get_category(user_id, category_id)


def delete_category(user_id: str, category_id: str) -> None:
    """自建类别删除进回收站（可恢复）；官方类别不可删。"""
    record = store.get(_COLLECTION, category_id, user_id=user_id)
    if not record:
        raise CatalogError("自建类别不存在或没有权限删除。")
    store.trash(_COLLECTION, category_id, user_id=user_id)


def restore_category(user_id: str, category_id: str) -> None:
    store.trash(_COLLECTION, category_id, restore=True, user_id=user_id)


def assign_category_for_domain(domain: str) -> Dict[str, Any]:
    """旧个人语料 domain → 新细分类归属判断。能可靠映射的给出类别 id，
    其余一律 pending_assignment=True（保留原数据，等待用户自行分配）。"""
    category_id = _KNOWN_LEGACY_DOMAINS.get(domain)
    return {"domain": domain, "category_id": category_id, "pending_assignment": category_id is None}
