"""issue 位置信息（rule_id / start / end / suggestion）回归。

编辑器逐条接受/拒绝（迭代 3）依赖这些字段；rule_id 必须跨进程稳定。
"""

from app.services import genre_pack, linter, logic_checker


def test_semicolon_issue_has_position_and_suggestion():
    result = linter.lint_text("结论甲；结论乙。", "public_management", "results", [])
    issue = next(i for i in result["issues"] if i["rule_id"] == "punctuation:semicolon")
    assert (issue["start"], issue["end"]) == (3, 4)
    assert "句号" in issue["suggestion"]


def test_defensive_issue_locates_pattern():
    text = "在当前口径下，结论成立。"
    result = linter.lint_text(text, "public_management", "results", [])
    issue = next(i for i in result["issues"] if i["type"] == "defensive")
    assert text[issue["start"]:issue["end"]] == "在当前口径下"
    assert issue["suggestion"] == "将含「在当前口径下」的句子改写为直接陈述；确认是研究边界时保留原文"
    assert issue["rule_id"] == "defensive:在当前口径下"


def test_sentence_issue_uses_stable_rule_id():
    text = "方案不是最优而是妥协。"
    result = linter.lint_text(text, "public_management", "results", [])
    issue = next(i for i in result["issues"] if i["type"] == "sentence")
    assert issue["rule_id"] == "sentence:ai_contrast"
    assert text[issue["start"]:issue["end"]] == "不是最优而是"


def test_negative_constraint_locates():
    text = "技术赋能治理。"
    result = linter.lint_text(text, "public_management", "results", ["赋能"])
    issue = next(i for i in result["issues"] if i["type"] == "negative_constraint")
    assert text[issue["start"]:issue["end"]] == "赋能"
    assert issue["suggestion"] == "改写「赋能」所在的句子以避开该表达，保持句子完整"


def test_markdown_issue_locates_marker():
    text = "## 标题\n正文继续。"
    result = linter.lint_text(text, "public_management", "results", [])
    issue = next(i for i in result["issues"] if i["type"] == "format")
    assert text[issue["start"]:issue["end"]] == "#"


def test_logic_issue_has_position_and_stable_id():
    text = "结果显示良好，未来研究将扩大样本。"
    result = logic_checker.check_section_logic(text, "results")
    issue = result[0]
    assert issue["rule_id"].startswith("logic:results:")
    assert "未来研究" in text[issue["start"]:issue["end"]]
    assert issue["suggestion"] is None, "logic 类只报告不硬改，无机械建议"


def test_pack_logic_rules_use_stable_hash_id():
    pack = genre_pack.load_pack("policy_report")
    issues = logic_checker.check_section_logic("本期取得显著成效。", "evaluation", pack=pack)
    assert issues and issues[0]["rule_id"].startswith("logic:evaluation:")


def test_rule_ids_stable_across_calls():
    text = "在当前口径下，结论成立。"
    first = linter.lint_text(text, "public_management", "results", [])["issues"]
    second = linter.lint_text(text, "public_management", "results", [])["issues"]
    assert [i["rule_id"] for i in first] == [i["rule_id"] for i in second]
