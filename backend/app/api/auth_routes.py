"""鉴权接口：登录/登出/当前用户/改密，与管理员的用户管理。"""

import re

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from app.api.deps import SESSION_COOKIE, admin_user, current_user
from app.core import rate_limit
from app.core.config import get_settings
from app.services import auth_service

router = APIRouter(prefix="/api/v1/auth")

_USERNAME_RE = re.compile(r"^[A-Za-z0-9_\-]{2,32}$")


class Credentials(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class PasswordChange(BaseModel):
    old_password: str = Field(default="", max_length=128)
    new_password: str = Field(min_length=1, max_length=128)


class UserCreate(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)
    role: str = "member"
    daily_token_limit: int | None = None


class UserEnabled(BaseModel):
    enabled: bool


class UserQuota(BaseModel):
    daily_token_limit: int | None = None


def _error(exc: auth_service.AuthError, status: int = 400) -> HTTPException:
    return HTTPException(status, str(exc))


@router.post("/login")
def login(body: Credentials, request: Request, response: Response) -> dict:
    """登录失败限流按 用户名+来源IP 计，降低爆破效率。"""
    settings = get_settings()
    client = request.client.host if request.client else "unknown"
    key = f"auth:{body.username}:{client}"
    error = rate_limit.hit(key, settings.rate_limit_auth)
    if not error:
        detail = "尝试过于频繁，请一分钟后再试。"
        retry = rate_limit.retry_after(key)
        raise HTTPException(429, detail, headers={"Retry-After": str(retry)} if retry else None)
    try:
        user, token = auth_service.login(body.username, body.password)
    except auth_service.AuthError as exc:
        raise _error(exc, 401)
    response.set_cookie(
        SESSION_COOKIE, token,
        max_age=settings.auth_session_days * 86400,
        httponly=True, samesite="lax",
        # 本地/内网 HTTP 与 HTTPS 部署都要能用：由部署配置决定 secure，
        # 反代终止 TLS 时通过 X-Forwarded-Proto 场景统一在文档中说明。
        secure=request.url.scheme == "https",
    )
    return {"username": user["username"], "role": user["role"]}


@router.post("/logout")
def logout(request: Request, response: Response) -> dict:
    token = request.cookies.get(SESSION_COOKIE, "")
    auth_service.logout(token)
    response.delete_cookie(SESSION_COOKIE)
    return {"ok": True}


@router.get("/me")
def me(user: dict = Depends(current_user)) -> dict:
    return {key: user[key] for key in ("id", "username", "role", "daily_token_limit")}


@router.post("/change-password")
def change_password(body: PasswordChange, request: Request, user: dict = Depends(current_user)) -> dict:
    try:
        auth_service.change_password(
            user["id"], body.old_password, body.new_password,
            current_token=request.cookies.get(SESSION_COOKIE, ""),
        )
    except auth_service.AuthError as exc:
        raise _error(exc)
    return {"ok": True}


@router.post("/register")
def register(body: UserCreate, user: dict = Depends(current_user)) -> dict:
    """创建用户。内测阶段自助注册保持关闭：只有管理员登录后可以建号。"""
    if user["role"] != "admin":
        raise HTTPException(403, "仅管理员可以创建用户。")
    try:
        created = auth_service.create_user(body.username, body.password, body.role, body.daily_token_limit)
    except auth_service.AuthError as exc:
        raise _error(exc)
    return {"id": created["id"], "username": created["username"], "role": created["role"]}


@router.get("/users")
def list_users(_: dict = Depends(admin_user)) -> dict:
    from app.repositories import user_repository
    return {"items": user_repository.list_users()}


@router.post("/users/{user_id}/enabled")
def set_user_enabled(user_id: str, body: UserEnabled, _: dict = Depends(admin_user)) -> dict:
    try:
        updated = auth_service.set_enabled(user_id, body.enabled)
    except auth_service.AuthError as exc:
        raise _error(exc)
    return {"id": user_id, "enabled": bool(updated and updated["enabled"])}


@router.post("/users/{user_id}/password")
def reset_user_password(user_id: str, body: Credentials, _: dict = Depends(admin_user)) -> dict:
    try:
        auth_service.reset_password(user_id, body.password)
    except auth_service.AuthError as exc:
        raise _error(exc)
    return {"id": user_id, "reset": True}


@router.put("/users/{user_id}/quota")
def set_user_quota(user_id: str, body: UserQuota, _: dict = Depends(admin_user)) -> dict:
    try:
        updated = auth_service.set_daily_token_limit(user_id, body.daily_token_limit)
    except auth_service.AuthError as exc:
        raise _error(exc)
    return {"id": user_id, "daily_token_limit": updated["daily_token_limit"]}
