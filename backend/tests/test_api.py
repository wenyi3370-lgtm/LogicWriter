"""API 层：端到端冒烟测试（使用 TestClient，不启动真实服务器）。"""

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_health():
    res = client.get("/api/health")
    assert res.status_code == 200
    assert res.json()["ok"] is True


def test_index_page_served():
    res = client.get("/")
    assert res.status_code == 200
    assert "LogicWriter" in res.text


def test_static_assets_served():
    for path in ["/static/css/style.css", "/static/js/api.js", "/static/js/render.js", "/static/js/main.js"]:
        assert client.get(path).status_code == 200, path


def test_generate_returns_full_chain(controlled_kb):
    res = client.post(
        "/api/v1/generate",
        json={"category_id":"public_management",
            "topic": "人工智能与博物馆数字传播",
            "section": "results",
            "domain": "public_management",
            "facts": "模型A的F1值为0.872",
            "negative_constraints": ["赋能"],
        },
    )
    assert res.status_code == 200
    data = res.json()
    for key in ["logic_plan", "discourse_function", "corpus_hits", "draft", "lint", "final_text", "provenance"]:
        assert key in data
    assert data["logic_plan"]
    assert data["final_text"]


def test_generate_rejects_short_topic():
    res = client.post("/api/v1/generate", json={"topic": "短"})
    assert res.status_code == 422


def test_corrections_endpoint():
    res = client.post(
        "/api/v1/corrections",
        json={"original": "在当前口径下，结论成立。", "edited": "结论成立。", "context": "results"},
    )
    assert res.status_code == 200
    assert res.json()["learned_preferences"]
