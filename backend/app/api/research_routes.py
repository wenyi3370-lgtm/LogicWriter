"""Authenticated read-only acquisition and explicit local confirmation."""
from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Response, UploadFile
from pydantic import BaseModel, ConfigDict, Field
from typing import Literal

from app.api.deps import current_user
from app.repositories import workspace_repository as store
from app.repositories.db import ACCESS_LOCK
from app.services import knowledge_base, research, research_adapters, social_sources, source_validation

router = APIRouter(prefix="/api/v1/research", tags=["资料获取"])


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class JobInput(Input):
    category_id: str = Field(min_length=1, max_length=80)
    provider: str = Field(default="crossref", max_length=80)
    query: str = Field(default="", max_length=500)
    urls: list[str] = Field(default_factory=list, max_length=20)
    limit: int = Field(default=5, ge=1, le=20)
    reference_source_id: str = Field(default="", max_length=100)


class ExtractInput(Input):
    library_id: str = Field(min_length=1, max_length=80)


class ConfirmInput(ExtractInput):
    item_ids: list[str] = Field(min_length=1, max_length=100)


class UploadInput(Input):
    category_id: str = Field(min_length=1, max_length=80)
    upload_id: str = Field(min_length=1, max_length=100)
    original_url: str = Field(default="", max_length=2000)


class SocialPreviewInput(Input):
    platform: str = Field(max_length=20)
    original_url: str = Field(min_length=1, max_length=2000)


class ValidationInput(Input):
    ast: dict
    title_text: str = Field(max_length=200)
    category_id: str = Field(min_length=1, max_length=80)
    facts: str = Field(default="", max_length=100000)
    extra_library_ids: list[str] = Field(default_factory=list, max_length=10)
    formula_format: Literal["word_native", "mathtype"] = "word_native"


class ComposeInput(Input):
    template_id: str = Field(min_length=1, max_length=100)
    source_id: str = Field(min_length=1, max_length=100)
    slot_values: dict[str, str] = Field(default_factory=dict)


def checked(function, *args):
    try:
        return function(*args)
    except (ValueError, KeyError, PermissionError):
        raise HTTPException(400, "资料操作失败，请核对归属、细分类、原文及输入内容。") from None


@router.get("/adapters")
def adapters(user: dict = Depends(current_user)) -> list:
    return research_adapters.capabilities()


@router.post("/jobs")
def create_job(req: JobInput, user: dict = Depends(current_user)) -> dict:
    return checked(research.create_job, user["id"], req.category_id, req.provider, req.query, req.urls, req.limit,
                   req.reference_source_id)


@router.get("/jobs")
def jobs(category_id: str, user: dict = Depends(current_user)) -> list:
    return research.jobs(user["id"], category_id)


@router.get("/jobs/{job_id}")
def job(job_id: str, user: dict = Depends(current_user)) -> dict:
    return checked(research.job, user["id"], job_id)


@router.post("/jobs/{job_id}/run")
def run(job_id: str, background: BackgroundTasks, user: dict = Depends(current_user)) -> dict:
    data = checked(research.job, user["id"], job_id)
    background.add_task(research.run, user["id"], job_id)
    return data


@router.post("/jobs/{job_id}/resume")
def resume(job_id: str, background: BackgroundTasks, user: dict = Depends(current_user)) -> dict:
    with ACCESS_LOCK:
        data = checked(research.job, user["id"], job_id)
        if data["status"] != "completed":
            data["status"] = "queued"
            store.put("research_jobs", job_id, data, user_id=user["id"])
    background.add_task(research.run, user["id"], job_id)
    return data


@router.post("/jobs/{job_id}/cancel")
def cancel(job_id: str, user: dict = Depends(current_user)) -> dict:
    return checked(research.cancel, user["id"], job_id)


@router.get("/sources")
def sources(category_id: str, user: dict = Depends(current_user)) -> list:
    return checked(research.sources, user["id"], category_id)


@router.post("/sources/from-upload")
def upload(req: UploadInput, user: dict = Depends(current_user)) -> dict:
    return checked(research.import_upload, user["id"], req.category_id, req.upload_id, req.original_url)


@router.post("/social/preview")
def social_preview(req: SocialPreviewInput, _: dict = Depends(current_user)) -> dict:
    try:
        return social_sources.public_preview(req.platform, req.original_url)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


@router.post("/social/import")
def social_import(
    category_id: str = Form(min_length=1, max_length=80),
    platform: str = Form(max_length=20),
    content_level: str = Form(max_length=25),
    original_url: str = Form(min_length=1, max_length=2000),
    title: str = Form("", max_length=300),
    author: str = Form("", max_length=200),
    published_at: str = Form("", max_length=60),
    language: str = Form("", max_length=35),
    comment_id: str = Form("", max_length=128),
    parent_id: str = Form("", max_length=128),
    file: UploadFile = File(...),
    user: dict = Depends(current_user),
) -> dict:
    try:
        source = social_sources.from_copy(platform, content_level, original_url, title, author,
                                          published_at, language, comment_id, parent_id,
                                          file.filename or "", file.file.read(social_sources.MAX_IMPORT_BYTES + 1))
    except UnicodeError:
        raise HTTPException(400, "请使用 UTF-8 编码保存原文文件。") from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    saved = checked(research.save_source, user["id"], category_id, source)
    return checked(research.preview, user["id"], saved["id"])


@router.get("/sources/{source_id}")
def preview(source_id: str, user: dict = Depends(current_user)) -> dict:
    return checked(research.preview, user["id"], source_id)


@router.get("/sources/{source_id}/original", response_class=Response)
def original(source_id: str, user: dict = Depends(current_user)) -> Response:
    import base64
    source = checked(research._get, "research_sources", user["id"], source_id)
    extension = {"application/pdf": "pdf", "text/html": "html", "text/plain": "txt", "text/vtt": "vtt",
                 "application/x-subrip": "srt", "application/json": "json"}.get(source["mime"].split(";")[0], "bin")
    return Response(base64.b64decode(source["raw"]), media_type="application/octet-stream",
                    headers={"Content-Disposition": f'attachment; filename="source-{source_id}.{extension}"'})


@router.post("/sources/{source_id}/extract")
def extract(source_id: str, req: ExtractInput, user: dict = Depends(current_user)) -> dict:
    return checked(research.extract, user["id"], source_id, req.library_id)


@router.post("/sources/{source_id}/confirm")
def confirm(source_id: str, req: ConfirmInput, user: dict = Depends(current_user)) -> dict:
    with ACCESS_LOCK:
        source = checked(research._get, "research_sources", user["id"], source_id)
        imported = source["imports"].get(req.library_id, {})
        allowed = set(imported.get("candidate_ids", []) + [imported.get("material_id")])
        if not set(req.item_ids) <= allowed:
            raise HTTPException(400, "只能确认本资料在所选库中的候选。")
        result = [checked(knowledge_base.confirm_item, user["id"], item) for item in req.item_ids]
        source["confirmation_status"] = "user_confirmed_selection"
        store.put("research_sources", source_id, source, user_id=user["id"])
    return {"items": result, "verification_status": "not_verified"}


@router.post("/validate-document")
def validate(req: ValidationInput, user: dict = Depends(current_user)) -> dict:
    return checked(source_validation.validate, user["id"], req.ast, req.title_text, req.category_id,
                   req.facts, req.extra_library_ids, req.formula_format)


@router.post("/compose")
def compose(req: ComposeInput, user: dict = Depends(current_user)) -> dict:
    from app.services import kb_expression
    source = checked(research._get, "research_sources", user["id"], req.source_id)
    template = checked(knowledge_base._get_item, user["id"], req.template_id)["payload"]
    library_id = template["library_id"]
    material_id = source["imports"].get(library_id, {}).get("material_id", "")
    material = checked(knowledge_base._get_item, user["id"], material_id)["payload"]
    if template["status"] != "confirmed" or material["status"] != "confirmed":
        raise HTTPException(400, "请先确认原句式及本次事实资料。")
    content = template["content"]
    names = kb_expression.parse_slots(content["text"])
    if set(names) != set(req.slot_values) or any(not v or v not in source["text"] for v in req.slot_values.values()):
        raise HTTPException(400, "槽名须与模板一致，事实值须能回到本次确认资料。")
    text = content["text"]
    for name, value in req.slot_values.items():
        text = text.replace("【" + name + "】", value).replace("{{" + name + "}}", value)
    result = checked(source_validation.check_text, user["id"], source["category_id"], text,
                     source["text"], content.get("kind", "body"))
    result["fact_source"] = {"id": req.source_id, "hash": source["content_hash"],
                             "basis": "user_confirmed_material", "verification_status": source["verification_status"]}
    if source["content_level"] in {"subtitle", "automatic_transcript"}:
        for mapping in result["source_mapping"]:
            for slot in mapping["fact_slot_source_map"].values():
                start = slot["start"]
                if start >= 0:
                    slot["timed_locations"] = research.timed_locations(source, start, start + len(slot["value"]))
    return result
