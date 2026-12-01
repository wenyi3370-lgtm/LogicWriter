"""集中管理路径与运行参数。所有层都从这里取配置，不允许硬编码路径。"""

from functools import lru_cache
from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

# backend/app/core/config.py -> backend/app/core -> backend/app -> backend
BACKEND_DIR = Path(__file__).resolve().parents[2]
PROJECT_ROOT = BACKEND_DIR.parent

DATA_DIR = BACKEND_DIR / "data"
CORPUS_FILE = DATA_DIR / "corpus.json"
DB_FILE = DATA_DIR / "logicwriter.db"

FRONTEND_DIR = PROJECT_ROOT / "frontend"
STATIC_DIR = FRONTEND_DIR / "static"
INDEX_HTML = FRONTEND_DIR / "index.html"

APP_TITLE = "LogicWriter"
APP_VERSION = "1.0.0"

# 语料检索默认返回条数
RETRIEVE_TOP_K = 6

# Correction Memory 最近记录默认返回条数
RECENT_CORRECTIONS_LIMIT = 10

# 反馈事件最近记录默认返回条数（前端「最近反馈」展示口径）
RECENT_FEEDBACK_LIMIT = 5


class Settings(BaseSettings):
    """运行配置。环境变量前缀 LW_，本机可用 backend/.env（不入 git）。

    LLM 密钥只来自环境变量（或 .env），不入库、不写日志、不回显到前端。
    """

    model_config = SettingsConfigDict(
        env_prefix="LW_",
        env_file=BACKEND_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # ---- LLM 壳（迭代 1，docs/HANDOFF.md 第 6.1 节）----
    llm_enabled: bool = False
    llm_provider: str = "openai_compatible"  # deepseek / glm / openai_compatible
    llm_base_url: str = ""                   # 留空时按 provider 取默认地址
    llm_model: str = ""                      # 必填（启用时），以厂商官方文档为准
    llm_api_key: SecretStr = SecretStr("")
    llm_timeout: float = 60.0                # 单次请求超时（秒）
    llm_max_retries: int = 2                 # 429/5xx/网络错误的指数退避重试次数
    llm_max_tokens: int = 2000               # 单次生成的输出 token 上限
    llm_max_concurrency: int = 2             # 并发请求上限（信号量）
    llm_daily_token_limit: int = 200_000     # 每日 token 用量上限（超限拒绝）
    llm_max_repair_rounds: int = 2           # 违规反馈重写的最大轮数（0 = 不修复）
    llm_thinking: bool | None = None        # DeepSeek 默认关闭思考模式，避免短写作耗尽输出预算

    # ---- 多用户内测（鉴权 / 隔离 / 每用户限额，见 docs/BETA_MULTIUSER.md）----

    # 会话有效期（天）。Cookie 为 HttpOnly，库里只存令牌指纹。
    auth_session_days: int = 14
    # 首次启动创建的管理员用户名；密码来自 LW_BOOTSTRAP_ADMIN_PASSWORD，
    # 留空则随机生成并写入 backend/data/bootstrap_admin.txt（只写一次）。
    bootstrap_admin_username: str = "admin"
    bootstrap_admin_password: str = ""
    # 用户管理：内测阶段自助注册保持关闭，账号由管理员登录后在界面创建。
    # 每用户每日 LLM token 额度（users.daily_token_limit 非空时按用户覆盖）。
    # 0 表示该用户不限额；全局兜底仍是 llm_daily_token_limit。
    user_daily_token_limit: int = 50_000
    # 每用户每分钟请求数：普通接口 / 写作生成类 / 登录尝试（0 = 不限）。
    # api 桶覆盖页面加载（一次加载约 15 个请求）与任务轮询（生成期间
    # 每 0.4 秒一次）；默认值按正常前端节奏留足余量，仅拦截脚本滥用。
    # 写作桶覆盖生成、任务创建与文档解析，默认同样按交互式使用留余量。
    rate_limit_api: int = 600
    rate_limit_write: int = 30
    rate_limit_auth: int = 10
    # 费用估算单价（每百万 token，计价口径由配置者决定）。0 = 不估算。
    price_prompt_per_mtoken: float = 0.0
    price_completion_per_mtoken: float = 0.0


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """进程内缓存的配置入口。测试可通过 cache_clear() + 环境变量覆盖。"""
    return Settings()
