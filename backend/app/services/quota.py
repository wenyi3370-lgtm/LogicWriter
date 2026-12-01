"""每用户 LLM 生成额度与费用核算。

层级：每用户每日 token 额度（users.daily_token_limit 可覆盖全局默认，0 =
不限额）→ 全局每日兜底额度（llm_daily_token_limit）。两道都在调用前检查、
以数据库累计为准（重启不清零）。费用为按配置单价的估算值，不是账单。
"""

import time

from app.core import request_context
from app.core.config import get_settings
from app.repositories import user_repository, workspace_repository
from app.services.llm_client import LLMError


def _today() -> str:
    return time.strftime("%Y-%m-%d")


def limit_for_user(user: dict | None) -> int:
    """用户有效额度：用户覆盖值优先，否则全局默认。负数视为 0（不限）。"""
    settings = get_settings()
    if user and user.get("daily_token_limit") is not None:
        return max(0, int(user["daily_token_limit"]))
    return max(0, int(settings.user_daily_token_limit))


def check_llm_quota(user_id: str) -> dict:
    """调用前检查当前用户额度；超限抛 LLMError(quota_exceeded)。"""
    user = user_repository.by_id(user_id) if user_id else None
    limit = limit_for_user(user)
    used = 0
    if user_id:
        used = workspace_repository.usage(_today(), user_id)
    if 0 < limit <= used:
        raise LLMError(
            "quota_exceeded",
            "已达今日生成额度，模型调用被拒绝；额度明天重置，可联系管理员调整。",
        )
    return {"limit": limit, "used": used}


def check_global_quota() -> dict:
    """全局兜底额度（全体用户合计），保护 API 预算。"""
    settings = get_settings()
    limit = max(0, int(settings.llm_daily_token_limit))
    used = workspace_repository.usage_all(_today())
    if 0 < limit <= used:
        raise LLMError(
            "quota_exceeded",
            "服务端已达今日总用量上限，模型调用被拒绝；明天重置。",
        )
    return {"limit": limit, "used": used}


def enforce(user_id: str, global_limit: int = 0) -> None:
    """模型调用前的统一入口：先按用户，再按全局兜底。"""
    check_llm_quota(user_id)
    settings = get_settings()
    limit = global_limit if global_limit and global_limit > 0 else max(0, int(settings.llm_daily_token_limit))
    used = workspace_repository.usage_all(_today())
    if 0 < limit <= used:
        raise LLMError(
            "quota_exceeded",
            "服务端已达今日总用量上限，模型调用被拒绝；明天重置。",
        )


def record(user_id: str, total_tokens: int, model: str = "", prompt_tokens: int = 0,
           completion_tokens: int = 0, latency_ms: int = 0) -> None:
    """按用户归属记录一次用量；无用户上下文的调用拒绝落库（不产生无主账目）。"""
    if total_tokens <= 0:
        return
    uid = user_id or request_context.require_user_id()
    workspace_repository.add_usage(
        _today(), int(total_tokens), model,
        prompt_tokens=int(prompt_tokens), completion_tokens=int(completion_tokens),
        latency_ms=int(latency_ms), user_id=uid,
    )


def estimate_cost(prompt_tokens: int, completion_tokens: int) -> float:
    settings = get_settings()
    return round(
        prompt_tokens / 1_000_000 * settings.price_prompt_per_mtoken
        + completion_tokens / 1_000_000 * settings.price_completion_per_mtoken,
        6,
    )


def usage_overview(user_id: str) -> dict:
    """当前用户的用量概览：近 60 天按日/模型汇总 + 今日额度 + 今日费用估算。"""
    settings = get_settings()
    user = user_repository.by_id(user_id)
    rows = workspace_repository.usage_summary(user_id=user_id)
    today = _today()
    today_prompt = sum(r["prompt_tokens"] for r in rows if r["day"] == today)
    today_completion = sum(r["completion_tokens"] for r in rows if r["day"] == today)
    items = [
        {**r, "estimated_cost": estimate_cost(r["prompt_tokens"], r["completion_tokens"])}
        for r in rows
    ]
    return {
        "items": items,
        "today": {
            "day": today,
            "used": workspace_repository.usage(today, user_id),
            "limit": limit_for_user(user),
            "estimated_cost": estimate_cost(today_prompt, today_completion),
            "price_configured": bool(settings.price_prompt_per_mtoken or settings.price_completion_per_mtoken),
        },
    }
