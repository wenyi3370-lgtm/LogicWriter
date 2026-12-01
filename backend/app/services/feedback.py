"""反馈事件（迭代 3 反馈闭环）：lint issue 逐条采纳/驳回的落库与查询。

feedback_events 表在迭代 1 只建了表与仓储，本模块是第一个生产方。
采纳/驳回只记录判断、不改文本：lint 的 start/end 基于 draft，而 final_text
是 reviser 机械改写后的文本，按偏移自动改稿会错位——自动应用属编辑器
内联批注项。payload 附带前端从 draft 截取的 excerpt，供将来偏移漂移时
重新锚定。
"""

from typing import Any, Dict, Optional

from app.core import request_context
from app.core.config import RECENT_FEEDBACK_LIMIT
from app.repositories import feedback_repository

_DECISION_EVENT = {"accept": "issue_accepted", "reject": "issue_rejected"}


def record_issue_decision(
    decision: str,
    issue: Dict[str, Any],
    section: str = "",
    document_type: str = "",
    excerpt: Optional[str] = None,
) -> Dict[str, Any]:
    """记录一次采纳/驳回判断，返回落库回执。payload 剔除 None 键。"""
    event_type = _DECISION_EVENT[decision]
    payload: Dict[str, Any] = {
        "rule_id": issue["rule_id"],
        "type": issue["type"],
        "level": issue.get("level", "warning"),
        "message": issue.get("message", ""),
        "start": issue.get("start"),
        "end": issue.get("end"),
        "suggestion": issue.get("suggestion"),
        "excerpt": excerpt,
    }
    payload = {key: value for key, value in payload.items() if value is not None}
    event_id = feedback_repository.add_event(
        event_type, section=section, document_type=document_type, payload=payload,
        user_id=request_context.require_user_id(),
    )
    return {
        "saved": True,
        "id": event_id,
        "event_type": event_type,
        "total_events": feedback_repository.count_events(request_context.current_user_id()),
    }


def recent_events(limit: int) -> Dict[str, Any]:
    """当前用户最近事件与总数，payload 已由仓储反序列化为对象。"""
    user_id = request_context.require_user_id()
    return {
        "items": feedback_repository.recent_events(min(limit, RECENT_FEEDBACK_LIMIT), user_id),
        "total": feedback_repository.count_events(user_id),
    }
