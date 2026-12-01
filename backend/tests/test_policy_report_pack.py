"""v1.0 policy_report Genre Pack：扩展 = 加文件，不改系统。"""

from fastapi.testclient import TestClient

from app.main import app
from app.services import genre_pack, linter, logic_checker, planner

client = TestClient(app)

EXPECTED_STRUCTURE = ["background", "measures", "implementation", "evaluation", "recommendations"]


def test_load_policy_pack():
    pack = genre_pack.load_pack("policy_report")
    assert pack["genre"] == "policy_report"
    assert pack["structure"] == EXPECTED_STRUCTURE
    # 分号在政策报告中合法（公文并行项惯例），学术 pack 则禁止
    # 第一部分改造：所有文体默认禁止分号，旧 allow 配置不再放行
    assert pack["language"]["allow_semicolon"] is False
    assert genre_pack.load_pack("academic_paper")["language"]["allow_semicolon"] is False


def test_policy_sections_absent_from_builtin_constants():
    """新文体章节只存在于 pack 文件中，内置常量不含（扩展不改系统）。"""
    from app.core.constants import SECTION_FUNCTION, SECTION_LOGIC, SECTION_LOGIC_RULES

    for sid in EXPECTED_STRUCTURE:
        assert sid not in SECTION_LOGIC
        assert sid not in SECTION_FUNCTION
        assert sid not in SECTION_LOGIC_RULES


def test_planner_uses_pack_tasks_for_new_sections():
    pack = genre_pack.load_pack("policy_report")
    assert planner.plan("evaluation", "", pack=pack) == pack["sections"]["evaluation"]["logic_tasks"]
    # 未覆盖章节回落内置表
    assert planner.plan("nope", "", pack=pack) == planner.plan("nope", "")


def test_logic_checker_uses_pack_rules():
    pack = genre_pack.load_pack("policy_report")
    issues = logic_checker.check_section_logic("本期取得显著成效，各项指标向好。", "evaluation", pack=pack)
    assert issues and issues[0]["type"] == "logic"
    # 同一文本在学术 results 章节不触发该规则
    assert not logic_checker.check_section_logic("本期取得显著成效。", "results", pack=pack)


def test_linter_honors_pack_semicolon_and_suspicious_terms():
    pack = genre_pack.load_pack("policy_report")
    rules = genre_pack.language_rules(pack)
    text = "责任主体为各属地部门；口径统一由牵头部门确定。"
    result = linter.lint_text(text, "public_management", "implementation", [], language_rules=rules)
    # 第一部分改造：政策报告不再放行分号，所有文体一律报错
    assert any(i["rule_id"] == "punctuation:semicolon" and i["level"] == "error" for i in result["issues"])
    # 「口径」属于政策话语，不在该 pack 的可疑词表内
    assert not any(i["type"] == "neologism" and "口径" in i["message"] for i in result["issues"])
    # 同文本走学术 pack：分号同样被标记
    academic_rules = genre_pack.language_rules(genre_pack.load_pack("academic_paper"))
    flagged = linter.lint_text(text, "public_management", "results", [], language_rules=academic_rules)
    assert any(i["type"] == "punctuation" for i in flagged["issues"])


def test_pack_dialects_diverge_but_shape_holds():
    pack = genre_pack.load_pack("policy_report")
    for key in ("genre", "structure", "sections", "language", "artifacts", "citation"):
        assert key in pack
    assert pack["artifacts"]["formula"] is False  # 政策报告默认不配公式


def test_generate_endpoint_with_policy_report(controlled_kb):
    res = client.post(
        "/api/v1/generate",
        json={"category_id":"public_management",
            "topic": "一网通办向基层延伸",
            "section": "implementation",
            "document_type": "policy_report",
            "facts": "3264条办件记录完成核验；材料齐全率提升到96%",
        },
    )
    assert res.status_code == 200
    data = res.json()
    assert data["discourse_function"] == "implementation_reporting"
    assert planner.plan("implementation", "", pack=genre_pack.load_pack("policy_report")) == data["logic_plan"]


def test_ast_endpoint_accepts_policy_report():
    res = client.post(
        "/api/v1/ast/build",
        json={
            "document_type": "policy_report",
            "sections": {"implementation": "已完成核验3264条。进度见表1。"},
        },
    )
    assert res.status_code == 200
    assert res.json()["ast"]["structure"] == EXPECTED_STRUCTURE


def test_genres_endpoint_lists_policy_report_open():
    res = client.get("/api/v1/genres")
    assert res.status_code == 200
    assert "policy_report" in res.json()["open"]
