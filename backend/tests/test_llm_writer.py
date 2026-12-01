"""LLM Writer 与 pipeline 接入测试：假客户端注入，不访问真实服务、不依赖真实密钥。"""

import json

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.core.config import Settings, get_settings
from app.main import app
from app.services import correction_memory, drafter, genre_pack, llm_client, llm_writer, pipeline
from app.services.llm_client import (
    DAILY_TOKEN_USAGE,
    HttpxLLMClient,
    LLMError,
    LLMResult,
    LLMStreamEvent,
)

client = TestClient(app)


class FakeClient:
    """假客户端：complete 签名与 LLMClient 协议一致，可按调用次序出队结果/异常。"""

    def __init__(self, result=None, error=None, results=None, errors=None):
        self.results = results if results is not None else ([result] if result is not None else [])
        self.errors = errors if errors is not None else ([error] if error is not None else [])
        self.calls: list = []

    def complete(self, messages, *, max_tokens=1024, temperature=0.7, stream=False):
        index = len(self.calls)
        self.calls.append(
            {"messages": messages, "max_tokens": max_tokens, "temperature": temperature, "stream": stream}
        )
        if self.errors:
            error = self.errors[index] if index < len(self.errors) else self.errors[-1]
            if error is not None:
                raise error
        if self.results:
            outcome = self.results[index] if index < len(self.results) else self.results[-1]
        else:
            outcome = LLMResult(text="模型写的初稿句子。", usage={"total_tokens": 12}, model="fake-model")
        return outcome


@pytest.fixture(autouse=True)
def _reset_llm_state():
    llm_writer.reset_client()
    DAILY_TOKEN_USAGE.reset()
    get_settings.cache_clear()
    yield
    llm_writer.reset_client()
    get_settings.cache_clear()


def patch_settings(monkeypatch, **overrides) -> Settings:
    """让 llm_writer 与 pipeline 在本测试内读到指定配置（绕过 lru_cache 与环境）。"""
    options = dict(llm_enabled=False)
    options.update(overrides)
    settings = Settings(**options)
    monkeypatch.setattr(llm_writer, "get_settings", lambda: settings)
    monkeypatch.setattr(pipeline, "get_settings", lambda: settings)
    return settings


def test_disabled_by_default_uses_template(monkeypatch):
    patch_settings(monkeypatch)  # llm_enabled=False

    res = llm_writer.write_draft(
        "测试主题", "results", "事实一", [],
        logic_tasks=["只报告已经得到的结果"], negative_constraints=[],
    )

    assert res["source"] == "template"
    assert res["text"] == drafter.draft_text("测试主题", "results", "事实一", [])
    assert "llm_error" not in res


def test_enabled_uses_llm_and_prompt_contains_required_parts(monkeypatch):
    patch_settings(
        monkeypatch,
        llm_enabled=True,
        llm_provider="openai_compatible",
        llm_base_url="https://llm.example.com",
        llm_model="test-model",
        llm_api_key=SecretStr("sk-test-secret"),
    )
    fake = FakeClient()
    monkeypatch.setattr(llm_writer, "get_client", lambda: fake)
    pack = genre_pack.load_pack("academic_paper")

    res = llm_writer.write_draft(
        "数字治理",
        "results",
        "样本为285个地级市",
        [{"phrase": "本文基于地级市面板数据"}],
        logic_tasks=["只报告已经得到的结果"],
        negative_constraints=["赋能"],
        pack=pack,
        domain="public_management",
    )

    assert res["source"] == "llm"
    assert res["text"] == "模型写的初稿句子。"
    assert res["model"] == "fake-model"

    assert len(fake.calls) == 1
    system, user = fake.calls[0]["messages"][0]["content"], fake.calls[0]["messages"][1]["content"]
    assert "不得编造" in system
    assert "数字治理" in user
    assert "实证结果" in user, "章节显示名来自 pack 的 label"
    assert "如实报告已经得到的结果" in user, "pack 的 purpose 应进入提示词"
    assert "每个结论都能对应可用事实中的一条数据" in user, "pack 的 writing_prompt 应进入提示词"
    assert "285个地级市" in user
    assert "只报告已经得到的结果" in user
    assert "本文基于地级市面板数据" in user, "检索到的语料示例应进入提示词"
    assert "赋能" in user, "用户负面条件应进入禁用表达"
    assert "口径" in user, "pack 可疑词表应进入禁用表达"
    assert "用户历史纠错" not in user, "空库（conftest 临时库）时纠错段必须整段省略，提示词零变化"
    # 红线：密钥绝不进入提示词
    assert "sk-test-secret" not in json.dumps(fake.calls)


def test_prompt_includes_correction_history(monkeypatch):
    """迭代 3：有纠错历史时，write_draft 提示词携带用户删除词与累计偏好。"""
    patch_settings(
        monkeypatch,
        llm_enabled=True,
        llm_base_url="https://llm.example.com", llm_model="test-model",
        llm_api_key=SecretStr("sk-test-secret"),
    )
    correction_memory.learn_correction("技术赋能形成了治理闭环。", "技术支持形成了治理流程。")
    fake = FakeClient()
    monkeypatch.setattr(llm_writer, "get_client", lambda: fake)

    llm_writer.write_draft(
        "测试主题", "results", "事实一", [],
        logic_tasks=["只报告已经得到的结果"], negative_constraints=[],
    )

    user = fake.calls[0]["messages"][1]["content"]
    assert "用户历史纠错（供参考，优先级低于本章事实与逻辑任务）" in user
    assert "赋能" in user and "闭环" in user, "被删除过的词应出现在纠错段"
    assert "用户倾向删除无必要的抽象词或防御性限定。" in user, "偏好陈述应进入纠错段"


def test_repair_prompt_includes_correction_history():
    """修正稿同样遵守用户纠错偏好（build_repair_messages 直接断言，无需客户端）。"""
    correction_memory.learn_correction("技术赋能形成了治理闭环。", "技术支持形成了治理流程。")
    messages = llm_writer.build_repair_messages(
        "原文本内容。",
        [{"message": "句式问题", "suggestion": None}],
        facts="事实一",
        negative_constraints=[],
        section="results",
        domain="public_management",
    )
    user = messages[1]["content"]
    assert "用户历史纠错（修正稿同样遵守）" in user
    assert "赋能" in user


def test_fallback_on_llm_error_reports_code(monkeypatch):
    patch_settings(
        monkeypatch, llm_enabled=True,
        llm_base_url="https://llm.example.com", llm_model="test-model",
        llm_api_key=SecretStr("sk-test-secret"),
    )
    fake = FakeClient(error=LLMError("timeout", "模型服务超时"))
    monkeypatch.setattr(llm_writer, "get_client", lambda: fake)

    res = llm_writer.write_draft(
        "测试主题", "results", "事实一", [],
        logic_tasks=[], negative_constraints=[],
    )

    assert res["source"] == "template"
    assert res["text"] == drafter.draft_text("测试主题", "results", "事实一", [])
    assert res["llm_error"] == {"code": "timeout", "message": "模型服务超时"}


def test_empty_llm_text_falls_back(monkeypatch):
    patch_settings(
        monkeypatch, llm_enabled=True,
        llm_base_url="https://llm.example.com", llm_model="test-model",
        llm_api_key=SecretStr("sk-test-secret"),
    )
    fake = FakeClient(result=LLMResult(text="   "))
    monkeypatch.setattr(llm_writer, "get_client", lambda: fake)

    res = llm_writer.write_draft(
        "测试主题", "results", "事实一", [], logic_tasks=[], negative_constraints=[],
    )

    assert res["source"] == "template"
    assert res["llm_error"]["code"] == "empty_response"


def test_enabled_but_unconfigured_falls_back_with_hint_code(monkeypatch):
    # 启用但没有 base_url（openai_compatible 无默认地址）也没有模型名
    patch_settings(monkeypatch, llm_enabled=True)

    res = llm_writer.write_draft(
        "测试主题", "results", "事实一", [], logic_tasks=[], negative_constraints=[],
    )

    assert res["source"] == "template"
    assert res["llm_error"]["code"] == "not_configured"


# ---- 流式：stream_draft（决策 38）----

class FakeStreamClient:
    """流式假客户端：按配置产出 delta 事件序列或抛错（协议与 LLMClient 一致）。"""

    def __init__(self, chunks=None, error=None, mid_error=None):
        self.chunks = chunks if chunks is not None else ["模型写的", "初稿句子。"]
        self.error = error            # stream_complete 一进来就抛
        self.mid_error = mid_error    # 产出第一个分片后抛（模拟流中断）
        self.calls: list = []

    def stream_complete(self, messages, *, max_tokens=1024, temperature=0.7):
        self.calls.append({"messages": messages, "max_tokens": max_tokens, "temperature": temperature})
        if self.error:
            raise self.error
        for i, chunk in enumerate(self.chunks):
            yield LLMStreamEvent(type="delta", text=chunk)
            if self.mid_error and i == 0:
                raise self.mid_error
        yield LLMStreamEvent(
            type="done",
            result=LLMResult(text="".join(self.chunks), usage={"total_tokens": 9}, model="fake-model"),
        )


def test_stream_disabled_yields_template_done_without_deltas(monkeypatch):
    patch_settings(monkeypatch)  # llm_enabled=False

    events = list(llm_writer.stream_draft(
        "测试主题", "results", "事实一", [],
        logic_tasks=["只报告已经得到的结果"], negative_constraints=[],
    ))

    assert [e["type"] for e in events] == ["done"]
    info = events[0]["draft_info"]
    assert info["source"] == "template"
    assert info["text"] == drafter.draft_text("测试主题", "results", "事实一", [])
    assert "llm_error" not in info


def test_stream_enabled_emits_deltas_then_done(monkeypatch):
    patch_settings(monkeypatch, llm_enabled=True)
    fake = FakeStreamClient()
    monkeypatch.setattr(llm_writer, "get_client", lambda: fake)

    events = list(llm_writer.stream_draft(
        "测试主题", "results", "事实一", [],
        logic_tasks=["只报告已经得到的结果"], negative_constraints=[],
    ))

    assert [e["type"] for e in events] == ["delta", "delta", "done"]
    assert [e["text"] for e in events if e["type"] == "delta"] == ["模型写的", "初稿句子。"]
    info = events[-1]["draft_info"]
    assert info["source"] == "llm"
    assert info["text"] == "模型写的初稿句子。"
    assert info["usage"] == {"total_tokens": 9}
    assert any("只报告已经得到的结果" in m["content"] for m in fake.calls[0]["messages"])


def test_stream_llm_error_before_first_delta_falls_back(monkeypatch):
    patch_settings(monkeypatch, llm_enabled=True)
    fake = FakeStreamClient(error=LLMError("timeout", "模型服务超时"))
    monkeypatch.setattr(llm_writer, "get_client", lambda: fake)

    events = list(llm_writer.stream_draft(
        "测试主题", "results", "事实一", [], logic_tasks=[], negative_constraints=[],
    ))

    assert [e["type"] for e in events] == ["done"]
    info = events[0]["draft_info"]
    assert info["source"] == "template"
    assert info["llm_error"] == {"code": "timeout", "message": "模型服务超时"}


def test_stream_llm_error_mid_stream_falls_back_after_deltas(monkeypatch):
    """分片已发出后流中断：delta 不撤回，done 带模板稿与 llm_error（不隐瞒）。"""
    patch_settings(monkeypatch, llm_enabled=True)
    fake = FakeStreamClient(mid_error=LLMError("timeout", "模型服务超时"))
    monkeypatch.setattr(llm_writer, "get_client", lambda: fake)

    events = list(llm_writer.stream_draft(
        "测试主题", "results", "事实一", [], logic_tasks=[], negative_constraints=[],
    ))

    assert [e["type"] for e in events] == ["delta", "done"]
    info = events[-1]["draft_info"]
    assert info["source"] == "template"
    assert info["llm_error"] == {"code": "timeout", "message": "模型服务超时"}
    assert info["text"] == drafter.draft_text("测试主题", "results", "事实一", [])


def test_stream_empty_response_falls_back(monkeypatch):
    patch_settings(monkeypatch, llm_enabled=True)
    fake = FakeStreamClient(chunks=[])
    monkeypatch.setattr(llm_writer, "get_client", lambda: fake)

    events = list(llm_writer.stream_draft(
        "测试主题", "results", "事实一", [], logic_tasks=[], negative_constraints=[],
    ))

    assert [e["type"] for e in events] == ["done"]
    assert events[0]["draft_info"]["llm_error"]["code"] == "empty_response"


# ---- 流式：HttpxLLMClient.stream_complete（MockTransport，不访问真实服务）----

def _sse_client(handler, **overrides):
    defaults = {"max_retries": 0}
    defaults.update(overrides)
    return HttpxLLMClient(
        base_url="https://llm.example.com", model="test-model", api_key="sk-stream-secret",
        transport=httpx.MockTransport(handler), **defaults,
    )


def test_client_stream_complete_yields_deltas_and_usage():
    def handler(request):
        body = (
            b'data: {"choices":[{"delta":{"content":"\xe5\x88\xb6\xe5\xba\xa6"}}]}\n\n'
            b'data: {"choices":[{"delta":{"content":"\xe5\x8e\x8b\xe5\x8a\x9b"},"finish_reason":null}]}\n\n'
            b'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\n'
            b'data: {"usage":{"total_tokens":9}}\n\n'
            b'data: [DONE]\n\n'
        )
        return httpx.Response(200, content=body, headers={"content-type": "text/event-stream"})

    events = list(_sse_client(handler).stream_complete([{"role": "user", "content": "hi"}]))

    assert [e.type for e in events] == ["delta", "delta", "done"]
    assert events[0].text == "制度" and events[1].text == "压力"
    assert events[2].result.text == "制度压力"
    assert events[2].result.usage["total_tokens"] == 9
    assert DAILY_TOKEN_USAGE.used_today() == 9


def test_client_stream_complete_retries_status_error_before_first_delta(monkeypatch):
    monkeypatch.setattr(llm_client, "_sleep", lambda seconds: None)
    attempts = {"n": 0}

    def handler(request):
        attempts["n"] += 1
        if attempts["n"] == 1:
            return httpx.Response(500)
        body = (
            b'data: {"choices":[{"delta":{"content":"\xe5\xa5\xbd"}}]}\n\n'
            b'data: [DONE]\n\n'
        )
        return httpx.Response(200, content=body)

    cli = _sse_client(handler, max_retries=1)
    events = list(cli.stream_complete([{"role": "user", "content": "hi"}]))

    assert attempts["n"] == 2, "首个分片之前的状态错误应整请求重试"
    assert events[-1].result.text == "好"


def test_client_stream_complete_raises_mid_stream_without_retry(monkeypatch):
    """分片已下发后流中断：直接抛 LLMError，不重放（重放会重复已发内容）。"""
    attempts = {"n": 0}

    def flaky_body():
        yield b'data: {"choices":[{"delta":{"content":"\xe5\x89\x8d\xe5\x8d\x8a"}}]}\n\n'
        attempts["n"] += 1
        raise httpx.ReadError("boom")

    def handler(request):
        return httpx.Response(200, content=flaky_body())

    cli = _sse_client(handler, max_retries=2)
    events = []
    with pytest.raises(LLMError) as excinfo:
        for event in cli.stream_complete([{"role": "user", "content": "hi"}]):
            events.append(event)

    assert [e.type for e in events] == ["delta"]
    assert events[0].text == "前半"
    assert attempts["n"] == 1, "流中错误不重试"
    assert excinfo.value.code == "network_error"


# ---- API 层 ----

def test_llm_status_default_disabled():
    res = client.get("/api/v1/llm/status")
    assert res.status_code == 200
    data = res.json()
    assert data["enabled"] is False
    assert "base_url" not in data
    assert "api_key" not in data


def test_llm_status_enabled_reports_model_without_secrets(monkeypatch):
    monkeypatch.setenv("LW_LLM_ENABLED", "true")
    monkeypatch.setenv("LW_LLM_MODEL", "status-test-model")
    monkeypatch.setenv("LW_LLM_BASE_URL", "https://secret-host.example.com")
    monkeypatch.setenv("LW_LLM_API_KEY", "sk-status-secret")
    get_settings.cache_clear()
    try:
        res = client.get("/api/v1/llm/status")
        assert res.status_code == 200
        data = res.json()
        assert data["enabled"] is True
        assert data["model"] == "status-test-model"
        assert "daily_tokens_used" in data
        body = json.dumps(data)
        assert "sk-status-secret" not in body
        assert "secret-host" not in body, "完整服务地址不应回显"
    finally:
        get_settings.cache_clear()


def test_generate_endpoint_reports_llm_source(monkeypatch, confirmed_kb):
    patch_settings(monkeypatch,llm_enabled=True)
    fake=FakeClient(result=LLMResult(text='T1: 材料记载模型A的F1值为0.872。'))
    monkeypatch.setattr(llm_writer,'get_client',lambda:fake)
    res=client.post('/api/v1/generate',json={'topic':'测试主题','section':'results','facts':'模型A的F1值为0.872','category_id':'public_management'})
    assert res.status_code==200
    data=res.json()
    assert data['draft_source']=='llm' and data['kb_complete']
    assert data['source_mapping'][0]['fact_slot_source_map']


def test_generate_endpoint_failure_carries_error_without_fallback(monkeypatch, confirmed_kb):
    patch_settings(monkeypatch,llm_enabled=True)
    fake=FakeClient(error=LLMError('auth_failed','模型服务鉴权失败'))
    monkeypatch.setattr(llm_writer,'get_client',lambda:fake)
    res=client.post('/api/v1/generate',json={'topic':'测试主题','section':'results','category_id':'public_management'})
    assert res.status_code==200
    data=res.json()
    assert data['draft_source']=='blocked' and not data['final_text']
    assert data['llm_error']['code']=='auth_failed' and not data['kb_complete']


def test_generate_endpoint_without_category_is_blocked():
    res=client.post('/api/v1/generate',json={'topic':'测试主题','section':'results'})
    assert res.status_code==400 and res.json()['error']['code']=='kb_gap'


# ---- 迭代 2：诊断反馈修复循环 + 事实校验 ----

BAD_DRAFT = "技术赋能形成治理闭环。"
GOOD_DRAFT = "技术支持形成完整流程。"


def test_unmatched_draft_cannot_enter_free_repair_loop(monkeypatch, confirmed_kb):
    patch_settings(monkeypatch,llm_enabled=True,llm_max_repair_rounds=2)
    fake=FakeClient(results=[LLMResult(text=BAD_DRAFT),LLMResult(text=GOOD_DRAFT)])
    monkeypatch.setattr(llm_writer,'get_client',lambda:fake)
    data=client.post('/api/v1/generate',json={'topic':'测试主题','section':'results','category_id':'public_management'}).json()
    assert data['kb_unmatched'] and not data['final_text']
    assert data['repair_rounds']==0 and len(fake.calls)==1


def test_confirmed_draft_is_not_mechanically_reworded(monkeypatch, confirmed_kb):
    patch_settings(monkeypatch,llm_enabled=True,llm_max_repair_rounds=2)
    fake=FakeClient(result=LLMResult(text='T1: 材料记载技术赋能形成治理闭环。'))
    monkeypatch.setattr(llm_writer,'get_client',lambda:fake)
    data=client.post('/api/v1/generate',json={'topic':'测试主题','section':'results','facts':BAD_DRAFT,'category_id':'public_management'}).json()
    assert data['final_text']=='材料记载技术赋能形成治理闭环。'
    assert data['repair_rounds']==0 and len(fake.calls)==1
    assert data['lint']['issues']  # problems remain visible, rather than silently changing the source


def test_empty_response_cannot_invent_repair_text(monkeypatch, confirmed_kb):
    patch_settings(monkeypatch,llm_enabled=True)
    fake=FakeClient(result=LLMResult(text=''))
    monkeypatch.setattr(llm_writer,'get_client',lambda:fake)
    data=client.post('/api/v1/generate',json={'topic':'测试主题','section':'results','category_id':'public_management'}).json()
    assert data['draft_source']=='blocked' and data['llm_error']['code']=='empty_response'
    assert not data['kb_complete'] and not data['final_text']


def test_model_disabled_has_no_free_template_fallback(confirmed_kb):
    res=client.post('/api/v1/generate',json={'topic':'测试主题','section':'results','category_id':'public_management'})
    assert res.status_code==400 and res.json()['error']['code']=='kb_gap'


def test_fabricated_slot_is_unverified_in_source_map(monkeypatch, confirmed_kb):
    patch_settings(monkeypatch,llm_enabled=True)
    fake=FakeClient(result=LLMResult(text='T1: 材料记载模型准确率高达99.9%。'))
    monkeypatch.setattr(llm_writer,'get_client',lambda:fake)
    data=client.post('/api/v1/generate',json={'topic':'测试主题','section':'results','facts':'模型准确率提升','category_id':'public_management'}).json()
    assert not data['kb_complete'] and data['kb_gaps']
    assert data['source_mapping'][0]['status']=='needs_review'
    assert any(i['type']=='fabrication' for i in data['lint']['issues'])
