"""HTTP 依赖：会话解析、角色校验与请求限流。

所有需要登录的路由通过 Depends(current_user) 进入；写作/生成类路由用
Depends(writer_user) 叠加更严格的写桶限流；管理接口用 Depends(admin_user)。
依赖里同时把用户写入请求上下文，后续服务层据此隔离数据。
"""

from fastapi import Depends, HTTPException, Request

from app.core import rate_limit, request_context
from app.core.config import get_settings
from app.services import auth_service

SESSION_COOKIE = "lw_session"


def _rate_limited(key: str, limit: int) -> HTTPException | None:
    if rate_limit.hit(key, limit):
        return None
    retry = rate_limit.retry_after(key)
    return HTTPException(429, "请求过于频繁，请稍后再试。", headers={"Retry-After": str(retry)} if retry else None)


async def current_user(request: Request) -> dict:
    """解析会话 Cookie；未登录返回统一 401。命中即写入请求上下文。"""
    token = request.cookies.get(SESSION_COOKIE, "")
    user = auth_service.user_for_session(token)
    if not user:
        raise HTTPException(401, "请先登录后再使用 LogicWriter。")
    error = _rate_limited(f"api:{user['id']}", get_settings().rate_limit_api)
    if error:
        raise error
    request_context.set_user_id(user["id"])
    return user


async def writer_user(user: dict = Depends(current_user)) -> dict:
    """写作/生成类接口：在普通限流之上叠加更严格的写桶。"""
    error = _rate_limited(f"write:{user['id']}", get_settings().rate_limit_write)
    if error:
        raise error
    return user


async def admin_user(user: dict = Depends(current_user)) -> dict:
    if user["role"] != "admin":
        raise HTTPException(403, "该操作需要管理员权限。")
    return user
