"""章节逻辑检查与 Artifact Request。"""

from app.services.artifact_request import detect_artifact_requests
from app.services.logic_checker import check_section_logic


def test_results_section_flags_limitation_language():
    issues = check_section_logic("模型表现良好，未来研究将继续。", "results")
    assert issues and issues[0]["type"] == "logic"


def test_method_section_flags_early_results():
    issues = check_section_logic("结果显示模型显著为正。", "method")
    assert any("提前报告结果" in i["message"] for i in issues)


def test_literature_review_flags_guoneiwaigu():
    issues = check_section_logic("国内外学者对此展开了大量研究。", "literature_review")
    assert any("国内外分类" in i["message"] for i in issues)


def test_unregulated_section_passes():
    assert check_section_logic("任意内容都可以。", "limitations") == []


def test_figure_request_for_numeric_results():
    reqs = detect_artifact_requests("模型比较", "results", "模型A的F1值为0.872，比基线提高4.6个百分点")
    types = {r["type"] for r in reqs}
    assert "figure" in types
    assert all(r["status"] == "request_only" for r in reqs)


def test_table_request_for_multi_facts():
    reqs = detect_artifact_requests("变量描述", "method", "样本为285个地级市\n时间跨度为2015至2024年")
    assert "table" in {r["type"] for r in reqs}


def test_no_request_without_data():
    assert detect_artifact_requests("主题", "research_question", "") == []
