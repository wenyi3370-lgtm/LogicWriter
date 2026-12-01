"""第一部分改造 API：文体目录、独立知识库、提示词版本（/api/v1 前缀）。

端点分组：
- /catalog        三文体九细分类目录 + 用户自建类别（新建/改名/删除/恢复/永久删除）
- /kb             知识库与条目（增删改查、确认/驳回、回收站、共享快照与复制）
- /prompts        提示词版本（当前生效、个人副本、恢复默认、采用官方新版、差异、备份恢复）
- /kb/write-tools 受控写作辅助（标题候选、过渡段）——逐项带来源
"""

from typing import Any, Dict, List

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.api.deps import admin_user, current_user
from app.services import (
    catalog_seed,
    composition,
    formula_compliance,
    genre_catalog,
    knowledge_base,
    kb_expression,
    kb_extraction,
    prompt_versions,
)

router = APIRouter(prefix="/api/v1")


def _guard(exc: ValueError) -> HTTPException:
    from app.services.kb_expression import KBGapError

    if isinstance(exc, KBGapError):
        return HTTPException(400, detail={"code": "kb_gap", "message": str(exc), "gaps": exc.gaps})
    return HTTPException(400, detail={"code": "bad_request", "message": str(exc)})


# ---------- 请求模型 ----------

class CategoryCreate(BaseModel):
    genre_id: str = Field(min_length=1, max_length=40)
    name: str = Field(min_length=1, max_length=60)
    description: str = Field(default="", max_length=300)


class CategoryUpdate(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    description: str = Field(default="", max_length=300)


class PurgeRequest(BaseModel):
    confirm_name: str = Field(min_length=1, max_length=200, description="再次确认：库名或条目内容")


class LibraryCreate(BaseModel):
    category_id: str = Field(min_length=1, max_length=80)
    genre_id: str = Field(min_length=1, max_length=40)
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=500)


class LibraryUpdate(BaseModel):
    name: str = Field(default="", max_length=120)
    description: str = Field(default="", max_length=500)


class ItemCreate(BaseModel):
    type: str = Field(min_length=1, max_length=20, description="material/template/word/rule/learning")
    content: Dict[str, Any] = Field(default_factory=dict)


class ItemUpdate(BaseModel):
    content: Dict[str, Any] = Field(default_factory=dict)


class SnapshotCreate(BaseModel):
    note: str = Field(default="", max_length=300)


class SnapshotCopyRequest(BaseModel):
    name: str = Field(default="", max_length=120)


class PromptSaveRequest(BaseModel):
    text: str = Field(max_length=30_000, description="空文本视为恢复默认")


class PromptAdoptRequest(BaseModel):
    version_id: str = Field(min_length=1, max_length=200)


class PromptDiffRequest(BaseModel):
    left: str = Field(max_length=30_000)
    right: str = Field(max_length=30_000)
    left_label: str = Field(default="当前", max_length=60)
    right_label: str = Field(default="目标", max_length=60)


class PromptRestoreRequest(BaseModel):
    payload: Dict[str, Any] = Field(description="backup_payload 导出的提示词备份")


class OfficialPromptCreate(BaseModel):
    kind: str = Field(min_length=1, max_length=20)
    id: str = Field(min_length=1, max_length=200)
    version: str = Field(min_length=1, max_length=40)
    payload: Dict[str, Any] = Field(default_factory=dict)


class ExtractRequest(BaseModel):
    library_id: str = Field(min_length=1, max_length=80)
    source_id: str = Field(default="", max_length=80, description="文档资料库条目 id")
    text: str = Field(default="", max_length=200_000, description="或直接粘贴文本")
    title_kind: str = Field(default="title", max_length=30, description="标题候选的模板用途")


class TitleCandidateRequest(BaseModel):
    category_id: str = Field(min_length=1, max_length=80)
    topic: str = Field(min_length=1, max_length=200)
    facts: str = Field(default="", max_length=5000)
    extra_library_ids: List[str] = Field(default_factory=list, max_length=10)


class TransitionRequest(BaseModel):
    category_id: str = Field(min_length=1, max_length=80)
    topic: str = Field(min_length=1, max_length=200)
    facts: str = Field(default="", max_length=5000)
    extra_library_ids: List[str] = Field(default_factory=list, max_length=10)


# ---------- 目录 ----------

@router.get("/catalog", summary="三文体九细分类目录（含用户自建类别）")
def get_catalog(user: dict = Depends(current_user)) -> dict:
    return genre_catalog.list_categories(user["id"])


@router.post("/catalog/categories", summary="在所属文体下新建自建类别（默认私有）")
def create_category(req: CategoryCreate, user: dict = Depends(current_user)) -> dict:
    try:
        return genre_catalog.create_category(user["id"], req.genre_id, req.name, req.description)
    except ValueError as exc:
        raise _guard(exc)


@router.put("/catalog/categories/{category_id}", summary="修改自建类别名称与说明")
def update_category(category_id: str, req: CategoryUpdate, user: dict = Depends(current_user)) -> dict:
    try:
        return genre_catalog.update_category(user["id"], category_id, req.name, req.description)
    except ValueError as exc:
        raise _guard(exc)


@router.delete("/catalog/categories/{category_id}", summary="删除自建类别（进回收站）")
def delete_category(category_id: str, user: dict = Depends(current_user)) -> dict:
    try:
        genre_catalog.delete_category(user["id"], category_id)
        return {"ok": True, "id": category_id, "deleted": True}
    except ValueError as exc:
        raise _guard(exc)


@router.post("/catalog/categories/{category_id}/restore", summary="从回收站恢复自建类别")
def restore_category(category_id: str, user: dict = Depends(current_user)) -> dict:
    try:
        genre_catalog.restore_category(user["id"], category_id)
        return {"ok": True, "id": category_id, "restored": True}
    except (ValueError, KeyError) as exc:
        raise _guard(exc if isinstance(exc, ValueError) else ValueError("类别不存在或没有权限。"))


# ---------- 知识库 ----------

@router.get("/kb/libraries", summary="当前用户的知识库列表（可按细分类过滤）")
def list_libraries(category_id: str = "", deleted: bool = False, user: dict = Depends(current_user)) -> list:
    return knowledge_base.list_libraries(user["id"], category_id, include_deleted=deleted)


@router.post("/kb/libraries", summary="新建私有知识库")
def create_library(req: LibraryCreate, user: dict = Depends(current_user)) -> dict:
    try:
        return knowledge_base.create_library(user["id"], req.category_id, req.genre_id, req.name, req.description)
    except ValueError as exc:
        raise _guard(exc)


@router.put("/kb/libraries/{library_id}", summary="修改知识库名称与说明")
def update_library(library_id: str, req: LibraryUpdate, user: dict = Depends(current_user)) -> dict:
    try:
        return knowledge_base.update_library(user["id"], library_id, req.name, req.description)
    except ValueError as exc:
        raise _guard(exc)


@router.delete("/kb/libraries/{library_id}", summary="删除知识库（进回收站，可恢复）")
def delete_library(library_id: str, user: dict = Depends(current_user)) -> dict:
    try:
        knowledge_base.delete_library(user["id"], library_id)
        return {"ok": True, "id": library_id}
    except ValueError as exc:
        raise _guard(exc)


@router.post("/kb/libraries/{library_id}/restore", summary="恢复回收站中的知识库")
def restore_library(library_id: str, user: dict = Depends(current_user)) -> dict:
    try:
        knowledge_base.restore_library(user["id"], library_id)
        return {"ok": True, "id": library_id}
    except (ValueError, KeyError) as exc:
        raise _guard(exc if isinstance(exc, ValueError) else ValueError("知识库不存在或没有权限。"))


@router.post("/kb/libraries/{library_id}/purge", summary="永久删除知识库（二次确认）")
def purge_library(library_id: str, req: PurgeRequest, user: dict = Depends(current_user)) -> dict:
    try:
        knowledge_base.purge_library(user["id"], library_id, req.confirm_name)
        return {"ok": True, "id": library_id, "purged": True}
    except ValueError as exc:
        raise _guard(exc)


@router.get("/kb/libraries/{library_id}/items", summary="库内条目（type/status 过滤）")
def list_items(library_id: str, type: str = "", status: str = "", user: dict = Depends(current_user)) -> list:
    try:
        return knowledge_base.list_items(user["id"], library_id, type, status)
    except ValueError as exc:
        raise _guard(exc)


@router.post("/kb/libraries/{library_id}/items", summary="新增条目（一律待确认）")
def add_item(library_id: str, req: ItemCreate, user: dict = Depends(current_user)) -> dict:
    try:
        return knowledge_base.add_item(user["id"], library_id, req.type, req.content)
    except ValueError as exc:
        raise _guard(exc)


@router.post("/kb/items/{item_id}/confirm", summary="确认入库（确认后才能用于写作）")
def confirm_item(item_id: str, user: dict = Depends(current_user)) -> dict:
    try:
        return knowledge_base.confirm_item(user["id"], item_id)
    except ValueError as exc:
        raise _guard(exc)


@router.post("/kb/items/{item_id}/reject", summary="驳回待确认条目")
def reject_item(item_id: str, user: dict = Depends(current_user)) -> dict:
    try:
        return knowledge_base.reject_item(user["id"], item_id)
    except ValueError as exc:
        raise _guard(exc)


@router.put("/kb/items/{item_id}", summary="修改条目（已确认条目回到待确认）")
def update_item(item_id: str, req: ItemUpdate, user: dict = Depends(current_user)) -> dict:
    try:
        return knowledge_base.update_item(user["id"], item_id, req.content)
    except ValueError as exc:
        raise _guard(exc)


@router.delete("/kb/items/{item_id}", summary="删除条目（进回收站）")
def delete_item(item_id: str, user: dict = Depends(current_user)) -> dict:
    try:
        knowledge_base.delete_item(user["id"], item_id)
        return {"ok": True, "id": item_id}
    except ValueError as exc:
        raise _guard(exc)


@router.post("/kb/items/{item_id}/restore", summary="恢复回收站条目")
def restore_item(item_id: str, user: dict = Depends(current_user)) -> dict:
    try:
        knowledge_base.restore_item(user["id"], item_id)
        return {"ok": True, "id": item_id}
    except (ValueError, KeyError) as exc:
        raise _guard(exc if isinstance(exc, ValueError) else ValueError("条目不存在或没有权限。"))


@router.post("/kb/items/{item_id}/purge", summary="永久删除条目（二次确认）")
def purge_item(item_id: str, req: PurgeRequest, user: dict = Depends(current_user)) -> dict:
    try:
        knowledge_base.purge_item(user["id"], item_id, req.confirm_name)
        return {"ok": True, "id": item_id, "purged": True}
    except ValueError as exc:
        raise _guard(exc)


@router.get("/kb/trash", summary="回收站：已删除的库与条目")
def kb_trash(user: dict = Depends(current_user)) -> dict:
    return knowledge_base.list_trash(user["id"])


@router.post("/kb/libraries/{library_id}/snapshot", summary="提交共享快照（整库冻结，原库继续保留）")
def publish_snapshot(library_id: str, req: SnapshotCreate, user: dict = Depends(current_user)) -> dict:
    try:
        return knowledge_base.publish_snapshot(user["id"], library_id, req.note)
    except ValueError as exc:
        raise _guard(exc)


@router.get("/kb/snapshots", summary="我的共享快照列表")
def list_snapshots(user: dict = Depends(current_user)) -> list:
    return knowledge_base.list_snapshots(user["id"])


@router.post("/kb/snapshots/{snapshot_id}/copy", summary="把快照复制为私有库（保留来源，上游变化不影响副本）")
def copy_snapshot(snapshot_id: str, req: SnapshotCopyRequest, user: dict = Depends(current_user)) -> dict:
    try:
        return knowledge_base.copy_snapshot(user["id"], snapshot_id, req.name)
    except ValueError as exc:
        raise _guard(exc)


# ---------- 提示词版本 ----------

@router.get("/prompts", summary="全部提示词范围概览（文体/细分类/通用表达）")
def prompts_overview(user: dict = Depends(current_user)) -> dict:
    catalog = genre_catalog.list_categories(user["id"])
    scopes = []
    for genre in catalog["genres"]:
        scopes.append({"scope": "genre", "ref_id": genre["id"], "name": genre["name"], "official": True})
        for category in genre["categories"]:
            scopes.append({"scope": "category", "ref_id": category["id"],
                           "name": f"{genre['name']}·{category['name']}", "official": category.get("official", True)})
    scopes.append({"scope": "common_expression", "ref_id": "common_expression", "name": "通用表达规则", "official": True})
    result = []
    for scope in scopes:
        try:
            info = prompt_versions.active_prompt(user["id"], scope["scope"], scope["ref_id"])
        except ValueError:
            continue
        result.append({
            **scope,
            "using_user_copy": info["using_user_copy"],
            "active_version": info["active"].get("version", ""),
            "official_version": info["official"].get("version", ""),
        })
    layers = []
    for layer_id in ("fact_and_citation_policy", "knowledge_bound_expression", "knowledge_bound_titles",
                     "academic_transitions", "required_word_format", "mathtype_required",
                     "visible_sentence_and_vocabulary_sources", "academic_abstract"):
        payload = prompt_versions.layer_payload(layer_id)
        if payload:
            layers.append({"id": layer_id, "version": prompt_versions.layer_version(layer_id), "locked": True})
    return {"prompts": result, "locked_layers": layers}


@router.get("/prompts/{scope}/{ref_id}", summary="当前生效提示词 + 官方版本 + 个人历史")
def prompt_detail(scope: str, ref_id: str, user: dict = Depends(current_user)) -> dict:
    try:
        info = prompt_versions.active_prompt(user["id"], scope, ref_id)
    except ValueError as exc:
        raise _guard(exc)
    return {
        **info,
        "user_versions": prompt_versions.list_user_versions(user["id"], scope, ref_id),
        "official_versions": prompt_versions.list_official_versions(scope, ref_id),
    }


@router.put("/prompts/{scope}/{ref_id}", summary="保存个人副本（新版本，历史保留；空文本恢复默认）")
def save_prompt(scope: str, ref_id: str, req: PromptSaveRequest, user: dict = Depends(current_user)) -> dict:
    try:
        return prompt_versions.save_user_copy(user["id"], scope, ref_id, req.text)
    except ValueError as exc:
        raise _guard(exc)


@router.post("/prompts/{scope}/{ref_id}/restore-default", summary="恢复默认（回到当前绑定的官方版本）")
def restore_prompt_default(scope: str, ref_id: str, user: dict = Depends(current_user)) -> dict:
    try:
        return prompt_versions.restore_default(user["id"], scope, ref_id)
    except ValueError as exc:
        raise _guard(exc)


@router.post("/prompts/{scope}/{ref_id}/adopt", summary="采用官方新版（独立操作，旧版本保留）")
def adopt_prompt(scope: str, ref_id: str, req: PromptAdoptRequest, user: dict = Depends(current_user)) -> dict:
    try:
        return prompt_versions.adopt_official(user["id"], scope, ref_id, req.version_id)
    except ValueError as exc:
        raise _guard(exc)


@router.post("/prompts/diff", summary="差异预览（恢复默认 / 采用新版前查看）")
def prompt_diff(req: PromptDiffRequest, user: dict = Depends(current_user)) -> dict:
    return {"diff": prompt_versions.diff_text(req.left, req.right, req.left_label, req.right_label)}


@router.get("/prompts/backup", summary="导出个人提示词备份（副本、绑定与历史）")
def backup_prompts(user: dict = Depends(current_user)) -> dict:
    return prompt_versions.backup_payload(user["id"])


@router.post("/prompts/backup", summary="导入个人提示词备份（只恢复本人数据）")
def restore_prompts(req: PromptRestoreRequest, user: dict = Depends(current_user)) -> dict:
    try:
        return prompt_versions.restore_payload(user["id"], req.payload)
    except ValueError as exc:
        raise _guard(exc)


@router.post("/admin/official/prompts", summary="管理员：登记官方新版本（新 id，不覆盖旧版本）")
def create_official_prompt(req: OfficialPromptCreate, user: dict = Depends(admin_user)) -> dict:
    try:
        return catalog_seed.put_official(req.kind, req.id, req.version, req.payload)
    except ValueError as exc:
        raise _guard(exc)


# ---------- 受控写作辅助 ----------

_TITLE_SYSTEM = (
    "你是标题填槽助手。只能使用用户给出的「已确认标题模板」逐条填槽：保留模板语序与标点，"
    "只替换明确开放的事实槽位；槽值只能来自本次事实清单。"
    "输出格式：每行一个候选，行首写模板编号加冒号，例如「T1: ……」。"
    "模板槽位不适用或事实不足时不要输出该候选，改用「缺口：」开头的行说明原因。不要输出其他内容。"
)
_TRANSITION_SYSTEM = (
    "你是过渡段填槽助手。只能使用用户给出的「已确认过渡段原句式」逐句填槽：保留模板语序与标点，"
    "只填入明确开放的事实槽位；槽值只能来自本次事实清单。"
    "输出格式：每行一句，行首写模板编号加冒号，例如「T2: ……」。"
    "缺少合适模板时用「缺口：」开头的行说明，不凑字、不重复、不补造事实。不要输出其他内容。"
)


def _complete_text(messages: list) -> Dict[str, Any]:
    """受控填槽的模型调用（与主链路同一客户端与降级纪律：失败如实报告）。"""
    from app.core.config import get_settings
    from app.services import llm_writer
    from app.services.llm_client import LLMError

    settings = get_settings()
    if not settings.llm_enabled:
        return {"text": "", "llm_error": {"code": "llm_disabled",
                                          "message": "模型服务未启用：已给出可用模板清单，可人工填槽或启用模型后再生成。"}}
    try:
        client = llm_writer.get_client()
        result = client.complete(messages, max_tokens=settings.llm_max_tokens, temperature=0.3)
    except LLMError as exc:
        return {"text": "", "llm_error": {"code": exc.code, "message": exc.message}}
    if not result.text.strip():
        return {"text": "", "llm_error": {"code": "empty_response", "message": "模型返回了空内容"}}
    return {"text": result.text}


@router.post("/kb/extract", summary="从资料自动提取句式与词语候选（一律待确认，不进入可用范围）")
def extract_candidates(req: ExtractRequest, user: dict = Depends(current_user)) -> dict:
    try:
        if req.source_id:
            return kb_extraction.extract_from_source(user["id"], req.library_id, req.source_id,
                                                     title_kind=req.title_kind)
        candidates = kb_extraction.extract_candidates(req.text, title_kind=req.title_kind)
        return kb_extraction.apply_candidates(user["id"], req.library_id, candidates,
                                              source_title="粘贴文本")
    except ValueError as exc:
        raise _guard(exc)


@router.post("/kb/title-candidates", summary="标题候选：已确认标题模板填槽，逐条附来源；无模板报缺口")
def title_candidates(req: TitleCandidateRequest, user: dict = Depends(current_user)) -> dict:
    try:
        kb_context = knowledge_base.confirmed_context(user["id"], req.category_id, req.extra_library_ids)
        genre = genre_catalog.get_category(user["id"], req.category_id)
        kind_by_genre = {"academic": "title", "media": "viral_title", "institutional": "institution_title"}
        kind = kind_by_genre.get(genre["genre_id"], "title")
        templates = kb_expression.require_templates(kb_context["templates"], kind, "标题")
        words = kb_expression.require_words(kb_context["words"])
        fact_slots = kb_expression.register_fact_slots(req.facts)
        block, numbered = kb_expression.build_generation_block(templates, words, fact_slots)
        composed = composition.compose(user["id"], req.category_id, extra_library_ids=req.extra_library_ids)
        messages = [
            {"role": "system", "content": _TITLE_SYSTEM + "\n" + "\n\n".join(composed["system_layers"][:2])},
            {"role": "user", "content": f"写作主题：{req.topic}\n\n可用事实：{req.facts or '（无）'}\n\n{block}"},
        ]
        outcome = _complete_text(messages)
        parsed = kb_expression.build_title_candidates(numbered, outcome["text"], kb_context["libraries"],
                                                      words, req.facts)
        return {
            "candidates": parsed["candidates"],
            "unmatched": parsed["unmatched"],
            "gaps": ([f"未匹配行：{item['reason']}" for item in parsed["unmatched"]] +
                     ["标题含未核实事实槽或来源缺口" for i in parsed["candidates"]
                      if i["status"] != "matched" or not i["source_document"] or not i["source_location"]]),
            "model_text": outcome["text"],
            "llm_error": outcome.get("llm_error"),
            "templates": numbered,
            "library_versions": kb_context["libraries"],
            "rule_versions": composed["versions"],
        }
    except ValueError as exc:
        raise _guard(exc)


@router.post("/kb/transition", summary="过渡段：约300字目标，库内原句式逐句填槽并附来源；缺口如实报告")
def transition_block(req: TransitionRequest, user: dict = Depends(current_user)) -> dict:
    try:
        kb_context = knowledge_base.confirmed_context(user["id"], req.category_id, req.extra_library_ids)
        templates = kb_expression.require_templates(kb_context["templates"], "transition", "过渡段")
        words = kb_expression.require_words(kb_context["words"])
        fact_slots = kb_expression.register_fact_slots(req.facts)
        block, numbered = kb_expression.build_generation_block(templates, words, fact_slots)
        composed = composition.compose(user["id"], req.category_id, extra_library_ids=req.extra_library_ids)
        messages = [
            {"role": "system", "content": _TRANSITION_SYSTEM + "\n" + "\n\n".join(composed["system_layers"][:2])},
            {"role": "user", "content": f"写作主题：{req.topic}\n\n可用事实：{req.facts or '（无）'}\n\n{block}"},
        ]
        outcome = _complete_text(messages)
        parsed = kb_expression.parse_controlled_output(
            outcome["text"], numbered, words, kb_context["libraries"],
            fact_slots=fact_slots, facts_text=req.facts,
        )
        return {
            "body": parsed["body"],
            "sentences": parsed["sentences"],
            "source_mapping": parsed["source_mapping"],
            "gaps": parsed["gaps"],
            "unmatched": parsed["unmatched"],
            "character_count": len(parsed["body"]),
            "target_characters": 300,
            "llm_error": outcome.get("llm_error"),
            "library_versions": kb_context["libraries"],
            "rule_versions": composed["versions"],
        }
    except ValueError as exc:
        raise _guard(exc)


@router.get("/kb/formula-environment", summary="MathType 环境探测（导出公式合规前置）")
def formula_environment(user: dict = Depends(current_user)) -> dict:
    return formula_compliance.environment_status()
