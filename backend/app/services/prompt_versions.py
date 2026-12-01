"""提示词版本与默认绑定：文体基础 / 细分类 / 通用表达（第一部分改造）。

模型（执行提示词第三节 + v0.4「版本、编辑、恢复与备份」）：
- 官方版本存 official_catalog（kind='prompt_version'，id 如
  prompt:genre:academic:0.4.0-draft）；首次由 catalog_seed 从 v0.4 写入。
- 用户可编辑自己的副本：每次保存都新增一行 prompt_version（collection），
  历史保留；绑定记录 prompt_binding 指向当前生效的用户版本。
- 恢复默认 = 清除个人覆盖，回到当前绑定的官方版本（个人历史保留）；
  采用官方新版 = 换绑官方版本，是独立操作，旧内容与历史保留。
- 系统事实策略（fact_and_citation_policy）与知识库表达约束不可被用户
  副本绕过：分层加载时策略层始终取官方版本。
"""

import difflib
import uuid
from typing import Any, Dict, List, Optional

from app.repositories import workspace_repository as store
from app.services import catalog_seed, genre_catalog

_VERSION_COLLECTION = "prompt_version"
_BINDING_COLLECTION = "prompt_binding"

# scope: genre（文体基础提示词）/ category（细分类提示词）/ common_expression（通用表达）
_SCOPES = ("genre", "category", "common_expression")
# 不可被个人副本绕过的分层（始终官方版本）
_LOCKED_LAYERS = ("policy", "knowledge_expression_policy", "title_policy", "structure_policy",
                  "document_format", "formula_policy", "traceability", "academic_abstract")


class PromptError(ValueError):
    pass


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:20]}"


def _binding_id(scope: str, ref_id: str) -> str:
    return f"{scope}:{ref_id}"


# ---------- 官方版本 ----------

def seed_official_prompts() -> Dict[str, int]:
    """把 v0.4 的文体/细分类/通用表达注册为官方提示词版本（幂等）。"""
    seed = catalog_seed.seed_document()
    inserted = 0
    skipped = 0
    for genre in seed.get("genres", []):
        if _insert_prompt_version(f"prompt:genre:{genre['id']}:{genre['version']}", "genre",
                                  genre["id"], genre["version"], {"text": genre["prompt"]}):
            inserted += 1
        else:
            skipped += 1
    for category in seed.get("categories", []):
        if _insert_prompt_version(f"prompt:category:{category['id']}:{category['version']}",
                                  "category", category["id"], category["version"],
                                  {"text": category["prompt"]}):
            inserted += 1
        else:
            skipped += 1
    common = seed.get("common_expression", {})
    if common:
        if _insert_prompt_version(f"prompt:common_expression:{common.get('version', '0.4.0-draft')}",
                                  "common_expression", "common_expression",
                                  common.get("version", "0.4.0-draft"), common):
            inserted += 1
        else:
            skipped += 1
    return {"inserted": inserted, "skipped": skipped}


def _insert_prompt_version(version_id: str, scope: str, ref_id: str, version: str,
                           payload: Dict[str, Any]) -> bool:
    from app.repositories.db import db
    import json as _json

    with db() as conn:
        row = conn.execute(
            "SELECT id FROM official_catalog WHERE kind='prompt_version' AND id=?", (version_id,)
        ).fetchone()
        if row is not None:
            return False
        conn.execute(
            "INSERT INTO official_catalog(kind,id,version,payload) VALUES('prompt_version',?,?,?)",
            (version_id, version,
             _json.dumps({**payload, "scope": scope, "ref_id": ref_id}, ensure_ascii=False, sort_keys=True)),
        )
    return True


def official_version(version_id: str) -> Optional[Dict[str, Any]]:
    row = catalog_seed.get_official("prompt_version", version_id)
    if row is None:
        return None
    payload = row["payload"]
    return {
        "version_id": row["id"],
        "version": row["version"],
        "scope": payload.get("scope", ""),
        "ref_id": payload.get("ref_id", ""),
        "text": payload.get("text", ""),
        "official": True,
    }


def list_official_versions(scope: str, ref_id: str) -> List[Dict[str, Any]]:
    result = []
    for row in catalog_seed.list_official("prompt_version"):
        payload = row["payload"]
        if payload.get("scope") == scope and payload.get("ref_id") == ref_id:
            result.append(
                {
                    "version_id": row["id"],
                    "version": row["version"],
                    "text": payload.get("text", ""),
                    "official": True,
                }
            )
    return result


# ---------- 用户副本与绑定 ----------

def _get_binding(user_id: str, scope: str, ref_id: str) -> Optional[Dict[str, Any]]:
    record = store.get(_BINDING_COLLECTION, _binding_id(scope, ref_id), user_id=user_id)
    return record["payload"] if record else None


def _put_binding(user_id: str, scope: str, ref_id: str, payload: Dict[str, Any]) -> None:
    store.put(_BINDING_COLLECTION, _binding_id(scope, ref_id), payload, user_id=user_id)


def _default_official_id(user_id: str, scope: str, ref_id: str) -> str:
    """该范围当前默认绑定的官方版本：最新（列表末位）官方版本。"""
    versions = list_official_versions(scope, ref_id)
    if not versions and scope == "category":
        category = genre_catalog.get_category(user_id, ref_id)
        if not category["official"]:
            versions = list_official_versions("genre", category["genre_id"])
    if not versions:
        raise PromptError(f"{scope}:{ref_id} 缺少官方默认提示词版本，请先完成官方目录种子。")
    return versions[-1]["version_id"]


def active_prompt(user_id: str, scope: str, ref_id: str) -> Dict[str, Any]:
    """当前生效提示词：个人覆盖版本优先，否则当前绑定的官方版本。"""
    if scope not in _SCOPES:
        raise PromptError(f"未知的提示词范围：{scope}")
    binding = _get_binding(user_id, scope, ref_id)
    official_id = (binding or {}).get("official_version_id") or _default_official_id(user_id, scope, ref_id)
    official = official_version(official_id)
    if official is None:
        raise PromptError(f"绑定的官方版本不存在：{official_id}")
    user_version_id = (binding or {}).get("user_version_id")
    user_version = None
    if user_version_id:
        record = store.get(_VERSION_COLLECTION, user_version_id, user_id=user_id)
        if record:
            user_version = {
                "version_id": record["id"],
                "version": record["payload"].get("version", ""),
                "text": record["payload"].get("text", ""),
                "official": False,
                "created_at": record.get("updated_at", ""),
            }
    active = user_version or official
    return {
        "scope": scope,
        "ref_id": ref_id,
        "active": active,
        "official": official,
        "using_user_copy": user_version is not None,
    }


def active_text(user_id: str, scope: str, ref_id: str) -> str:
    return active_prompt(user_id, scope, ref_id)["active"]["text"]


def save_user_copy(user_id: str, scope: str, ref_id: str, text: str) -> Dict[str, Any]:
    """保存个人副本：新增版本行（历史保留），绑定指向它。空文本视为恢复默认。"""
    if scope not in _SCOPES:
        raise PromptError(f"未知的提示词范围：{scope}")
    if not (text or "").strip():
        return restore_default(user_id, scope, ref_id)
    binding = _get_binding(user_id, scope, ref_id) or {}
    official_id = binding.get("official_version_id") or _default_official_id(user_id, scope, ref_id)
    version_row = _new_id("pv")
    existing = store.list_records(_VERSION_COLLECTION, user_id=user_id)
    seq = len([r for r in existing if r["payload"].get("scope") == scope and r["payload"].get("ref_id") == ref_id]) + 1
    store.put(
        _VERSION_COLLECTION,
        version_row,
        {
            "scope": scope,
            "ref_id": ref_id,
            "version": f"u{seq}",
            "text": text,
            "base_official_version_id": official_id,
        },
        user_id=user_id,
    )
    _put_binding(user_id, scope, ref_id, {**binding, "official_version_id": official_id,
                                          "user_version_id": version_row})
    return active_prompt(user_id, scope, ref_id)


def restore_default(user_id: str, scope: str, ref_id: str) -> Dict[str, Any]:
    """恢复默认：清除个人覆盖（回到当前绑定的官方版本），个人历史版本保留。"""
    binding = _get_binding(user_id, scope, ref_id) or {}
    official_id = binding.get("official_version_id") or _default_official_id(user_id, scope, ref_id)
    _put_binding(user_id, scope, ref_id, {**binding, "official_version_id": official_id,
                                          "user_version_id": None})
    return active_prompt(user_id, scope, ref_id)


def adopt_official(user_id: str, scope: str, ref_id: str, version_id: str) -> Dict[str, Any]:
    """采用官方新版：换绑官方版本并清除个人覆盖（独立操作；旧个人版本保留）。"""
    official = official_version(version_id)
    if official is None or official["scope"] != scope or official["ref_id"] != ref_id:
        raise PromptError("官方版本不存在，或不属于当前提示词范围。")
    binding = _get_binding(user_id, scope, ref_id) or {}
    _put_binding(user_id, scope, ref_id, {**binding, "official_version_id": version_id,
                                          "user_version_id": None})
    return active_prompt(user_id, scope, ref_id)


def list_user_versions(user_id: str, scope: str, ref_id: str) -> List[Dict[str, Any]]:
    rows = store.list_records(_VERSION_COLLECTION, user_id=user_id)
    versions = []
    for row in rows:
        payload = row["payload"]
        if payload.get("scope") == scope and payload.get("ref_id") == ref_id:
            versions.append(
                {
                    "version_id": row["id"],
                    "version": payload.get("version", ""),
                    "text": payload.get("text", ""),
                    "created_at": row.get("updated_at", ""),
                }
            )
    return versions


def diff_text(left: str, right: str, left_label: str = "当前", right_label: str = "目标") -> str:
    """统一的差异展示（恢复默认 / 采用新版前预览）。"""
    diff = difflib.unified_diff(
        (left or "").splitlines(keepends=True),
        (right or "").splitlines(keepends=True),
        fromfile=left_label,
        tofile=right_label,
    )
    return "".join(diff)


# ---------- 备份与恢复 ----------

def backup_payload(user_id: str) -> Dict[str, Any]:
    """导出用户自己的完整提示词副本、绑定关系与版本历史（官方版本不入个人备份）。"""
    return {
        "kind": "logicwriter_prompt_backup",
        "versions": store.list_records(_VERSION_COLLECTION, user_id=user_id),
        "bindings": store.list_records(_BINDING_COLLECTION, user_id=user_id),
    }


def restore_payload(user_id: str, payload: Dict[str, Any]) -> Dict[str, int]:
    """导入个人提示词备份：只恢复当前用户的行，不得越权、不触碰官方版本。"""
    if payload.get("kind") != "logicwriter_prompt_backup":
        raise PromptError("备份文件格式不正确。")
    restored = 0
    for row in payload.get("versions", []):
        record_id = row.get("id")
        body = row.get("payload")
        if not record_id or not isinstance(body, dict):
            continue
        if body.get("scope") not in _SCOPES:
            continue
        store.put(_VERSION_COLLECTION, record_id, body, user_id=user_id)
        restored += 1
    for row in payload.get("bindings", []):
        record_id = row.get("id")
        body = row.get("payload")
        if not record_id or not isinstance(body, dict):
            continue
        scope_key = record_id.split(":", 1)
        if len(scope_key) != 2 or scope_key[0] not in _SCOPES:
            continue
        store.put(_BINDING_COLLECTION, record_id, body, user_id=user_id)
        restored += 1
    return {"restored": restored}


def layer_payload(layer_id: str) -> Optional[Dict[str, Any]]:
    """分层规则的官方内容（锁定层一律取官方版本，用户副本不可绕过）。"""
    if layer_id == "mathtype_required":
        from app.services.word_math import policy
        return policy()
    row = catalog_seed.get_official("layer", layer_id)
    return row["payload"] if row else None


def layer_version(layer_id: str) -> str:
    if layer_id == "mathtype_required":
        from app.services.word_math import POLICY_VERSION
        return POLICY_VERSION
    row = catalog_seed.get_official("layer", layer_id)
    return row["version"] if row else ""
