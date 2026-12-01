"""请求级用户上下文（contextvars）——多用户数据隔离的传播机制。

API 依赖在解析会话后写入 user_id；同步路由与服务的整个调用链（含线程池
中执行的同步端点）读取同一值；后台任务线程在开始时显式写入任务归属用户。
仓储层通过 current_user_id() 取默认归属，避免逐层传参漏传；边界代码
（启动迁移、备份恢复、系统任务）可显式指定 user_id 或声明 all_users。
"""

from contextvars import ContextVar, Token

_user_id: ContextVar[str] = ContextVar("lw_user_id", default="")


class MissingUserContext(RuntimeError):
    """仓储在无用户上下文时被调用。

    这是编程错误而非运行状态：所有触达用户数据的代码路径都必须处于
    请求上下文、任务上下文，或显式声明系统级访问。
    """


def current_user_id() -> str:
    return _user_id.get()


def require_user_id() -> str:
    uid = _user_id.get()
    if not uid:
        raise MissingUserContext("调用缺少用户上下文：请先登录或在任务线程中设置归属用户")
    return uid


def set_user_id(uid: str) -> Token:
    return _user_id.set(uid)


def reset(token: Token) -> None:
    _user_id.reset(token)
