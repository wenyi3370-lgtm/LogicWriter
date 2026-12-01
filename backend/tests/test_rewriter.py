"""v0.3 Rewriter → 建议制 2.0：机械修改自动应用，风格问题只建议。"""

from app.services import rewriter

SAMPLE = (
    "在当前口径下，技术赋能形成治理闭环；值得注意的是，模型A的F1值为0.872。"
    "这并不意味着结论可以推广。"
)


def test_rewrite_applies_mechanical_and_proposes_style():
    result = rewriter.run_rewrite(SAMPLE, "results", "public_management", ["赋能"])
    cats = {c["category"] for c in result["changes"]}
    assert "punctuation" in cats, "标点替换仍自动应用"
    assert "defensiveness" not in cats, "防御性限定不再自动删除"
    # 风格与用户禁用词进入建议清单
    proposed = {p["category"] for p in result["proposed_changes"]}
    assert "defensiveness" in proposed
    assert "vocabulary" in proposed, "用户禁用词改为建议"
    assert result["proposed_count"] >= 1
    # 文本保留原句语法：口径、值得注意的是、整句边界都在
    assert "口径" in result["text_after"]
    assert "值得注意的是" in result["text_after"]
    assert "这并不意味着" in result["text_after"]
    assert "；" not in result["text_after"]
    assert result["after_risk"] < result["before_risk"], "标点修复降低风险分"


def test_rewrite_records_each_change_and_proposal():
    result = rewriter.run_rewrite(SAMPLE, "results", "public_management", [])
    assert all({"category", "original", "replaced", "count", "reason"} <= set(c) for c in result["changes"])
    assert all({"category", "original", "count", "reason", "suggestion"} <= set(p) for p in result["proposed_changes"])
    assert result["change_count"] == sum(c["count"] for c in result["changes"])
    assert result["proposed_count"] == sum(p["count"] for p in result["proposed_changes"])
    assert all(p["auto"] is False for p in result["proposed_changes"])
    assert all(c["auto"] is True for c in result["changes"])


def test_rewrite_word_replacement_applied():
    result = rewriter.run_rewrite("技术赋能治理升级。", "results", "public_management", [])
    assert "支持" in result["text_after"]
    assert any(c["category"] == "vocabulary" for c in result["changes"])


def test_rewrite_goals_filter_applies_to_proposals():
    result = rewriter.run_rewrite(SAMPLE, "results", "public_management", ["赋能"], goals=["punctuation"])
    cats = {c["category"] for c in result["changes"]}
    assert cats == {"punctuation"}
    assert result["proposed_changes"] == [], "goals 之外的类别不产生建议"


def test_rewrite_keeps_logic_issues_as_remaining():
    text = "结果显示模型表现良好，未来研究将扩大样本。"
    result = rewriter.run_rewrite(text, "results", "public_management", [])
    assert result["remaining"].get("logic"), "章节逻辑问题不自动改，应保留在 remaining"


def test_rewrite_no_changes_for_clean_text():
    clean = "模型A的F1值为0.872，比基线模型提高4.6个百分点。"
    result = rewriter.run_rewrite(clean, "results", "public_management", [])
    assert result["changes"] == []
    assert result["proposed_changes"] == []
    assert result["text_after"] == clean
    assert result["before_risk"] == result["after_risk"] == 0


def test_rewrite_preserves_limitations_hedging():
    text = "这一结果并不意味着模型在所有场景下均有效。"
    result = rewriter.run_rewrite(text, "limitations", "public_management", [])
    assert "并不意味着" in result["text_after"], "局限性章节允许保留边界表述"
    assert result["proposed_changes"] == [], "局限性章节不产生防御性建议"


def test_rewrite_invalid_goal_rejected():
    import pytest
    from pydantic import ValidationError

    from app.schemas.requests import RewriteRequest

    with pytest.raises(ValidationError):
        RewriteRequest(text="测试文本内容", goals=["style"])


def test_rewrite_keeps_semicolon_when_pack_allows():
    """第一部分改造：政策报告不再放行分号——Rewrite 一律改写（BE-04 的旧例外取消）。"""
    from app.services import genre_pack

    pack = genre_pack.load_pack("policy_report")
    text = "执行情况已按月核对；未完成事项如实说明。"
    result = rewriter.run_rewrite(text, "implementation", "public_management", [], pack=pack)
    assert "；" not in result["text_after"]
    assert any(c["category"] == "punctuation" for c in result["changes"])


def test_rewrite_converts_semicolon_for_academic_pack():
    from app.services import genre_pack

    pack = genre_pack.load_pack("academic_paper")
    result = rewriter.run_rewrite("结论甲；结论乙。", "results", "public_management", [], pack=pack)
    assert "；" not in result["text_after"]
    assert any(c["category"] == "punctuation" for c in result["changes"])
