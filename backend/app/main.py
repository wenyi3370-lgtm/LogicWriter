"""应用入口：组装 FastAPI 应用，注册静态资源与路由。"""

import json
import logging

from fastapi import FastAPI, HTTPException
from fastapi.exceptions import RequestValidationError, ResponseValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api import router
from app.api.auth_routes import router as auth_router
from app.api.kb_routes import router as kb_router
from app.api.research_routes import router as research_router
from app.api.workspace_routes import router as workspace_router
from app.core.config import APP_TITLE, APP_VERSION, INDEX_HTML, STATIC_DIR
from app.core.logging_setup import setup_logging
from app.core.single_instance import SingleInstanceLock
from app.repositories.db import init_db

# 结构化日志：logicwriter 命名空间输出单行 JSON（不记正文与密钥）
setup_logging()
logger = logging.getLogger("logicwriter.api")

# v0.2：启动时确保 SQLite 表存在（Correction Memory + User Corpus）
init_db()

app = FastAPI(title=f"{APP_TITLE} API", version=APP_VERSION)

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
app.include_router(router)
app.include_router(workspace_router)
app.include_router(auth_router)
app.include_router(kb_router)
app.include_router(research_router)

# 单实例锁：限流/任务/模型并发都是进程内存态，禁止同一数据库双进程。
# 锁目录在启动时按当前数据库解析——临时库（测试/浏览器验收）不与真实库互斥。
_instance_lock = SingleInstanceLock()


@app.on_event("startup")
def acquire_instance_lock():
    from app.repositories import db

    _instance_lock.acquire(db.DB_FILE.parent)


@app.on_event("shutdown")
def release_instance_lock():
    _instance_lock.release()


@app.on_event("startup")
def prepare_workspace():
    from app.repositories.backup_repository import automatic_backup
    from app.services import auth_service
    from app.services.tasks import recover_interruptions

    automatic_backup()
    # 先做归属迁移（存量数据认领到管理员），再恢复中断任务——任务恢复
    # 需要按归属用户写回状态。幂等；单用户旧库升级与旧备份恢复同路径。
    auth_service.ensure_bootstrap()
    # 第一部分改造：官方文体/细分类/分层规则与提示词版本种子（幂等，不覆盖）
    from app.services import catalog_seed, prompt_versions

    catalog_seed.ensure_official_catalog()
    prompt_versions.seed_official_prompts()
    recover_interruptions()
    from app.services.research import recover_interrupted
    recover_interrupted()

# 统一错误格式：所有错误返回 {"error": {"code", "message", "details?"}}。
# 校验详情只保留 loc/msg/type，不带 input_value——既不回显用户内容，
# 也避免非有限浮点（NaN）进入响应体导致序列化失败（BE-01 的教训）。
_ERROR_CODE_BY_STATUS = {
    400: "bad_request",
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    422: "validation_error",
    429: "rate_limited",
    500: "internal_error",
}


@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(request, exc: StarletteHTTPException):
    # 结构化 detail（含 code，如 kb_gap 缺口报告）原样透传，保持统一错误格式
    if isinstance(exc.detail, dict) and "code" in exc.detail:
        return JSONResponse(status_code=exc.status_code, content={"error": exc.detail})
    code = _ERROR_CODE_BY_STATUS.get(exc.status_code, "http_error")
    message = exc.detail if isinstance(exc.detail, str) else json.dumps(exc.detail, ensure_ascii=False)
    return JSONResponse(
        status_code=exc.status_code,
        content={"error": {"code": code, "message": message}},
    )


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request, exc: RequestValidationError):
    details = [
        {"loc": list(err.get("loc", [])), "msg": err.get("msg", ""), "type": err.get("type", "")}
        for err in exc.errors()
    ]
    return JSONResponse(
        status_code=422,
        content={
            "error": {
                "code": "validation_error",
                "message": "请求参数不合法",
                "details": details,
            }
        },
    )


@app.exception_handler(ResponseValidationError)
async def response_validation_exception_handler(request, exc: ResponseValidationError):
    """响应契约被内部破坏时的兜底：仍返回统一错误格式，不留裸 500 纯文本。

    只记元数据（路径与错误条数），不把响应内容写进日志。
    """
    logger.error(
        "response_model 校验失败",
        extra={"event": "response_validation_failed", "path": request.url.path, "errors": len(exc.errors())},
    )
    return JSONResponse(
        status_code=500,
        content={"error": {"code": "response_invalid", "message": "内部响应结构与契约不符"}},
    )


@app.get("/", include_in_schema=False)
def home() -> FileResponse:
    """返回单页前端。"""
    if not INDEX_HTML.exists():
        raise HTTPException(status_code=500, detail=f"前端文件缺失：{INDEX_HTML}")
    return FileResponse(str(INDEX_HTML))


@app.get("/api/health", summary="健康检查")
def health() -> dict:
    return {"ok": True, "version": APP_VERSION}
