"""Correction Memory 持久化（v0.2）。"""


from app.repositories import correction_memory_repository, db
from app.services import correction_memory


def test_learn_correction_persists():
    result = correction_memory.learn_correction("在当前口径下，结论成立。", "结论成立。", "results")
    assert result["saved"] is True
    assert correction_memory_repository.count_corrections() == 1
    items = correction_memory.recent(5)
    assert items[0]["original"] == "在当前口径下，结论成立。"
    assert items[0]["removed_patterns"] == result["removed_patterns"]


def test_recent_order_is_desc():
    correction_memory.learn_correction("原文一。", "编辑一。", "a")
    correction_memory.learn_correction("原文二。", "编辑二。", "b")
    items = correction_memory.recent(10)
    assert [i["original"] for i in items[:2]] == ["原文二。", "原文一。"]


def test_temp_db_isolation(tmp_path):
    # conftest 已切换到临时库；此处验证隔离性：重新 init 也不串库
    db.use_temp_db(tmp_path / "another.db")
    db.init_db()
    assert correction_memory_repository.count_corrections() == 0


def test_api_review_endpoint(tmp_path):
    from fastapi.testclient import TestClient

    from app.main import app

    client = TestClient(app)
    resp = client.post(
        "/api/v1/review",
        json={"text": "技术赋能形成了治理闭环；结论值得注意。", "section": "results",
              "domain": "public_management", "negative_constraints": ["赋能"]},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert set(data["categories"].keys()) >= {"punctuation", "vocabulary"}
    assert data["total_issues"] > 0


def test_api_corpus_endpoints(tmp_path):
    from fastapi.testclient import TestClient

    from app.main import app

    client = TestClient(app)
    resp = client.post(
        "/api/v1/corpus/upload",
        json={"articles": [{"title": "旧文", "content": "制度压力显著影响地方行为选择。"}],
              "domain": "public_management"},
    )
    assert resp.status_code == 200
    assert resp.json()["segments"] == 1

    stats = client.get("/api/v1/corpus/stats").json()
    assert stats["segments"] == 1

    cleared = client.delete("/api/v1/corpus").json()
    assert cleared["deleted"] == 1


def test_api_generate_rejects_locked_document_type(tmp_path):
    from fastapi.testclient import TestClient

    from app.main import app

    client = TestClient(app)
    resp = client.post(
        "/api/v1/generate",
        json={"topic": "测试主题", "document_type": "social_media"},
    )
    assert resp.status_code == 422
