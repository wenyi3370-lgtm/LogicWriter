"""HTTP adapters for the durable single-user workspace."""

import base64
import platform
import sqlite3

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import Response
from pydantic import ValidationError

from app.api.deps import admin_user, current_user, writer_user
from app.core.config import APP_VERSION
from app.repositories.workspace_repository import ConflictError
from app.schemas import workspace as ws
from app.schemas.writing_skill import SkillPrepareRequest
from app.services import library, llm_writer, preference_settings, privacy, tasks, workspace
from app.services import maintenance
from app.services import digital_governance

router = APIRouter(prefix="/api/v1")


@router.get("/rules", response_model=ws.JsonResponse)
def writing_rules(user: dict = Depends(current_user)):
    """规则注册表：全部规则的元数据与当前用户的启停状态（含注册表版本）。"""
    from app.services import rule_registry
    disabled = rule_registry.disabled_rule_ids()
    return {"version": rule_registry.registry_version(),
            "items": [{**rule, "enabled": rule["id"] not in disabled}
                      for rule in rule_registry.all_rules()]}


@router.put("/rules/{rule_id}/enabled", response_model=ws.JsonResponse)
def toggle_writing_rule(rule_id: str, req: ws.RuleToggle, user: dict = Depends(current_user)):
    from app.services import rule_registry
    try:
        return checked(rule_registry.set_enabled, rule_id, req.enabled)
    except rule_registry.RuleError as exc:
        raise HTTPException(400, str(exc))


@router.get('/writing-skills/digital-governance', response_model=ws.JsonResponse)
def writing_skill_catalog(user: dict = Depends(current_user)):
    return digital_governance.public_catalog()


@router.post('/writing-skills/digital-governance/prepare', response_model=ws.JsonResponse)
def writing_skill_prepare(req: SkillPrepareRequest, user: dict = Depends(current_user)):
    return checked(digital_governance.prepare, req.topic, req.context.model_dump(mode='json'))


@router.get('/writing-skills/digital-governance/sources/{index}', response_model=ws.JsonResponse)
def writing_skill_source(index: int, user: dict = Depends(current_user)):
    return checked(digital_governance.source_document, index)


@router.get('/tasks/{task_id}/exports', response_model=ws.JsonResponse)
def task_exports(task_id: str, user: dict = Depends(current_user)):
    return checked(workspace.get_record, 'task_exports', task_id)['payload']


@router.get("/system/health", response_model=ws.JsonResponse)
def health():
    return {"app": "LogicWriter", "version": APP_VERSION}


def checked(function, *args, **kwargs):
    try:
        return function(*args, **kwargs)
    except KeyError:
        raise HTTPException(404, "记录不存在或已移入回收站。")
    except ConflictError as exc:
        raise HTTPException(409, str(exc))
    except ValidationError:
        raise HTTPException(422, "写作请求参数不合法，请检查主题、材料长度和章节设置。")
    except (ValueError, sqlite3.DatabaseError) as exc:
        raise HTTPException(400, str(exc) if isinstance(exc, ValueError) else "数据库备份无效，原数据未改变。")


@router.get("/manuscripts", response_model=ws.JsonResponse)
def manuscripts(deleted: bool = False, user: dict = Depends(current_user)):
    return {"items": workspace.list_manuscripts(deleted)}


@router.put("/manuscripts/{record_id}", response_model=ws.JsonResponse)
def save_manuscript(record_id: str, req: ws.SaveManuscript, user: dict = Depends(current_user)):
    return checked(workspace.save_manuscript, record_id, req.payload, req.expected_revision, req.reason)


@router.get("/manuscripts/{record_id}", response_model=ws.JsonResponse)
def manuscript(record_id: str, user: dict = Depends(current_user)):
    return workspace.manuscript_view(checked(workspace.get_record, "manuscripts", record_id))


@router.delete("/manuscripts/{record_id}", response_model=ws.JsonResponse)
def delete_manuscript(record_id: str, user: dict = Depends(current_user)):
    checked(workspace.delete_record, "manuscripts", record_id)
    return {"deleted": True}


@router.post("/manuscripts/{record_id}/restore", response_model=ws.JsonResponse)
def recover_manuscript(record_id: str, user: dict = Depends(current_user)):
    return workspace.manuscript_view(checked(workspace.delete_record, "manuscripts", record_id, True))


@router.get("/manuscripts/{record_id}/versions", response_model=ws.JsonResponse)
def manuscript_versions(record_id: str, user: dict = Depends(current_user)):
    return {"items": checked(workspace.history, record_id)}


@router.post("/manuscripts/{record_id}/versions/restore", response_model=ws.JsonResponse)
def restore_manuscript_version(record_id: str, req: ws.RestoreVersion, user: dict = Depends(current_user)):
    return checked(workspace.restore, record_id, req.revision, req.expected_revision)


@router.get("/manuscripts/{record_id}/versions/{revision}", response_model=ws.JsonResponse)
def manuscript_version(record_id: str, revision: int, user: dict = Depends(current_user)):
    return checked(workspace.version, record_id, revision)


@router.post("/manuscripts/compose", response_model=ws.JsonResponse)
def compose_manuscript(req: ws.ComposeRequest, user: dict = Depends(current_user)):
    return checked(workspace.compose, req.document_type, [section.model_dump() for section in req.sections], req.previous_ast)


@router.get("/library", response_model=ws.JsonResponse)
def source_library(q: str = Query("", max_length=200), user: dict = Depends(current_user)):
    return {"items": library.list_sources(q)}


@router.get("/library/{record_id}", response_model=ws.JsonResponse)
def source_document(record_id: str, user: dict = Depends(current_user)):
    return library.source_view(checked(workspace.get_record, "sources", record_id))


@router.get("/library/{record_id}/original", response_class=Response, response_model=None)
def original_document(record_id: str, user: dict = Depends(current_user)):
    record = checked(workspace.get_record, "sources", record_id)
    original = record["payload"].get("original")
    if not original:
        raise HTTPException(404, "未保留原文件。")
    return Response(base64.b64decode(original), media_type="application/octet-stream",
                    headers={"Content-Disposition": "attachment; filename=document." + record["payload"]["format"]})


@router.post("/library/{record_id}/reparse", response_model=ws.JsonResponse)
def reparse_document(record_id: str, user: dict = Depends(current_user)):
    return checked(library.reparse_source, record_id)


@router.delete("/library/{record_id}", response_model=ws.JsonResponse)
def delete_source(record_id: str, user: dict = Depends(current_user)):
    checked(workspace.delete_record, "sources", record_id)
    return {"deleted": True}


@router.post("/evidence", response_model=ws.JsonResponse)
def document_evidence(req: ws.EvidenceRequest, user: dict = Depends(current_user)):
    return library.evidence(req.text, req.source_ids)


@router.get("/preferences", response_model=ws.JsonResponse)
def preferences(genre: str = "", user: dict = Depends(current_user)):
    from app.services.writer_profile import build_profile
    return {"items": preference_settings.custom(genre), "learned": build_profile(genre),
            "excluded_corrections": sorted(preference_settings.excluded_ids())}


@router.post("/preferences", response_model=ws.JsonResponse)
def add_preference(req: ws.PreferenceRequest, user: dict = Depends(current_user)):
    record = workspace.save_record("preferences", workspace.new_id(), req.model_dump())
    return {"id": record["id"], **record["payload"]}


@router.put("/preferences/{record_id}", response_model=ws.JsonResponse)
def edit_preference(record_id: str, req: ws.PreferenceRequest, user: dict = Depends(current_user)):
    checked(workspace.get_record, "preferences", record_id)
    record = workspace.save_record("preferences", record_id, req.model_dump())
    return {"id": record["id"], **record["payload"]}


@router.delete("/preferences/{record_id}", response_model=ws.JsonResponse)
def delete_preference(record_id: str, user: dict = Depends(current_user)):
    checked(workspace.delete_record, "preferences", record_id)
    return {"deleted": True}


@router.put("/corrections/{record_id}/settings", response_model=ws.JsonResponse)
def correction_settings(record_id: int, req: ws.CorrectionSetting, user: dict = Depends(current_user)):
    workspace.save_record("correction_exclusions", str(record_id), {"excluded": req.excluded})
    workspace.save_record("correction_scopes", str(record_id), {"genre": req.genre})
    return {"saved": True}


@router.get("/privacy/settings", response_model=ws.JsonResponse)
def privacy_settings(user: dict = Depends(current_user)):
    return preference_settings.settings()


@router.put("/privacy/settings", response_model=ws.JsonResponse)
def save_privacy_settings(req: ws.PrivacySettings, user: dict = Depends(current_user)):
    workspace.save_record("settings", f"{user['id']}:privacy", req.model_dump())
    return req.model_dump()


@router.post("/privacy/inspect", response_model=ws.JsonResponse)
def inspect_privacy(req: ws.PrivacyText, user: dict = Depends(current_user)):
    return privacy.inspect(req.text)


@router.post("/tasks", response_model=ws.JsonResponse)
def create_task(req: ws.TaskRequest, user: dict = Depends(writer_user)):
    return checked(tasks.create, req.kind, req.payload)


@router.get("/tasks", response_model=ws.JsonResponse)
def recent_tasks(user: dict = Depends(current_user)):
    return {"items": tasks.recent()}


@router.get("/tasks/{task_id}", response_model=ws.JsonResponse)
def task_status(task_id: str, after: int = Query(0, ge=0), user: dict = Depends(current_user)):
    return checked(tasks.view, task_id, after)


@router.post("/tasks/{task_id}/cancel", response_model=ws.JsonResponse)
def cancel_task(task_id: str, user: dict = Depends(current_user)):
    return checked(tasks.cancel, task_id)


@router.post("/tasks/{task_id}/resume", response_model=ws.JsonResponse)
def resume_task(task_id: str, user: dict = Depends(current_user)):
    return checked(tasks.resume, task_id)


@router.get("/system/usage", response_model=ws.JsonResponse)
def system_usage(user: dict = Depends(current_user)):
    from app.services import quota
    return quota.usage_overview(user["id"])


@router.get("/system/diagnostics", response_model=ws.JsonResponse)
def diagnostics(_: dict = Depends(admin_user)):
    return {"version": APP_VERSION, "python": platform.python_version(), "sqlite": sqlite3.sqlite_version,
            "llm": llm_writer.status(), **maintenance.diagnostics()}


@router.get("/system/backup", response_class=Response, response_model=None)
def backup_workspace(_: dict = Depends(admin_user)):
    return Response(maintenance.backup(), media_type="application/vnd.sqlite3",
                    headers={"Content-Disposition": "attachment; filename=logicwriter-backup.sqlite3"})


@router.post("/system/restore", response_model=ws.JsonResponse)
def restore_workspace(file: UploadFile = File(...), _: dict = Depends(admin_user)):
    try:
        return checked(maintenance.restore, file.file.read(maintenance.MAX_BACKUP_BYTES + 1))
    finally:
        file.file.close()
