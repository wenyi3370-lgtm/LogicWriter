"""反馈事件（迭代 3 反馈闭环）：/api/v1/feedback 落库契约与事件查询。"""

from fastapi.testclient import TestClient

from app.main import app
from app.repositories import feedback_repository

client = TestClient(app)


def _post_decision(decision="accept", excerpt="在当前口径下结论成立", **issue_overrides):
    issue = {
        "rule_id": "defensive:在当前口径下",
        "type": "defensive",
        "level": "warning",
        "message": "发现防御性限定「在当前口径下」",
        "start": 3,
        "end": 10,
        "suggestion": "删除「在当前口径下」",
    }
    issue.update(issue_overrides)
    body = {
        "decision": decision,
        "issue": issue,
        "section": "results",
        "document_type": "academic_paper",
        "excerpt": excerpt,
    }
    return client.post("/api/v1/feedback", json=body)


def test_accept_event_persists_full_payload():
    resp = _post_decision("accept")
    assert resp.status_code == 200
    data = resp.json()
    assert data["saved"] is True
    assert data["event_type"] == "issue_accepted"
    assert data["total_events"] == 1

    events = feedback_repository.recent_events(5)
    assert events[0]["event_type"] == "issue_accepted"
    assert events[0]["section"] == "results"
    assert events[0]["document_type"] == "academic_paper"
    payload = events[0]["payload"]
    assert payload["rule_id"] == "defensive:在当前口径下"
    assert payload["type"] == "defensive"
    assert payload["start"] == 3
    assert payload["end"] == 10
    assert payload["suggestion"] == "删除「在当前口径下」"
    assert payload["excerpt"] == "在当前口径下结论成立"


def test_reject_event_and_total_accumulates():
    _post_decision("accept")
    resp = _post_decision("reject", rule_id="punctuation:semicolon", start=None, end=None)
    assert resp.status_code == 200
    data = resp.json()
    assert data["event_type"] == "issue_rejected"
    assert data["total_events"] == 2
    assert feedback_repository.count_events() == 2


def test_none_fields_are_stripped_from_payload():
    resp = _post_decision("accept", excerpt=None, start=None, end=None, suggestion=None)
    assert resp.status_code == 200
    payload = feedback_repository.recent_events(1)[0]["payload"]
    assert "start" not in payload
    assert "end" not in payload
    assert "suggestion" not in payload
    assert "excerpt" not in payload
    assert payload["rule_id"] == "defensive:在当前口径下"


def test_invalid_decision_rejected():
    resp = _post_decision("postpone")
    assert resp.status_code == 422


def test_missing_rule_id_rejected():
    resp = client.post(
        "/api/v1/feedback",
        json={"decision": "accept", "issue": {"type": "defensive"}},
    )
    assert resp.status_code == 422


def test_recent_feedback_endpoint_returns_items_and_total():
    _post_decision("accept")
    _post_decision("reject", rule_id="punctuation:semicolon")
    resp = client.get("/api/v1/feedback/recent?limit=1")
    assert resp.status_code == 200
    data = resp.json()
    assert data["total"] == 2
    assert len(data["items"]) == 1
    item = data["items"][0]
    assert set(item.keys()) == {"id", "event_type", "section", "document_type", "payload", "created_at"}
    assert isinstance(item["payload"], dict)
    # 最近事件在前
    assert item["event_type"] == "issue_rejected"


def test_recent_feedback_respects_default_limit():
    for i in range(12):
        _post_decision("accept", rule_id=f"neologism:词{i}")
    resp = client.get("/api/v1/feedback/recent")
    assert resp.status_code == 200
    assert len(resp.json()["items"]) == 5


def test_recent_feedback_caps_large_limit_without_deleting_history():
    for i in range(12):
        _post_decision("accept", rule_id=f"neologism:词{i}")
    data = client.get("/api/v1/feedback/recent?limit=50").json()
    assert len(data["items"]) == 5
    assert data["total"] == feedback_repository.count_events() == 12
    assert [item["id"] for item in data["items"]] == [12, 11, 10, 9, 8]
