"""文本修订（建议制 2.0）：机械替换与标点保留，删除类修改全部取消。"""

from app.services.negative_constraints import has_violation
from app.services.reviser import revise


def test_defensive_prefix_is_kept_not_deleted():
    """建议制：防御性限定不再自动删除，保持句子语法完整，交给检查报告。"""
    text = "在当前口径下，模型准确率提高3.2%。"
    assert "口径" in revise(text, "results", [])
    assert revise(text, "results", []) == text


def test_forbidden_punctuation_normalized():
    out = revise("结论甲——结论乙；结论丙。", "results", [])
    assert "——" not in out
    assert "；" not in out


def test_markdown_stripped():
    out = revise("## 标题\n**加粗**内容", "results", [])
    assert "#" not in out
    assert "**" not in out


def test_negative_words_kept_not_deleted():
    """用户禁用词不再自动删除——删除可能破坏语法；命中由 Linter 报告。

    替换表内的词（如赋能→支持）仍是词换词的安全替换；这里用不在替换表
    中的禁用词验证"保留原文"。
    """
    text = "按统一口径执行评估。"
    out = revise(text, "results", ["口径"])
    assert "口径" in out
    assert out == text


def test_word_for_word_replacement_still_applied():
    assert "支持" in revise("技术赋能升级。", "results", [])


def test_paragraph_structure_preserved_with_pack_rule():
    out = revise("第一段内容。\n\n第二段内容——继续。", "results", [],
                 language_rules={"preserve_paragraphs": True})
    assert "\n\n" in out
    assert "——" not in out


def test_limitations_section_keeps_boundary_statement():
    text = "这并不意味着结论可以推广。"
    assert "并不意味着" in revise(text, "limitations", [])


def test_hedging_sentence_kept_in_normal_sections():
    """建议制：防御性整句在任何章节都不再被自动删除。"""
    text = "结果显著。但这并不意味着结论可以推广。"
    assert "并不意味着" in revise(text, "results", [])


def test_has_violation_detects_forbidden_word():
    assert has_violation("技术赋能治理。", ["赋能"]) is True
    assert has_violation("技术支撑治理。", ["赋能"]) is False


def test_latin_words_not_glued_after_whitespace_strip():
    """BE-04 回归：英文数字混排的空白不再被直接删除导致粘连。"""
    out = revise("2024年GDP grew 5.2 percent，创近年新高。", "results", [])
    assert "GDPgrew" not in out
    assert "GDP grew 5.2 percent" in out
    assert "2024年" in out


def test_whitespace_between_cjk_still_removed():
    out = revise("模型A的F1值为 0.872 。", "results", [])
    assert out == "模型A的F1值为0.872。"


def test_pack_allow_semicolon_kept_in_revise():
    # 第一部分改造：allow 标志不再放行，所有文体一律把分号规范化为句号
    out = revise("措施一；措施二。", "measures", [], language_rules={"allow_semicolon": True})
    assert "；" not in out


def test_default_still_forbids_semicolon_in_revise():
    out = revise("措施一；措施二。", "measures", [])
    assert "；" not in out
    assert "；" not in revise("措施一;措施二。", "measures", [])
