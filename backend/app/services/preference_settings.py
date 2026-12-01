"""Editable preferences by genre, plus reversible correction exclusions.

多用户：隐私设置按 `settings` 集合中 `<user_id>:privacy` 键存储；纠错排除
与分文体偏好记录在 workspace_records 中带归属列，由仓储层按请求上下文过滤。
"""

from app.core import request_context
from app.repositories import correction_memory_repository
from app.repositories import workspace_repository as store


def settings() -> dict:
    record = store.get("settings", f"{request_context.require_user_id()}:privacy")
    return {"redact_pii": False, **(record["payload"] if record else {})}


def excluded_ids() -> set[int]:
    return {int(record["id"]) for record in store.list_records("correction_exclusions") if record["payload"].get("excluded")}


def records(genre: str = "") -> list[dict]:
    exclusions = excluded_ids()
    scopes = {record["id"]: record["payload"].get("genre", "") for record in store.list_records("correction_scopes")}
    return [record for record in correction_memory_repository.all_corrections(request_context.require_user_id())
            if record["id"] not in exclusions and (not genre or scopes.get(str(record["id"]), "") in {"", genre})]


def custom(genre: str = "") -> list[dict]:
    return [{**record["payload"], "id": record["id"], "revision": record["revision"]}
            for record in store.list_records("preferences") if record["payload"].get("genre", "") in {"", genre}]
