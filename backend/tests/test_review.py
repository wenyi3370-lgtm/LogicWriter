"""Review：分类分组诊断（六类 + 事实核对占位）。"""

from app.services import review

TEXT = (
    "在当前口径下，技术赋能形成治理闭环。值得注意的是，模型A的表现比基线提高4.6个百分点；"
    "未来研究将进一步检验。这并不意味着结论可以推广。"
)


def test_categories_complete():
    result = review.run_review(TEXT, "public_management", "results", ["赋能"])
    assert set(result["categories"].keys()) == {
        "punctuation", "format", "vocabulary", "sentence_pattern", "defensiveness", "logic", "fabrication"
    }


def test_fabrication_group_empty_for_plain_review():
    """Review 接口本身不做事实核对（无 facts 输入），类别占位为空。"""
    result = review.run_review(TEXT, "public_management", "results", ["赋能"])
    assert result["categories"]["fabrication"] == []


def test_punctuation_and_format_groups():
    result = review.run_review("## 标题\n内容；有分号。", "public_management", "results", [])
    assert result["categories"]["punctuation"], "分号应归入 Punctuation"
    assert result["categories"]["format"], "行首 Markdown 标题应归入 Format"


def test_vocabulary_group_includes_neologism_and_negatives():
    result = review.run_review("技术赋能推动了发展。", "public_management", "results", ["赋能"])
    vocab = result["categories"]["vocabulary"]
    types = {i["type"] for i in vocab}
    assert "neologism" in types and "negative_constraint" in types


def test_defensive_group():
    result = review.run_review("这并不意味着结论成立。", "public_management", "results", [])
    assert any("防御性" in i["message"] for i in result["categories"]["defensiveness"])


def test_logic_group_section_aware():
    r1 = review.run_review("结果之外，未来研究将扩大样本。", "public_management", "results", [])
    assert any(i["type"] == "logic" for i in r1["categories"]["logic"])
    # 同样的话放在 limitations 章节不触发该规则
    r2 = review.run_review("结果之外，未来研究将扩大样本。", "public_management", "limitations", [])
    assert not any("局限" in i["message"] and i["type"] == "logic" for i in r2["categories"]["logic"])


def test_empty_text_returns_zero_risk():
    result = review.run_review("   ", "public_management", "results", [])
    assert result["risk_score"] == 0 and result["total_issues"] == 0


def test_clean_text_has_no_issues():
    result = review.run_review(
        "模型A的F1值为0.872，比基线模型提高4.6个百分点。", "public_management", "results", []
    )
    assert result["total_issues"] == 0
