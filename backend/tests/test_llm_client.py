"""LLMClient 单元测试：全部用 httpx.MockTransport，不访问真实服务、不依赖真实密钥。"""

import json
import logging

import httpx
import pytest
from pydantic import SecretStr

from app.core.config import Settings
from app.services import llm_client
from app.services.llm_client import DAILY_TOKEN_USAGE, HttpxLLMClient, LLMError

KEY = "sk-test-secret-key"


@pytest.fixture(autouse=True)
def _reset_usage():
    DAILY_TOKEN_USAGE.reset()
    yield
    DAILY_TOKEN_USAGE.reset()


def make_client(handler, **overrides) -> HttpxLLMClient:
    options = dict(
        base_url=overrides.pop("base_url", "https://llm.example.com/v1"),
        model=overrides.pop("model", "test-model"),
        api_key=overrides.pop("api_key", KEY),
        timeout=5.0,
        max_retries=overrides.pop("max_retries", 1),
        max_concurrency=2,
        daily_token_limit=overrides.pop("daily_token_limit", 1_000_000),
        transport=httpx.MockTransport(handler),
    )
    options.update(overrides)
    return HttpxLLMClient(**options)


def chat_response(text="生成的句子。", usage=None, model="test-model") -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "model": model,
            "choices": [{"message": {"content": text}, "finish_reason": "stop"}],
            "usage": usage or {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        },
    )


def test_complete_parses_openai_style_response():
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["auth"] = request.headers.get("Authorization")
        captured["payload"] = json.loads(request.content)
        return chat_response(text="你好，世界。")

    client = make_client(handler)
    result = client.complete([{"role": "user", "content": "写一句"}])

    assert result.text == "你好，世界。"
    assert result.usage == {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}
    assert result.model == "test-model"
    assert result.finish_reason == "stop"
    assert result.latency_ms >= 0
    assert captured["auth"] == f"Bearer {KEY}"
    assert captured["payload"]["model"] == "test-model"
    assert captured["payload"]["stream"] is False


def test_retries_on_429_then_succeeds(monkeypatch):
    calls = {"n": 0}
    sleeps: list = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, json={"error": "rate limited"})
        return chat_response()

    monkeypatch.setattr(llm_client, "_sleep", lambda s: sleeps.append(s))
    client = make_client(handler, max_retries=2)

    result = client.complete([{"role": "user", "content": "写一句"}])

    assert result.text == "生成的句子。"
    assert calls["n"] == 2
    assert sleeps, "429 后应有退避等待"


def test_auth_failure_raises_without_retry():
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(401, json={"error": "bad key"})

    client = make_client(handler, max_retries=3)
    with pytest.raises(LLMError) as exc_info:
        client.complete([{"role": "user", "content": "写一句"}])

    assert exc_info.value.code == "auth_failed"
    assert calls["n"] == 1, "鉴权失败不应重试"


def test_timeout_retries_then_raises():
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        raise httpx.ReadTimeout("timed out")

    client = make_client(handler, max_retries=2)
    with pytest.raises(LLMError) as exc_info:
        client.complete([{"role": "user", "content": "写一句"}])

    assert exc_info.value.code == "timeout"
    assert calls["n"] == 3, "max_retries=2 应共尝试 3 次"


def test_5xx_exhausts_retries_and_raises_bad_response():
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(502, json={"error": "upstream"})

    client = make_client(handler, max_retries=1)
    with pytest.raises(LLMError) as exc_info:
        client.complete([{"role": "user", "content": "写一句"}])

    assert exc_info.value.code == "bad_response"
    assert calls["n"] == 2


def test_unparseable_body_raises_bad_response():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"this is not json")

    client = make_client(handler, max_retries=0)
    with pytest.raises(LLMError) as exc_info:
        client.complete([{"role": "user", "content": "写一句"}])

    assert exc_info.value.code == "bad_response"


def test_daily_quota_blocks_before_request():
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return chat_response(usage={"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15})

    client = make_client(handler, daily_token_limit=15)
    client.complete([{"role": "user", "content": "第一次"}])

    with pytest.raises(LLMError) as exc_info:
        client.complete([{"role": "user", "content": "第二次"}])

    assert exc_info.value.code == "quota_exceeded"
    assert calls["n"] == 1, "超限后不应再发请求"


def test_api_key_never_leaks_into_error_or_logs(caplog):
    def handler(request: httpx.Request) -> httpx.Response:
        # 厂商原始响应里故意带回密钥形状的内容，异常与日志也必须过滤掉
        return httpx.Response(500, json={"error": f"invalid key {KEY}"})

    client = make_client(handler, max_retries=0)
    with caplog.at_level(logging.DEBUG, logger="logicwriter.llm"):
        with pytest.raises(LLMError) as exc_info:
            client.complete([{"role": "user", "content": "写一句"}])

    assert exc_info.value.code == "bad_response"
    assert KEY not in str(exc_info.value)
    assert KEY not in caplog.text


def test_stream_assembles_text_and_usage():
    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        assert payload["stream"] is True
        sse = (
            'data: {"choices":[{"delta":{"content":"你好"}}]}\n\n'
            'data: {"choices":[{"delta":{"content":"，世界"}}]}\n\n'
            'data: {"choices":[{"delta":{},"finish_reason":"stop"}],'
            '"usage":{"prompt_tokens":7,"completion_tokens":3,"total_tokens":10}}\n\n'
            "data: [DONE]\n\n"
        ).encode("utf-8")
        return httpx.Response(200, content=sse, headers={"Content-Type": "text/event-stream"})

    client = make_client(handler)
    result = client.complete([{"role": "user", "content": "写一句"}], stream=True)

    assert result.text == "你好，世界"
    assert result.usage == {"prompt_tokens": 7, "completion_tokens": 3, "total_tokens": 10}
    assert result.finish_reason == "stop"


def test_build_client_resolves_provider_default_base_url():
    deepseek = Settings(
        llm_enabled=True, llm_provider="deepseek", llm_model="deepseek-chat",
        llm_base_url="", llm_api_key=SecretStr("k"),
    )
    assert llm_client.build_client(deepseek).base_url == "https://api.deepseek.com"

    glm = Settings(
        llm_enabled=True, llm_provider="glm", llm_model="glm-4.6",
        llm_base_url="", llm_api_key=SecretStr("k"),
    )
    assert llm_client.build_client(glm).base_url == "https://open.bigmodel.cn/api/paas/v4"

    explicit = Settings(
        llm_enabled=True, llm_provider="openai_compatible", llm_model="m",
        llm_base_url="https://mine.example.com/v2/", llm_api_key=SecretStr("k"),
    )
    assert llm_client.build_client(explicit).base_url == "https://mine.example.com/v2"


def test_build_client_requires_base_url_for_unknown_provider():
    settings = Settings(
        llm_enabled=True, llm_provider="no_such_provider", llm_model="m",
        llm_base_url="", llm_api_key=SecretStr("k"),
    )
    with pytest.raises(LLMError) as exc_info:
        llm_client.build_client(settings)
    assert exc_info.value.code == "not_configured"


def test_build_client_requires_model():
    settings = Settings(
        llm_enabled=True, llm_provider="deepseek", llm_model="",
        llm_base_url="", llm_api_key=SecretStr("k"),
    )
    with pytest.raises(LLMError) as exc_info:
        llm_client.build_client(settings)
    assert exc_info.value.code == "not_configured"
