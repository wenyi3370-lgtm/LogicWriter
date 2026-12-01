"""服务层 — LLMClient：与厂商无关的模型调用层（迭代 1 壳，docs/HANDOFF.md 第 6.1 节）。

职责边界：壳只负责「能调用、能配置、能降级、能被测试」，不追求写作质量
（提示词与质量优化属于迭代 2）。约束：

- 统一走 OpenAI 兼容的 POST /chat/completions，厂商差异只在 base_url 与模型名；
- 超时、指数退避重试（仅 429 / 5xx / 网络错误）、并发上限（信号量）、每日 token 用量上限；
- 错误统一抛 LLMError（含 code），不把厂商原始响应或密钥带进异常与日志；
- 日志只记 model / latency / token 数，不记正文。
"""

import json
import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Dict, Iterator, List, Optional, Protocol

import httpx

from app.core.config import Settings

logger = logging.getLogger("logicwriter.llm")

# 厂商默认地址（2026-10 按官方文档核对：DeepSeek api-docs.deepseek.com，
# 智谱 docs.bigmodel.cn，均为 OpenAI 兼容 /chat/completions）。
# 模型 ID 不在此写死——必须由 LW_LLM_MODEL 显式配置，避免硬编码过期型号。
PROVIDER_DEFAULT_BASE_URL: Dict[str, str] = {
    "deepseek": "https://api.deepseek.com",
    "glm": "https://open.bigmodel.cn/api/paas/v4",
    "openai_compatible": "",
}

_BACKOFF_BASE_SECONDS = 0.5


class LLMError(Exception):
    """LLM 调用失败的统一异常。code 用于程序判断，message 面向用户。

    红线：异常信息与日志不得包含 API Key 或用户正文。
    """

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class LLMResult:
    """一次补全的结果。usage 为 {prompt_tokens, completion_tokens, total_tokens}。"""

    text: str
    usage: Dict[str, int] = field(default_factory=dict)
    model: str = ""
    latency_ms: int = 0
    finish_reason: str = ""


@dataclass
class LLMStreamEvent:
    """流式补全的单个事件：delta 为增量文本，done 携带最终 LLMResult。"""

    type: str  # "delta" | "done"
    text: str = ""
    result: Optional[LLMResult] = None


class LLMClient(Protocol):
    """LLM 客户端协议。测试用假客户端实现同一签名即可替换。"""

    def complete(
        self,
        messages: List[Dict[str, str]],
        *,
        max_tokens: int = 1024,
        temperature: float = 0.7,
        stream: bool = False,
    ) -> LLMResult: ...

    def stream_complete(
        self,
        messages: List[Dict[str, str]],
        *,
        max_tokens: int = 1024,
        temperature: float = 0.7,
    ) -> Iterator[LLMStreamEvent]: ...


class DailyTokenCounter:
    """全局每日 token 账目（跨用户合计）。落库按用户归属（quota.record）。

    保留给测试与状态展示用；额度检查统一走 quota.enforce。
    """

    @staticmethod
    def _today() -> str:
        return time.strftime("%Y-%m-%d")

    def used_today(self) -> int:
        from app.repositories import workspace_repository
        return workspace_repository.usage_all(self._today())

    def add(self, tokens: int, model: str = "", **metadata) -> None:
        if tokens <= 0:
            return
        from app.core import request_context
        from app.services import quota
        quota.record(request_context.current_user_id(), tokens, model, **metadata)

    def reset(self) -> None:
        """清零（测试隔离用）。"""
        from app.repositories import workspace_repository
        workspace_repository.reset_usage()


# 全局用量口径（/api/llm/status 与测试用）；限额检查见 quota.enforce
DAILY_TOKEN_USAGE = DailyTokenCounter()

_sleep = time.sleep  # 测试可替换，避免真实退避等待


class HttpxLLMClient:
    """OpenAI 兼容 HTTP 客户端。transport 参数仅供测试注入 MockTransport。"""

    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        api_key: str = "",
        timeout: float = 60.0,
        max_retries: int = 2,
        max_concurrency: int = 2,
        daily_token_limit: int = 200_000,
        transport: Optional[httpx.BaseTransport] = None,
        thinking: bool | None = None,
    ):
        if not base_url:
            raise LLMError("not_configured", "未配置 LW_LLM_BASE_URL，无法调用模型服务")
        if not model:
            raise LLMError("not_configured", "未配置 LW_LLM_MODEL，无法调用模型服务")
        self.base_url = base_url.rstrip("/")
        self._model = model
        self._api_key = api_key
        self._max_retries = max(0, max_retries)
        self._daily_token_limit = max(0, daily_token_limit)
        self._extra_payload = {} if thinking is None else {"thinking": {"type": "enabled" if thinking else "disabled"}}
        self._semaphore = threading.Semaphore(max(1, max_concurrency))
        self._http = httpx.Client(
            base_url=self.base_url,
            timeout=timeout,
            transport=transport,
        )

    def complete(
        self,
        messages: List[Dict[str, str]],
        *,
        max_tokens: int = 1024,
        temperature: float = 0.7,
        stream: bool = False,
    ) -> LLMResult:
        from app.core import request_context
        from app.services import preference_settings, privacy, quota
        if preference_settings.settings()["redact_pii"]:
            messages = privacy.redact_messages(messages)
        # 两道额度：按用户（数据库累计，重启不清零）→ 全局兜底
        uid = request_context.current_user_id()
        quota.enforce(uid, global_limit=self._daily_token_limit)
        started = time.perf_counter()
        if stream:
            result = self._complete_stream(messages, max_tokens=max_tokens, temperature=temperature)
        else:
            result = self._complete_plain(messages, max_tokens=max_tokens, temperature=temperature)
        result.latency_ms = int((time.perf_counter() - started) * 1000)
        if not result.model:
            result.model = self._model
        quota.record(uid, int(result.usage.get("total_tokens", 0)), result.model,
                     prompt_tokens=int(result.usage.get("prompt_tokens", 0)),
                     completion_tokens=int(result.usage.get("completion_tokens", 0)), latency_ms=result.latency_ms)
        logger.info(
            "llm_complete",
            extra={
                "event": "llm_complete",
                "model": result.model,
                "stream": stream,
                "latency_ms": result.latency_ms,
                "prompt_tokens": result.usage.get("prompt_tokens", 0),
                "completion_tokens": result.usage.get("completion_tokens", 0),
            },
        )
        return result

    def close(self) -> None:
        self._http.close()

    # ---- 内部 ----

    def _headers(self) -> Dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        return headers

    def _handle_status(self, status_code: int) -> Optional[LLMError]:
        """把 HTTP 状态码归类：200 → None；可重试 → 返回 LLMError；其余 → 直接抛。"""
        if status_code in (401, 403):
            raise LLMError("auth_failed", "模型服务鉴权失败，请检查 LW_LLM_API_KEY")
        if status_code == 429:
            return LLMError("rate_limited", "模型服务限流（HTTP 429）")
        if status_code >= 500:
            return LLMError("bad_response", f"模型服务错误（HTTP {status_code}）")
        raise LLMError("bad_response", f"模型服务返回异常状态（HTTP {status_code}）")

    def _retry_sleep(self, attempt: int) -> None:
        _sleep(_BACKOFF_BASE_SECONDS * (2 ** attempt))

    def _complete_plain(
        self, messages: List[Dict[str, str]], *, max_tokens: int, temperature: float
    ) -> LLMResult:
        payload = {
            **self._extra_payload,
            "model": self._model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "stream": False,
        }
        last: Optional[LLMError] = None
        for attempt in range(self._max_retries + 1):
            try:
                with self._semaphore:
                    resp = self._http.post(
                        "/chat/completions", json=payload, headers=self._headers()
                    )
            except httpx.TimeoutException as exc:
                last = LLMError("timeout", "模型服务超时")
                logger.warning("llm_error", extra={"event": "llm_error", "code": "timeout", "attempt": attempt})
                if attempt < self._max_retries:
                    self._retry_sleep(attempt)
                    continue
                raise last from exc
            except httpx.HTTPError as exc:
                last = LLMError("network_error", "连接模型服务失败")
                logger.warning("llm_error", extra={"event": "llm_error", "code": "network_error", "attempt": attempt})
                if attempt < self._max_retries:
                    self._retry_sleep(attempt)
                    continue
                raise last from exc
            if resp.status_code == 200:
                return self._parse_plain_response(resp)
            error = self._handle_status(resp.status_code)
            last = error
            logger.warning(
                "llm_error",
                extra={"event": "llm_error", "code": error.code, "status": resp.status_code, "attempt": attempt},
            )
            if attempt < self._max_retries:
                self._retry_sleep(attempt)
        assert last is not None
        raise last

    def _parse_plain_response(self, resp: httpx.Response) -> LLMResult:
        try:
            data = resp.json()
            choice = data["choices"][0]
            text = choice["message"]["content"] or ""
            finish_reason = choice.get("finish_reason") or ""
            usage = _clean_usage(data.get("usage"))
            model = data.get("model") or ""
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise LLMError("bad_response", "模型服务返回了无法解析的响应") from exc
        return LLMResult(text=text, usage=usage, model=model, finish_reason=finish_reason)

    def _complete_stream(
        self, messages: List[Dict[str, str]], *, max_tokens: int, temperature: float
    ) -> LLMResult:
        payload = {
            **self._extra_payload,
            "model": self._model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "stream": True,
            # OpenAI 兼容服务在 stream 模式默认不计 usage；显式要求以便累计用量
            "stream_options": {"include_usage": True},
        }
        last: Optional[LLMError] = None
        for attempt in range(self._max_retries + 1):
            try:
                with self._semaphore, self._http.stream(
                    "POST", "/chat/completions", json=payload, headers=self._headers()
                ) as resp:
                    if resp.status_code == 200:
                        # 聚合整个流；逐段交给调用方用 stream_complete（迭代 2）
                        return self._parse_sse_lines(list(resp.iter_lines()))
                    error = self._handle_status(resp.status_code)
                    last = error
                    logger.warning(
                "llm_error",
                extra={"event": "llm_error", "code": error.code, "status": resp.status_code, "attempt": attempt},
            )
            except httpx.TimeoutException:
                last = LLMError("timeout", "模型服务超时")
                logger.warning("llm_error", extra={"event": "llm_error", "code": "timeout", "attempt": attempt})
            except httpx.HTTPError:
                last = LLMError("network_error", "连接模型服务失败")
                logger.warning("llm_error", extra={"event": "llm_error", "code": "network_error", "attempt": attempt})
            if attempt < self._max_retries:
                self._retry_sleep(attempt)
        assert last is not None
        raise last

    def stream_complete(
        self,
        messages: List[Dict[str, str]],
        *,
        max_tokens: int = 1024,
        temperature: float = 0.7,
    ) -> Iterator[LLMStreamEvent]:
        """流式补全：逐段产出 delta 事件，结束时产出 done（含 usage 与全文）。

        重试只覆盖首个 delta 之前的连接/状态错误——分片一旦开始下发就无法
        重放，流中错误直接抛 LLMError，由调用方按降级契约处理（模板回退）。
        """
        from app.core import request_context
        from app.services import preference_settings, privacy, quota
        if preference_settings.settings()["redact_pii"]:
            messages = privacy.redact_messages(messages)
        # 两道额度：按用户（数据库累计，重启不清零）→ 全局兜底
        uid = request_context.current_user_id()
        quota.enforce(uid, global_limit=self._daily_token_limit)
        started = time.perf_counter()
        payload = {
            **self._extra_payload,
            "model": self._model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        last: Optional[LLMError] = None
        for attempt in range(self._max_retries + 1):
            chunks: List[str] = []
            usage: Dict[str, int] = {}
            finish_reason = ""
            yielded = False
            try:
                with self._semaphore, self._http.stream(
                    "POST", "/chat/completions", json=payload, headers=self._headers()
                ) as resp:
                    if resp.status_code != 200:
                        error = self._handle_status(resp.status_code)
                        last = error
                        logger.warning(
                            "llm_error",
                            extra={"event": "llm_error", "code": error.code, "status": resp.status_code, "attempt": attempt},
                        )
                        if attempt < self._max_retries:
                            self._retry_sleep(attempt)
                            continue
                        raise last
                    for line in resp.iter_lines():
                        if not line.startswith("data:"):
                            continue
                        data_body = line[len("data:"):].strip()
                        if data_body == "[DONE]":
                            break
                        if not data_body:
                            continue
                        try:
                            obj = json.loads(data_body)
                        except ValueError:
                            continue
                        choices = obj.get("choices") or []
                        if choices:
                            delta = (choices[0].get("delta") or {}).get("content") or ""
                            if delta:
                                chunks.append(delta)
                                yielded = True
                                yield LLMStreamEvent(type="delta", text=delta)
                            if choices[0].get("finish_reason"):
                                finish_reason = choices[0]["finish_reason"]
                        if obj.get("usage"):
                            usage = _clean_usage(obj["usage"])
                result = LLMResult(
                    text="".join(chunks),
                    usage=usage,
                    finish_reason=finish_reason,
                    latency_ms=int((time.perf_counter() - started) * 1000),
                )
                if not result.model:
                    result.model = self._model
                quota.record(uid, int(result.usage.get("total_tokens", 0)), result.model,
                             prompt_tokens=int(result.usage.get("prompt_tokens", 0)),
                             completion_tokens=int(result.usage.get("completion_tokens", 0)), latency_ms=result.latency_ms)
                logger.info(
                    "llm_complete",
                    extra={
                        "event": "llm_complete",
                        "model": result.model,
                        "stream": True,
                        "latency_ms": result.latency_ms,
                        "prompt_tokens": result.usage.get("prompt_tokens", 0),
                        "completion_tokens": result.usage.get("completion_tokens", 0),
                    },
                )
                yield LLMStreamEvent(type="done", result=result)
                return
            except httpx.TimeoutException:
                last = LLMError("timeout", "模型服务超时")
                logger.warning("llm_error", extra={"event": "llm_error", "code": "timeout", "attempt": attempt})
            except httpx.HTTPError:
                last = LLMError("network_error", "连接模型服务失败")
                logger.warning("llm_error", extra={"event": "llm_error", "code": "network_error", "attempt": attempt})
            if yielded or attempt >= self._max_retries:
                raise last
            self._retry_sleep(attempt)
        assert last is not None  # 循环内所有路径要么产出 done 返回，要么已抛出

    @staticmethod
    def _parse_sse_lines(lines: List[str]) -> LLMResult:
        chunks: List[str] = []
        usage: Dict[str, int] = {}
        finish_reason = ""
        for line in lines:
            if not line.startswith("data:"):
                continue
            data_body = line[len("data:"):].strip()
            if data_body == "[DONE]":
                break
            if not data_body:
                continue
            try:
                obj = json.loads(data_body)
            except ValueError:
                continue
            choices = obj.get("choices") or []
            if choices:
                delta = (choices[0].get("delta") or {}).get("content") or ""
                if delta:
                    chunks.append(delta)
                if choices[0].get("finish_reason"):
                    finish_reason = choices[0]["finish_reason"]
            if obj.get("usage"):
                usage = _clean_usage(obj["usage"])
        return LLMResult(text="".join(chunks), usage=usage, finish_reason=finish_reason)


def _clean_usage(raw: Any) -> Dict[str, int]:
    if not isinstance(raw, dict):
        return {}
    return {k: int(v) for k, v in raw.items() if isinstance(v, (int, float))}


def build_client(settings: Settings, transport: Optional[httpx.BaseTransport] = None) -> LLMClient:
    """按配置构建客户端。base_url 缺省时按 provider 取默认地址。"""
    base_url = settings.llm_base_url or PROVIDER_DEFAULT_BASE_URL.get(settings.llm_provider, "")
    return HttpxLLMClient(
        base_url=base_url,
        model=settings.llm_model,
        api_key=settings.llm_api_key.get_secret_value(),
        timeout=settings.llm_timeout,
        max_retries=settings.llm_max_retries,
        max_concurrency=settings.llm_max_concurrency,
        daily_token_limit=settings.llm_daily_token_limit,
        transport=transport,
        thinking=settings.llm_thinking if settings.llm_thinking is not None else (False if settings.llm_provider == "deepseek" else None),
    )


def resolve_base_url(settings: Settings) -> str:
    """解析实际使用的 base_url；无法解析返回空串（配置不完整）。"""
    return settings.llm_base_url or PROVIDER_DEFAULT_BASE_URL.get(settings.llm_provider, "")
