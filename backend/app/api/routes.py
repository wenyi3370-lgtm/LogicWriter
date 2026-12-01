"""接口层：HTTP 路由。只做参数接收与响应封装，不写业务逻辑。"""

import json

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import JSONResponse, StreamingResponse

from app.api.deps import current_user, writer_user
from app.core import request_context
from app.core.config import RECENT_CORRECTIONS_LIMIT, RECENT_FEEDBACK_LIMIT
from app.schemas import responses as rs
from app.schemas.requests import (
    AcademicWriteRequest,
    AstBuildRequest,
    CorpusUploadRequest,
    CorrectionRequest,
    DiffRequest,
    DocxExportRequest,
    FigureRequest,
    FormulaRequest,
    GenerateRequest,
    IssueFeedbackRequest,
    MarkdownExportRequest,
    ReviewRequest,
    RewriteRequest,
    TableRequest,
)
from app.services import (
    academic_writer,
    artifact_engine,
    correction_memory,
    digital_governance,
    docx_export,
    document_ast,
    document_parser,
    feedback,
    genre_pack,
    llm_writer,
    library,
    pipeline,
    review,
    rewriter,
    text_diff,
    user_corpus,
    writer_profile,
)

router = APIRouter(prefix="/api/v1")


@router.post("/documents/parse", response_model=rs.ParsedDocumentResponse, summary="本地解析上传文档")
def parse_document(file: UploadFile = File(...), save_to_library: bool = Form(False), keep_original: bool = Form(False), user: dict = Depends(writer_user)):
    try:
        content = file.file.read(document_parser.MAX_UPLOAD_BYTES + 1)
        parsed = document_parser.parse_document(file.filename, content)
        if save_to_library or keep_original:
            parsed["source_id"] = library.save_source(parsed, content if keep_original else None)["id"]
        return parsed
    except document_parser.DocumentParseError as exc:
        return JSONResponse(status_code=exc.status_code, content={"error": {"code": exc.code, "message": str(exc)}})
    finally:
        file.file.close()


def _ensure_section(pack: dict, section: str) -> None:
    """未知章节显式拒绝（BE-01），不再静默回落到默认章节。"""
    known = genre_pack.structure(pack)
    if section not in known:
        raise HTTPException(
            status_code=422,
            detail=f"未知章节：{section}。当前文体可用章节：{'、'.join(known)}",
        )


def _guard(exc: ValueError) -> HTTPException:
    """服务层对非法输入抛 ValueError（无数据不渲染等红线），统一转为 400。

    知识库受控模式的缺口（空库/缺模板/缺词/模型未启用）带结构化 code 与
    gaps 列表，前端据实提示补充位置，不展示虚假的生成成功。"""
    from app.services.kb_expression import KBGapError

    if isinstance(exc, KBGapError):
        return HTTPException(status_code=400,
                             detail={"code": "kb_gap", "message": str(exc), "gaps": exc.gaps})
    return HTTPException(status_code=400, detail=str(exc))


@router.get("/genres", response_model=rs.GenreListResponse, summary="文体列表与开放状态（v0.4）")
def genres(user: dict = Depends(current_user)) -> dict:
    return {"genres": genre_pack.list_genres(), "open": genre_pack.open_genres()}


@router.get("/genres/{document_type}", response_model=rs.GenreDetailResponse, summary="查看文体配置包")
def genre_detail(document_type: str, user: dict = Depends(current_user)) -> dict:
    try:
        pack = genre_pack.load_pack(document_type)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except FileNotFoundError as exc:
        raise HTTPException(status_code=500, detail=str(exc))
    return {"pack": pack}


# exclude_none：LLM 失败原因 llm_error 在成功/禁用时是"键缺席"而非 null（有测试锁定该语义）。
@router.post(
    "/generate",
    response_model=rs.GenerateResponse,
    response_model_exclude_none=True,
    summary="运行完整写作链路",
)
def generate(req: GenerateRequest, user: dict = Depends(writer_user)) -> dict:
    _ensure_section(genre_pack.load_pack(req.document_type), req.section)
    if req.writing_skill:
        _skill_pack(req.document_type, req.writing_skill.model_dump(mode='json'), req.topic, True)
    try:
        return pipeline.run_pipeline(req)
    except ValueError as exc:
        # 知识库受控模式的空库/缺模板/模型未启用等缺口：统一 400 + kb_gap
        raise _guard(exc)


def _skill_pack(document_type: str, context: dict | None, topic: str = '', enforce: bool = False) -> dict:
    try:
        return digital_governance.apply(genre_pack.load_pack(document_type), context, topic, enforce)
    except ValueError as exc:
        raise HTTPException(422, str(exc))


def _sse_frame(event: str, payload: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


def _sse_error(code: str, message: str) -> str:
    payload = {"error": {"code": code, "message": message}}
    return _sse_frame("error", payload)


@router.post(
    "/generate/stream",
    summary="流式运行完整写作链路（SSE；draft 分片仅在 LLM 启用且修复轮数为 0 时下发）",
)
def generate_stream(req: GenerateRequest, user: dict = Depends(writer_user)) -> StreamingResponse:
    # pack 校验在流开始之前完成：错误仍走统一 JSON 错误格式（422），不走 error 事件
    pack = _skill_pack(req.document_type, req.writing_skill.model_dump(mode='json') if req.writing_skill else None, req.topic, True)
    _ensure_section(pack, req.section)

    def events():
        request_context.set_user_id(user["id"])
        try:
            for name, payload in pipeline.stream_section_chain(
                req.topic, req.section, req.domain, req.facts,
                req.negative_constraints, req.document_type, req.structure, pack=pack,
                category_id=req.category_id, extra_library_ids=req.extra_library_ids,
            ):
                yield _sse_frame(name, payload)
        except ValueError as exc:
            yield _sse_error("bad_request", str(exc))
        except Exception:
            # 流已开始，HTTP 状态无法再改：错误以 error 事件下发，保持统一错误格式
            yield _sse_error("internal_error", "流式链路执行失败")

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache"},
    )


@router.post("/review", response_model=rs.ReviewResponse, summary="对已有文本做六类检查（v0.2 Review）")
def review_text(req: ReviewRequest, user: dict = Depends(current_user)) -> dict:
    pack = _skill_pack(req.document_type, req.writing_skill.model_dump(mode='json') if req.writing_skill else None)
    _ensure_section(pack, req.section)
    return review.run_review(req.text, req.domain, req.section, req.negative_constraints, pack=pack)


@router.post("/rewrite", response_model=rs.RewriteResponse, summary="按诊断结果做最小必要修改（v0.3 Rewrite）")
def rewrite_text(req: RewriteRequest, user: dict = Depends(current_user)) -> dict:
    from app.services import source_validation
    pack = _skill_pack(req.document_type, req.writing_skill.model_dump(mode='json') if req.writing_skill else None)
    _ensure_section(pack, req.section)
    if not req.category_id:
        raise _guard(ValueError("修改必须选择细分类并核对已确认知识库。"))
    result = rewriter.run_rewrite(
        req.text, req.section, req.domain, req.negative_constraints, req.goals, pack=pack
    )
    try:
        checked = source_validation.check_text(user["id"], req.category_id, result["text_after"], req.facts)
    except ValueError as exc:
        raise _guard(exc)
    if not checked["complete"]:
        raise _guard(ValueError("修改结果缺少已确认知识库来源，请先补充原句式、词语和事实依据。"))
    return result


@router.post(
    "/ast/build",
    response_model=rs.AstBuildResponse,
    summary="把成稿解析为 Document AST 并做一致性校验（v0.5，v1.0 支持产物挂载）",
)
def ast_build(req: AstBuildRequest, user: dict = Depends(current_user)) -> dict:
    try:
        doc, problems = document_ast.build_ast(
            req.document_type,
            req.sections,
            [c.model_dump() for c in req.citations],
            [a.model_dump() for a in req.artifacts],
        )
    except ValueError as exc:
        raise _guard(exc)
    return {"ast": doc, "problems": problems}


@router.post(
    "/write",
    response_model=rs.WriteResponse,
    response_model_exclude_none=True,
    summary="多章节材料逐章写作并组装 Document AST（v0.6，v1.0 支持产物挂载）",
)
def write_document(req: AcademicWriteRequest, user: dict = Depends(writer_user)) -> dict:
    try:
        return academic_writer.run_write(
            req.topic,
            req.domain,
            req.document_type,
            req.sections,
            req.negative_constraints,
            [c.model_dump() for c in req.citations],
            [a.model_dump() for a in req.artifacts],
            req.writing_skill.model_dump(mode='json') if req.writing_skill else None,
            category_id=req.category_id,
            extra_library_ids=req.extra_library_ids,
        )
    except ValueError as exc:
        raise _guard(exc)


@router.post(
    "/write/stream",
    summary="流式逐章写作（SSE）：chapter_skipped / chapter_start / chapter_final / final / error（决策 42）",
)
def write_stream(req: AcademicWriteRequest, user: dict = Depends(writer_user)) -> StreamingResponse:
    # pack 校验在流开始之前完成：错误仍走统一 JSON 错误格式，不走 error 事件
    pack = _skill_pack(req.document_type, req.writing_skill.model_dump(mode='json') if req.writing_skill else None, req.topic, True)

    def events():
        request_context.set_user_id(user["id"])
        try:
            for name, payload in academic_writer.run_write_stream(
                req.topic,
                req.domain,
                req.document_type,
                req.sections,
                req.negative_constraints,
                pack,
                [c.model_dump() for c in req.citations],
                [a.model_dump() for a in req.artifacts],
                category_id=req.category_id,
                extra_library_ids=req.extra_library_ids,
            ):
                yield _sse_frame(name, payload)
        except ValueError as exc:
            yield _sse_error("bad_request", str(exc))
        except Exception:
            # 流已开始，HTTP 状态无法再改：错误以 error 事件下发，保持统一错误格式
            yield _sse_error("internal_error", "流式链路执行失败")

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache"},
    )


@router.post(
    "/artifacts/table",
    response_model=rs.TableArtifactResponse,
    summary="渲染表格：无真实数据不生成伪表（v0.7）",
)
def artifacts_table(req: TableRequest, user: dict = Depends(current_user)) -> dict:
    try:
        return artifact_engine.render_table(req.title, req.headers, req.rows)
    except ValueError as exc:
        raise _guard(exc)


@router.post(
    "/artifacts/figure",
    response_model=rs.FigureArtifactResponse,
    summary="渲染基础柱状图 SVG：完全由真实数据渲染（v0.7）",
)
def artifacts_figure(req: FigureRequest, user: dict = Depends(current_user)) -> dict:
    try:
        return artifact_engine.render_bar_figure(req.title, req.categories, req.values, req.unit)
    except ValueError as exc:
        raise _guard(exc)


@router.post(
    "/artifacts/formula",
    response_model=rs.FormulaArtifactResponse,
    summary="校验公式：变量定义完整、符号一致（v0.7）",
)
def artifacts_formula(req: FormulaRequest, user: dict = Depends(current_user)) -> dict:
    try:
        return artifact_engine.validate_formula(
            req.formula, [d.model_dump() for d in req.definitions]
        )
    except ValueError as exc:
        raise _guard(exc)


@router.post(
    "/export/markdown",
    response_model=rs.MarkdownExportResponse,
    summary="把 Document AST 导出为 Markdown（表格/图/公式内联）",
)
def export_markdown(req: MarkdownExportRequest, user: dict = Depends(current_user)) -> dict:
    try:
        markdown = document_ast.to_markdown(req.ast)
    except (KeyError, TypeError, ValueError) as exc:
        raise _guard(ValueError(f"ast 结构不完整，无法导出：{exc}"))
    return {"markdown": markdown, "filename": "logicwriter-document.md"}


@router.post(
    "/export/docx",
    response_model=rs.DocxExportResponse,
    response_model_exclude_none=True,
    summary="导出 DOCX，默认使用可编辑 Word 原生公式 OMML，来源或内容缺口仍阻止终稿",
)
def export_docx_file(req: DocxExportRequest, user: dict = Depends(current_user)) -> dict:
    try:
        return docx_export.export_docx(
            req.ast,
            mode=req.mode,
            source_mapping=req.source_mapping,
            title_text=req.title_text,
            validation_id=req.validation_id,
            formula_format=req.formula_format,
        )
    except docx_export.FormulaComplianceError as exc:
        raise HTTPException(409, detail={"code": "document_compliance_blocked", "message": str(exc), **exc.details})
    except (KeyError, TypeError, ValueError) as exc:
        raise _guard(ValueError(f"ast 结构不完整，无法导出：{exc}"))


@router.post("/corrections", response_model=rs.CorrectionLearnResponse, summary="学习并持久化本次人工修改")
def corrections(req: CorrectionRequest, user: dict = Depends(current_user)) -> dict:
    return pipeline.run_correction(req)


@router.get(
    "/corrections/recent",
    response_model=rs.RecentCorrectionsResponse,
    summary="最近持久化的纠错记录",
)
def recent_corrections(limit: int = Query(default=RECENT_CORRECTIONS_LIMIT, ge=1, le=50), user: dict = Depends(current_user)) -> dict:
    return {"items": correction_memory.recent(limit), "total": correction_memory.total()}


@router.post(
    "/diff",
    response_model=rs.DiffResponse,
    summary="词级 diff：生成稿与用户修改的逐段对比（迭代 3 反馈闭环）",
)
def diff_texts(req: DiffRequest, user: dict = Depends(current_user)) -> dict:
    return text_diff.word_diff(req.original, req.edited)


@router.post(
    "/feedback",
    response_model=rs.IssueFeedbackResponse,
    summary="记录 lint issue 的采纳/驳回事件（迭代 3 反馈闭环）",
)
def record_feedback(req: IssueFeedbackRequest, user: dict = Depends(current_user)) -> dict:
    return feedback.record_issue_decision(
        req.decision,
        req.issue.model_dump(),
        section=req.section,
        document_type=req.document_type,
        excerpt=req.excerpt,
    )


@router.get(
    "/feedback/recent",
    response_model=rs.RecentFeedbackResponse,
    summary="最近反馈事件（采纳/驳回历史）",
)
def recent_feedback(limit: int = Query(default=RECENT_FEEDBACK_LIMIT, ge=1, le=50, description="最多返回最近 5 条反馈"), user: dict = Depends(current_user)) -> dict:
    return feedback.recent_events(limit)


@router.get(
    "/profile",
    response_model=rs.ProfileResponse,
    summary="Writer Profile：从纠错记录显式化的累计写作偏好（v1.0）",
)
def profile(user: dict = Depends(current_user)) -> dict:
    return {"profile": writer_profile.build_profile()}


# exclude_none：config_hint 仅在配置不完整时出现（键缺席语义，与 /generate 一致）。
@router.get(
    "/llm/status",
    response_model=rs.LlmStatusResponse,
    response_model_exclude_none=True,
    summary="LLM 写作状态：是否启用 / 模型 / 今日用量（不返回密钥与完整地址）",
)
def llm_status(user: dict = Depends(current_user)) -> dict:
    return llm_writer.status()


@router.post(
    "/corpus/upload",
    response_model=rs.CorpusUploadResponse,
    summary="上传个人文章建立 User Corpus",
)
def corpus_upload(req: CorpusUploadRequest, user: dict = Depends(writer_user)) -> dict:
    return user_corpus.upload_articles(
        [a.model_dump() for a in req.articles], domain=req.domain
    )


@router.get("/corpus/stats", response_model=rs.CorpusStatsResponse, summary="用户语料统计")
def corpus_stats(user: dict = Depends(current_user)) -> dict:
    return user_corpus.corpus_stats()


@router.delete("/corpus", response_model=rs.CorpusClearResponse, summary="清空用户语料")
def corpus_clear(user: dict = Depends(current_user)) -> dict:
    return user_corpus.clear_corpus()
