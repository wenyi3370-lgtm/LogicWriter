"""Writing Linter：违规检测。"""

from app.services.linter import lint_text


def test_negative_constraint_is_error():
    result = lint_text("在当前口径下，技术赋能形成治理闭环。", "public_management", "results", ["赋能"])
    assert result["risk_score"] > 0
    assert any(i["type"] == "negative_constraint" for i in result["issues"])


def test_em_dash_and_semicolon_are_errors():
    result = lint_text("结论甲——结论乙；结论丙。", "general_academic", "results", [])
    levels = {i["type"]: i["level"] for i in result["issues"]}
    assert levels["punctuation"] == "error"
    assert result["counts"]["em_dash"] == 1
    assert result["counts"]["semicolon"] == 1


def test_markdown_residue_detected():
    result = lint_text("## 标题\n- 列表项", "general_academic", "results", [])
    assert result["counts"]["markdown"] > 0


def test_defensive_language_flagged_outside_limitations():
    flagged = lint_text("这并不意味着结论成立。", "general_academic", "results", [])
    allowed = lint_text("这并不意味着结论成立。", "general_academic", "limitations", [])
    assert any(i["type"] == "defensive" for i in flagged["issues"])
    assert not any(i["type"] == "defensive" for i in allowed["issues"])


def test_neologism_detected_for_domain():
    result = lint_text("形成治理闭环。", "public_management", "results", [])
    assert any(i["type"] == "neologism" for i in result["issues"])


def test_clean_text_has_no_issues():
    result = lint_text("模型A的F1值为0.872，比基线模型提高4.6个百分点。", "general_academic", "results", [])
    assert result["issues"] == []
    assert result["risk_score"] == 0


def test_risk_score_is_capped():
    noisy = "赋能；" * 60
    result = lint_text(noisy, "public_management", "results", ["赋能"])
    assert result["risk_score"] <= 100
