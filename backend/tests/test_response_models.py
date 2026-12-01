"""响应模型契约（决策 35）：response_model 过滤行为与键集合的回归锁定。

防线目标：
- 前端消费的键不允许被 response_model 意外过滤；
- LLM 禁用/成功时 llm_error 保持"键缺席"语义（而非 null）；
- 全部 /api/v1 路由都必须显式声明 response_model（防未来端点裸奔）。
"""

from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)

GENERATE_PAYLOAD = {
    "category_id":"public_management",
    "topic": "人工智能与博物馆数字传播",
    "section": "results",
    "domain": "public_management",
    "facts": "模型A的F1值为0.872",
    "negative_constraints": ["赋能"],
}


def _review_payload():
    return {
        "text": "在当前口径下，技术赋能形成治理闭环；值得注意的是模型A的表现有所提升。",
        "section": "results",
        "domain": "public_management",
        "negative_constraints": ["赋能"],
    }


def test_all_v1_routes_declare_response_model():
    for route in app.routes:
        if isinstance(route, APIRoute) and route.path.startswith("/api/v1"):
            if route.path in ("/api/v1/generate/stream", "/api/v1/write/stream", "/api/v1/library/{record_id}/original", "/api/v1/system/backup", "/api/v1/research/sources/{source_id}/original"):
                continue  # SSE 流式端点：响应是事件序列而非单一 JSON 载荷（契约由事件测试锁定）
            assert route.response_model is not None, f"缺少 response_model: {route.path}"


def test_generate_keys_not_filtered_and_llm_error_absent_when_disabled(controlled_kb):
    res = client.post("/api/v1/generate", json=GENERATE_PAYLOAD)
    assert res.status_code == 200
    data = res.json()
    assert set(data.keys()) == {
        "logic_plan", "discourse_function", "corpus_hits", "draft", "draft_source",
        "repair_rounds", "lint", "draft_lint", "final_text", "provenance", "artifact_requests",
        "source_mapping", "kb_gaps", "kb_unmatched", "kb_complete", "kb_libraries", "rule_versions",
    }, "llm_error 禁用时必须缺席（exclude_none），其余键一个不能少"
    assert "llm_error" not in data
    # 前端消费的嵌套键不被过滤（模板稿可能完全干净，issue 键仅在存在时校验）
    assert data["lint"]["risk_score"] >= 0
    assert set(data["lint"]["counts"].keys()) == {
        "quotation_marks", "em_dash", "semicolon", "markdown",
    }
    for issue in data["lint"]["issues"]:
        assert {"type", "level", "message", "rule_id"} <= set(issue.keys())
    assert data["corpus_hits"][0]["phrase"]
    assert data["corpus_hits"][0]["source"]
    assert set(data["provenance"].keys()) == {
        "user_corpus", "domain_corpus", "general_corpus", "free_generation",
    }


def test_review_and_rewrite_keys_not_filtered():
    res = client.post("/api/v1/review", json=_review_payload())
    assert res.status_code == 200
    data = res.json()
    assert set(data.keys()) == {
        "text_length", "categories", "category_labels", "total_issues", "risk_score", "counts",
    }
    some_issues = next(issues for issues in data["categories"].values() if issues)
    assert some_issues[0]["message"]
    assert "rule_id" in some_issues[0]

    res = client.post(
        "/api/v1/rewrite",
        json={**_review_payload(), "goals": []},
    )
    assert res.status_code == 400
    assert "细分类" in res.json()["error"]["message"]


def test_write_keys_not_filtered(controlled_kb):
    res = client.post(
        "/api/v1/write",
        json={"category_id":"public_management",
            "topic": "人工智能与博物馆数字传播",
            "domain": "public_management",
            "document_type": "academic_paper",
            "sections": {"method": "数据来自某省政务服务平台。变量定义为审批时长。"},
            "negative_constraints": ["赋能"],
            "citations": [],
        },
    )
    assert res.status_code == 200
    data = res.json()
    assert set(data.keys()) == {
        "document_type", "topic", "written", "skipped_sections", "ast", "problems",
    }
    chapter = data["written"]["method"]
    assert {"lint", "final_text", "draft_source", "repair_rounds"} <= set(chapter.keys())
    assert "llm_error" not in chapter
    assert data["ast"]["stats"]["section_count"] == 1


def test_artifact_endpoints_keys_not_filtered():
    res = client.post(
        "/api/v1/artifacts/table",
        json={"title": "对比", "headers": ["模型", "F1"], "rows": [["A", "0.9"]]},
    )
    assert res.status_code == 200
    assert set(res.json().keys()) == {"artifact", "problems"}
    assert set(res.json()["artifact"].keys()) == {
        "artifact_type", "title", "headers", "rows", "col_count", "row_count", "valid",
    }

    res = client.post(
        "/api/v1/artifacts/figure",
        json={"title": "对比", "categories": ["A", "B"], "values": [0.9, 0.8], "unit": "F1"},
    )
    assert res.status_code == 200
    assert set(res.json()["artifact"].keys()) == {
        "artifact_type", "figure_kind", "title", "categories", "values", "unit", "svg",
    }

    res = client.post(
        "/api/v1/artifacts/formula",
        json={
            "formula": "Y = a + b*X1",
            "definitions": [
                {"symbol": "Y", "meaning": "审批时长"},
                {"symbol": "a", "meaning": "截距项"},
                {"symbol": "b", "meaning": "系数"},
                {"symbol": "X1", "meaning": "材料齐全率"},
            ],
        },
    )
    assert res.status_code == 200
    assert set(res.json()["artifact"].keys()) == {
        "artifact_type", "formula", "symbols", "definitions", "valid",
    }


def test_export_markdown_and_ast_build_keys():
    res = client.post(
        "/api/v1/ast/build",
        json={
            "document_type": "academic_paper",
            "sections": {"results": "模型A的F1值为0.872。\n各模型对比见表1。"},
            "citations": [],
            "artifacts": [],
        },
    )
    assert res.status_code == 200
    data = res.json()
    assert set(data.keys()) == {"ast", "problems"}

    res = client.post("/api/v1/export/markdown", json={"ast": data["ast"]})
    assert res.status_code == 200
    assert set(res.json().keys()) == {"markdown", "filename"}


def test_small_endpoints_keys_not_filtered():
    res = client.get("/api/v1/genres")
    assert res.status_code == 200
    data = res.json()
    assert set(data.keys()) == {"genres", "open"}
    assert {"id", "label", "status"} <= set(data["genres"][0].keys())

    res = client.get("/api/v1/genres/academic_paper")
    assert res.status_code == 200
    assert set(res.json().keys()) == {"pack"}

    res = client.post(
        "/api/v1/corrections",
        json={"original": "在当前口径下，结论成立。", "edited": "结论成立。", "context": "results"},
    )
    assert res.status_code == 200
    assert set(res.json().keys()) == {
        "removed_patterns", "learned_preferences", "context", "saved", "id",
    }

    res = client.get("/api/v1/corrections/recent?limit=5")
    assert res.status_code == 200
    data = res.json()
    assert set(data.keys()) == {"items", "total"}
    if data["items"]:
        assert {"id", "original", "edited", "context", "removed_patterns",
                "learned_preferences", "created_at"} == set(data["items"][0].keys())

    res = client.get("/api/v1/profile")
    assert res.status_code == 200
    assert set(res.json()["profile"].keys()) == {
        "total_corrections", "disliked_patterns", "preferences",
    }

    res = client.get("/api/v1/corpus/stats")
    assert res.status_code == 200
    assert set(res.json().keys()) == {"articles", "segments"}


def test_llm_status_keys_and_no_secrets():
    res = client.get("/api/v1/llm/status")
    assert res.status_code == 200
    data = res.json()
    assert set(data.keys()) == {
        "enabled", "provider", "model", "daily_tokens_used", "daily_token_limit",
        "global_tokens_used", "global_token_limit",
    }, "禁用且未配置时 config_hint 缺席；密钥与 base_url 永不出现"
    body = res.text
    assert "api_key" not in body
    assert "base_url" not in body


def test_openapi_schema_contains_response_models():
    schema = app.openapi()
    components = schema["components"]["schemas"]
    for name in [
        "GenerateResponse", "ReviewResponse", "RewriteResponse", "WriteResponse",
        "TableArtifactResponse", "FigureArtifactResponse", "FormulaArtifactResponse",
        "LlmStatusResponse", "ProfileResponse", "RecentCorrectionsResponse",
    ]:
        assert name in components, f"OpenAPI 缺少响应模型 {name}"
