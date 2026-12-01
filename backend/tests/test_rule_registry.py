"""规则注册表与建议制（2.0）回归：元数据、启停、优先级守卫、终稿重检查。"""

import pytest
from fastapi.testclient import TestClient

from app.core import request_context
from app.main import app
from app.services import auth_service, fact_checker, linter, rule_registry


@pytest.fixture()
def client():
    with TestClient(app) as test_client:
        yield test_client


# ---------------- 注册表元数据 ----------------

def test_registry_lists_all_rules_with_metadata():
    rules = rule_registry.all_rules()
    ids = [r["id"] for r in rules]
    assert len(ids) == len(set(ids)), "规则 id 不得重复"
    for rule in rules:
        assert {"id", "category", "priority", "description", "version"} <= set(rule)
        assert rule["category"] in {"fact", "user", "logic", "style", "format",
                                    "prompt_fact", "prompt_logic", "prompt_preference"}
    by_id = {r["id"]: r for r in rules}
    assert by_id["fabrication"]["priority"] == 0
    assert by_id["negative"]["priority"] == 1
    assert by_id["logic"]["priority"] == 2
    assert by_id["skill:digital_governance:gap"]["priority"] == 3
    assert by_id["sentence"]["priority"] == 4


def test_rules_api_roundtrip(client):
    res = client.get("/api/v1/rules")
    assert res.status_code == 200
    data = res.json()
    assert data["version"] == rule_registry.registry_version()
    items = {r["id"]: r for r in data["items"]}
    assert items["fabrication"]["locked"] is True
    assert items["sentence"]["enabled"] is True

    # 表达偏好可停用并按用户持久化
    res = client.put("/api/v1/rules/sentence/enabled", json={"enabled": False})
    assert res.status_code == 200
    items = {r["id"]: r for r in client.get("/api/v1/rules").json()["items"]}
    assert items["sentence"]["enabled"] is False

    # 事实与用户类拒绝停用
    for locked_id in ("fabrication", "negative", "prompt:facts_only"):
        res = client.put(f"/api/v1/rules/{locked_id}/enabled", json={"enabled": False})
        assert res.status_code == 400

    # 未知规则 400
    assert client.put("/api/v1/rules/nope/enabled", json={"enabled": False}).status_code == 400


def test_rule_toggles_are_isolated_per_user(member_user):
    """A 用户停用不影响 B 用户（停用清单按账号存）。"""
    token = request_context.set_user_id(auth_service.ensure_test_user())
    try:
        rule_registry.set_enabled("sentence", False)
        assert "sentence" in rule_registry.disabled_rule_ids()
    finally:
        request_context.reset(token)
    assert "sentence" not in rule_registry.disabled_rule_ids(), "成员用户不受影响"


# ---------------- 抑制判定与优先级守卫 ----------------

def test_disabled_rule_family_suppresses_matching_issues():
    text = "值得注意的是，技术赋能了治理。"
    base = linter.lint_text(text, "public_management", "results", [])
    assert any(i["rule_id"].startswith("sentence:") for i in base["issues"])
    suppressed = linter.lint_text(text, "public_management", "results", [],
                                  disabled_rules={"sentence"})
    assert not any(i["rule_id"].startswith("sentence:") for i in suppressed["issues"])
    # 停用一种不影响其他
    assert any(i["rule_id"].startswith("neologism:") for i in suppressed["issues"])


def test_locked_rules_cannot_be_suppressed():
    """用户禁用词进入停用清单也必须放行；事实核对独立于启停体系。"""
    result = linter.lint_text("技术赋能治理。", "public_management", "results", ["赋能"],
                              disabled_rules={"negative"})
    assert any(i["rule_id"].startswith("negative:") for i in result["issues"])
    # 事实核对走独立通道（pipeline._lint_section），不经过任何启停过滤
    issues = fact_checker.check("样本共3264条。", facts="")
    assert any(i["rule_id"].startswith("fabrication:") for i in issues)


def test_pack_ignore_list_cannot_suppress_locked_rules():
    """pack 的 ignore 名单可以放行风格类，但压不住用户禁用词。"""
    language_rules = {"ignore_rule_ids": ["negative:赋能", "sentence:ai_cliche_noteworthy"]}
    text = "值得注意的是，技术赋能治理。"
    result = linter.lint_text(text, "public_management", "results", ["赋能"],
                              language_rules=language_rules)
    rule_ids = {i["rule_id"] for i in result["issues"]}
    assert "negative:赋能" in rule_ids
    assert "sentence:ai_cliche_noteworthy" not in rule_ids, "风格类允许被 pack 放行"


# ---------------- 终稿重检查 ----------------

def test_pipeline_lint_corresponds_to_final_text(controlled_kb):
    """lint 必须对应当前（终稿）文字；初稿诊断保留在 draft_lint。"""
    from app.schemas.requests import GenerateRequest
    from app.services import pipeline

    req = GenerateRequest(category_id="public_management", topic="契约治理", section="results", domain="public_management",
                          facts="技术赋能形成治理闭环。", document_type="academic_paper")
    result = pipeline.run_pipeline(req)
    final = result["final_text"]
    for issue in result["lint"]["issues"]:
        if issue["start"] is None:
            continue
        assert final[issue["start"]:issue["end"]], f"issue 位置必须在终稿内可定位: {issue['rule_id']}"
    assert "draft_lint" in result


def test_generate_endpoint_reports_final_lint(client, controlled_kb):
    res = client.post("/api/v1/generate",
                      json={"category_id":"public_management", "topic": "测试主题", "section": "results",
                            "facts": "技术赋能形成治理闭环。"})
    data = res.json()
    assert "draft_lint" in data
    for issue in data["lint"]["issues"]:
        if issue["start"] is None:
            continue
        assert data["final_text"][issue["start"]:issue["end"]]
