"""BE-01 回归：产物/AST/Review 接口对非法输入显式拒绝，不再 500 或静默回落。

约定：schema 层拒绝的返回 422；服务层红线（无数据不渲染等）抛 ValueError，
路由统一转为 400 并带可读 message（统一错误格式 {"error": {...}}）。
"""

import json

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


# ---- 产物接口：非法输入不再 500 ----

def test_table_blank_headers_rejected_with_400():
    res = client.post(
        "/api/v1/artifacts/table",
        json={"title": "t", "headers": ["", "  "], "rows": [["a", "b"]]},
    )
    assert res.status_code == 400
    assert "表头" in res.json()["error"]["message"]


def test_table_no_rows_rejected_with_422():
    res = client.post("/api/v1/artifacts/table", json={"title": "t", "headers": ["A"], "rows": []})
    assert res.status_code == 422


def test_figure_length_mismatch_rejected_with_400():
    res = client.post(
        "/api/v1/artifacts/figure",
        json={"title": "t", "categories": ["a", "b"], "values": [1.0]},
    )
    assert res.status_code == 400
    assert "不一致" in res.json()["error"]["message"]


def test_figure_negative_value_rejected_with_400():
    res = client.post(
        "/api/v1/artifacts/figure",
        json={"title": "t", "categories": ["a"], "values": [-1.0]},
    )
    assert res.status_code == 400
    assert "负值" in res.json()["error"]["message"]


def _post_raw_nan_inf(raw: str):
    """httpx 拒绝序列化 NaN/inf,用原始 JSON 体模拟宽松客户端直发 NaN 字面量。"""
    return client.post(
        "/api/v1/artifacts/figure",
        content=raw,
        headers={"Content-Type": "application/json"},
    )


def test_figure_nan_rejected_with_400():
    """NaN 在引擎层拒绝转 400：schema 层拒绝会让 FastAPI 序列化错误详情时自身失败。"""
    res = _post_raw_nan_inf('{"title":"t","categories":["a","b"],"values":[1.0,NaN]}')
    assert res.status_code == 400
    assert "NaN" in res.json()["error"]["message"]


def test_figure_inf_rejected_with_400():
    res = _post_raw_nan_inf('{"title":"t","categories":["a","b"],"values":[1.0,Infinity]}')
    assert res.status_code == 400


def test_formula_blank_rejected():
    res = client.post("/api/v1/artifacts/formula", json={"formula": "   "})
    assert res.status_code in (400, 422)
    # schema 层校验失败的说明在 details 里
    body = res.json()["error"]
    assert "公式" in body["message"] + json.dumps(body.get("details", []), ensure_ascii=False)


def test_ast_build_bad_artifact_payload_rejected_with_400():
    """schema 只校验字段存在性；字段类型非法时由 document_ast 报 ValueError → 400。"""
    res = client.post(
        "/api/v1/ast/build",
        json={
            "sections": {"results": "正文见表1。"},
            "artifacts": [
                {
                    "kind": "table",
                    "label": "表1",
                    "section": "results",
                    "artifact": {"headers": "不是列表", "rows": []},
                }
            ],
        },
    )
    assert res.status_code == 400
    assert "headers" in res.json()["error"]["message"]


# ---- 章节：未知章节显式拒绝，不再静默回落 ----

def test_unversioned_paths_return_unified_404():
    """契约只保留 /api/v1/*；旧路径 404 且错误格式统一。"""
    res = client.post("/api/generate", json={"topic": "主题测试"})
    assert res.status_code == 404
    assert res.json()["error"]["code"] == "not_found"


def test_review_unknown_section_rejected_with_422():
    res = client.post("/api/v1/review", json={"text": "这是一段用于测试的文本。", "section": "nope"})
    assert res.status_code == 422
    assert "未知章节" in res.json()["error"]["message"]


def test_rewrite_unknown_section_rejected_with_422():
    res = client.post("/api/v1/rewrite", json={"text": "这是一段用于测试的文本。", "section": "nope"})
    assert res.status_code == 422


def test_generate_unknown_section_rejected_with_422():
    res = client.post("/api/v1/generate", json={"topic": "主题测试", "section": "nope"})
    assert res.status_code == 422


def test_review_known_section_still_accepted():
    res = client.post("/api/v1/review", json={"text": "这是一段用于测试的文本。", "section": "results"})
    assert res.status_code == 200


def test_generate_policy_report_section_still_accepted(controlled_kb):
    res = client.post(
        "/api/v1/generate",
        json={"facts":"已确认材料", "category_id":"public_management", "topic": "一网通办向基层延伸", "section": "implementation", "document_type": "policy_report"},
    )
    assert res.status_code == 200


# ---- BE-03：请求体长度与数量上限 ----

def test_generate_topic_over_200_chars_rejected():
    res = client.post("/api/v1/generate", json={"topic": "主" * 300})
    assert res.status_code == 422


def test_review_text_over_100k_rejected():
    res = client.post("/api/v1/review", json={"text": "字" * 100_001})
    assert res.status_code == 422


def test_corpus_upload_over_10_articles_rejected():
    res = client.post(
        "/api/v1/corpus/upload",
        json={"articles": [{"title": f"文{i}", "content": "这是一个足够长的测试句子。"} for i in range(11)]},
    )
    assert res.status_code == 422


def test_empty_correction_rejected():
    res = client.post("/api/v1/corrections", json={"original": "", "edited": "修改后"})
    assert res.status_code == 422


def test_correction_context_over_100_chars_rejected():
    res = client.post("/api/v1/corrections", json={"original": "原句。", "edited": "改句。", "context": "字" * 101})
    assert res.status_code == 422
