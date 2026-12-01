"""Planner：逻辑任务清单。"""

from app.services.planner import plan


def test_default_plan_for_section():
    items = plan("results", "")
    assert "只报告已经得到的结果" in items


def test_unknown_section_falls_back():
    assert plan("no_such_section", "") == plan("results", "")


def test_custom_structure_overrides_default():
    assert len(plan("results", "先报告主结果；再比较组间差异")) == 2


def test_custom_structure_supports_newline():
    assert plan("results", "第一步\n第二步\n第三步") == ["第一步", "第二步", "第三步"]


def test_blank_custom_structure_falls_back():
    assert plan("results", "   ") == plan("results", "")
