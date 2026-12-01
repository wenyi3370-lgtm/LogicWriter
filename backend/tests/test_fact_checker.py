"""Fact Checker 回归：数值/实体白名单核对（迭代 2 事实校验）。"""

from app.services import fact_checker


def test_numbers_from_facts_pass():
    text = "模型A的F1值为0.872，样本覆盖3264条记录。"
    assert fact_checker.check(text, "模型A的F1值为0.872；样本3264条", topic="") == []


def test_invented_number_flagged_with_position():
    text = "模型准确率高达99.9%，效果显著。"
    issues = fact_checker.check(text, "模型准确率提升。", topic="")
    issue = next(i for i in issues if i["rule_id"].startswith("fabrication:number"))
    assert "99.9" in issue["message"]
    assert text[issue["start"]:issue["end"]] == "99.9"
    assert issue["level"] == "error"
    assert issue["suggestion"]


def test_rounded_number_still_flagged():
    """0.87 是 0.872 的子串,但按数值比对必须判编造（四舍五入也是编造）。"""
    issues = fact_checker.check("准确率为0.87。", "准确率为0.872", topic="")
    assert any("0.87" in i["message"] and "number" in i["rule_id"] for i in issues)


def test_percent_number_matches_plain_number_in_facts():
    issues = fact_checker.check("满意率为96%。", "满意率96", topic="")
    assert issues == []


def test_comma_grouped_number_normalized():
    issues = fact_checker.check("共处理3,264条办件。", "共处理3264条办件记录", topic="")
    assert issues == []


def test_entity_flagged_unless_in_facts_or_topic():
    text = "GDP增速回升，F1指标稳定。"
    issues = fact_checker.check(text, "F1指标稳定", topic="")
    flagged = [i["rule_id"] for i in issues]
    assert "fabrication:entity:GDP" in flagged
    assert not any("F1" in rule for rule in flagged)

    # 出现在主题中即放行
    assert fact_checker.check("GDP增速回升。", "", topic="GDP研究") == []


def test_lowercase_latin_words_not_treated_as_entities():
    """普通小写词不检查（无 NER,避免大面积误报）；仅大写/含数字的词视为实体。"""
    assert fact_checker.check("the model works well", "", topic="") == []
