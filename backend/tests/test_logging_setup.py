"""结构化日志：JSON 输出、extra 平铺、正文与密钥不落日志。"""

import httpx
import pytest

from app.core.logging_setup import JsonFormatter
from app.services import llm_writer
from app.services.llm_client import DAILY_TOKEN_USAGE, HttpxLLMClient

KEY = "sk-logging-secret"


def make_record(level, msg, extra=None):
    import logging

    logger = logging.getLogger("logicwriter.test")
    return logger.makeRecord(
        "logicwriter.test", level, "path", 1, msg, (), None, extra=extra or {}
    )


def test_formatter_emits_flat_json_with_extras():
    out = JsonFormatter().format(
        make_record(
            20,
            "llm_complete",
            {"event": "llm_complete", "model": "m1", "latency_ms": 12},
        )
    )
    import json

    data = json.loads(out)
    assert data["event"] == "llm_complete"
    assert data["model"] == "m1"
    assert data["latency_ms"] == 12
    assert data["message"] == "llm_complete"
    assert data["level"] == "INFO"


def test_formatter_survives_unserializable_extra():
    out = JsonFormatter().format(make_record(20, "x", {"blob": object()}))
    assert '"blob"' in out


@pytest.fixture(autouse=True)
def _isolate_llm_writer(monkeypatch):
    llm_writer.reset_client()
    DAILY_TOKEN_USAGE.reset()
    yield
    llm_writer.reset_client()
    DAILY_TOKEN_USAGE.reset()


def test_llm_logs_are_metadata_only(caplog):
    """成功调用的日志只有模型/耗时/token 元数据，不出现提示词与响应正文。"""
    import logging

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "model": "meta-model",
                "choices": [{"message": {"content": "响应正文绝不能进日志"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18},
            },
        )

    client = HttpxLLMClient(
        base_url="https://llm.example.com",
        model="meta-model",
        api_key=KEY,
        max_retries=0,
        transport=httpx.MockTransport(handler),
    )
    # logicwriter 命名空间 propagate=False（生产配置），caplog 需直接挂 handler
    llm_logger = logging.getLogger("logicwriter.llm")
    llm_logger.addHandler(caplog.handler)
    try:
        with caplog.at_level(10, logger="logicwriter.llm"):
            result = client.complete([{"role": "user", "content": "提示词正文也绝不能进日志"}])
    finally:
        llm_logger.removeHandler(caplog.handler)

    assert result.text == "响应正文绝不能进日志"
    meta_records = [r for r in caplog.records if getattr(r, "event", "") == "llm_complete"]
    assert meta_records, "成功调用应产出 llm_complete 事件"
    record = meta_records[0]
    assert record.model == "meta-model"
    assert record.prompt_tokens == 11
    assert record.completion_tokens == 7
    assert record.latency_ms >= 0

    import json

    logged = json.dumps([r.getMessage() for r in caplog.records] + [str(r.__dict__) for r in caplog.records])
    assert "提示词正文" not in logged and "响应正文" not in logged
    assert KEY not in logged
