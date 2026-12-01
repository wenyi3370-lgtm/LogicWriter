"""流式链路端点测试（决策 38）：SSE 事件序列、修复轮数门控与降级契约。"""

import json

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings, get_settings
from app.main import app
from app.services import llm_writer, pipeline
from app.services.llm_client import DAILY_TOKEN_USAGE, LLMError
from tests.test_llm_writer import FakeClient

client = TestClient(app)

PAYLOAD = {
    "topic": "人工智能与博物馆数字传播",
    "section": "results",
    "domain": "public_management",
    "facts": "模型A的F1值为0.872",
    "negative_constraints": ["赋能"],
}

# 与 GenerateResponse 契约一致（test_response_models 锁定）；SSE final 事件同键
_FINAL_KEYS = {
    "logic_plan", "discourse_function", "corpus_hits", "draft", "draft_source",
    "repair_rounds", "lint", "draft_lint", "final_text", "provenance", "artifact_requests",
}


def parse_sse(text: str) -> list:
    """把 SSE 文本解析为 [(event, data)]；data 为 JSON。"""
    events = []
    for frame in text.split("\n\n"):
        if not frame.strip():
            continue
        name = ""
        data = ""
        for line in frame.split("\n"):
            if line.startswith("event:"):
                name = line[len("event:"):].strip()
            elif line.startswith("data:"):
                data += line[len("data:"):].strip()
        if name:
            events.append((name, json.loads(data) if data else None))
    return events


@pytest.fixture(autouse=True)
def _reset_llm_state():
    llm_writer.reset_client()
    DAILY_TOKEN_USAGE.reset()
    get_settings.cache_clear()
    yield
    llm_writer.reset_client()
    get_settings.cache_clear()


def patch_settings(monkeypatch, **overrides) -> Settings:
    options = dict(llm_enabled=False)
    options.update(overrides)
    settings = Settings(**options)
    monkeypatch.setattr(llm_writer, "get_settings", lambda: settings)
    monkeypatch.setattr(pipeline, "get_settings", lambda: settings)
    return settings


def test_stream_disabled_emits_plan_and_error_without_free_fallback(confirmed_kb):
    res = client.post('/api/v1/generate/stream', json={**PAYLOAD, 'category_id':'public_management'})
    events = parse_sse(res.text)
    assert [n for n,_ in events] == ['plan','error']
    assert 'draft_delta' not in res.text


def test_stream_enabled_zero_repair_still_validates_before_publishing(monkeypatch, confirmed_kb):
    patch_settings(monkeypatch, llm_enabled=True, llm_max_repair_rounds=0)
    fake = FakeClient(result=__import__('app.services.llm_client',fromlist=['LLMResult']).LLMResult(text='T1: 材料记载模型A的F1值为0.872。'))
    monkeypatch.setattr(llm_writer,'get_client',lambda:fake)
    events = parse_sse(client.post('/api/v1/generate/stream',json={**PAYLOAD,'category_id':'public_management'}).text)
    assert [n for n,_ in events] == ['plan','final']
    result = events[-1][1]
    assert result['kb_complete'] and result['source_mapping']
    assert result['final_text'] == '材料记载模型A的F1值为0.872。'


def test_stream_with_repair_rounds_does_not_rewrite_unmatched_text(monkeypatch, confirmed_kb):
    patch_settings(monkeypatch,llm_enabled=True,llm_max_repair_rounds=2)
    fake=FakeClient()
    monkeypatch.setattr(llm_writer,'get_client',lambda:fake)
    events=parse_sse(client.post('/api/v1/generate/stream',json={**PAYLOAD,'category_id':'public_management'}).text)
    assert [n for n,_ in events] == ['plan','final']
    result=events[-1][1]
    assert not result['kb_complete'] and not result['final_text']
    assert result['kb_unmatched'] and result['repair_rounds']==0
    assert len(fake.calls)==1


def test_stream_provider_error_has_no_free_fallback(monkeypatch, confirmed_kb):
    patch_settings(monkeypatch,llm_enabled=True,llm_max_repair_rounds=0)
    fake=FakeClient(error=LLMError('timeout','模型服务超时'))
    monkeypatch.setattr(llm_writer,'get_client',lambda:fake)
    events=parse_sse(client.post('/api/v1/generate/stream',json={**PAYLOAD,'category_id':'public_management'}).text)
    assert [n for n,_ in events]==['plan','final']
    final=events[-1][1]
    assert final['draft_source']=='blocked' and not final['final_text']
    assert not final['kb_complete'] and final['llm_error']['code']=='timeout'


def test_stream_unknown_section_returns_422_json():
    """流开始之前的校验错误走统一 JSON 错误格式，不是 SSE。"""
    res = client.post("/api/v1/generate/stream", json={**PAYLOAD, "section": "nope"})
    assert res.status_code == 422
    assert res.headers["content-type"].startswith("application/json")
    body = res.json()
    assert body["error"]["code"] == "validation_error"
    assert "未知章节" in body["error"]["message"]


def test_stream_service_value_error_becomes_error_event(monkeypatch, confirmed_kb):
    def fail(*args,**kw):
        raise ValueError('无数据不渲染')
    monkeypatch.setattr(llm_writer,'write_draft',fail)
    events=parse_sse(client.post('/api/v1/generate/stream',json={**PAYLOAD,'category_id':'public_management'}).text)
    assert events[-1][0]=='error'
    assert events[-1][1]['error']['message']=='无数据不渲染'


# ---------------- 逐章流式（决策 42） ----------------

WRITE_PAYLOAD = {
    "topic": "人工智能与博物馆数字传播",
    "domain": "public_management",
    "sections": {
        "results": "模型A的F1值为0.872",
        "method": "数据来自某省政务服务平台，共3264条办件记录",
        "bogus_chapter": "结构外章节，不应生成",
    },
    "negative_constraints": ["赋能"],
}


def test_write_stream_event_sequence_and_final_matches_sync(controlled_kb):
    WRITE_PAYLOAD["category_id"]="public_management"
    res = client.post("/api/v1/write/stream", json=WRITE_PAYLOAD)
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("text/event-stream")

    events = parse_sse(res.text)
    names = [name for name, _ in events]
    assert names[0] == "chapter_skipped", "结构外章节先行告知"
    assert names[-1] == "final"
    assert names[1:-1] == [
        "chapter_start", "chapter_final", "chapter_start", "chapter_final",
    ], "start/final 严格交替，无其他事件"

    skipped = events[0][1]
    assert skipped["section"] == "bogus_chapter"
    assert skipped["reason"] == "unknown_section"

    # 章节顺序与 label 来自 pack 结构
    from app.services import genre_pack
    pack = genre_pack.load_pack("academic_paper")
    expected_ordered = [s for s in genre_pack.structure(pack) if s in WRITE_PAYLOAD["sections"]]
    starts = [data for name, data in events if name == "chapter_start"]
    assert [s["section"] for s in starts] == expected_ordered
    assert starts[0]["label"] == pack["sections"][expected_ordered[0]]["label"]
    assert [(s["index"], s["total"]) for s in starts] == [(1, 2), (2, 2)]

    # chapter_final 携带该章完整链路结果，与 final.written 全等
    chapter_results = {data["section"]: data["result"] for name, data in events if name == "chapter_final"}
    final = events[-1][1]
    assert chapter_results == final["written"]

    # final 与同步 /write 响应全等（模板路径确定性，强锁定契约一致）
    sync_res = client.post("/api/v1/write", json=WRITE_PAYLOAD)
    assert sync_res.status_code == 200
    assert final == sync_res.json()


def test_write_stream_unknown_document_type_rejected_before_stream():
    """pack 级错误在流开始前走统一 JSON 错误格式，不是 SSE。"""
    res = client.post("/api/v1/write/stream", json={**WRITE_PAYLOAD, "document_type": "social_media"})
    assert res.status_code == 422
    assert res.headers["content-type"].startswith("application/json")
