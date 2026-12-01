"""评测集与评分器回归（迭代 2）：用例集完整、评分口径稳定、运行器可用。"""

import json
from pathlib import Path

from evals import runner
from evals.scorer import (
    fact_fidelity_score,
    readability_score,
    rule_compliance_score,
    score_result,
    task_keyword_coverage,
)

CASES_FILE = Path(runner.CASES_FILE)


def test_case_file_has_at_least_200_cases_covering_both_genres():
    cases = runner.load_cases()
    assert len(cases) >= 200, "评测集应不少于 200 条（HANDOFF 第 5 节）"
    genres = {case["genre"] for case in cases}
    assert genres == {"academic_paper", "policy_report"}
    for case in cases:
        assert case["topic"] and case["section"] and "facts" in case
        assert case["id"]


def test_task_keyword_coverage_bounds():
    tasks = ["只报告已经得到的结果"]
    verbatim = "本文只报告已经得到的结果，不做延伸。"
    partial = "结果显示一切正常。"
    assert task_keyword_coverage(verbatim, tasks) == 100.0, "逐字呼应全覆盖"
    partial_score = task_keyword_coverage(partial, tasks)
    assert 0.0 < partial_score < 100.0, "词面部分重合给中间分（连续指标）"
    assert task_keyword_coverage(verbatim, tasks) > partial_score
    assert task_keyword_coverage("完全无关的表述。", tasks) == 0.0
    assert task_keyword_coverage("任意文本。", []) == 100.0, "无任务时视为全覆盖"


def test_fidelity_and_compliance_scores():
    assert fact_fidelity_score(0) == 100.0
    assert fact_fidelity_score(5) == 0.0
    assert rule_compliance_score(3) == 70.0


def test_readability_score_bounds_and_shape():
    assert readability_score("") == 0.0
    good = "这是一句长度适中的话，用来测试可读性。" * 3
    score = readability_score(good)
    assert 0.0 <= score <= 100.0
    very_long = "这是一个特别特别长的句子" * 20 + "。"
    assert readability_score(very_long) < readability_score(good)


def test_score_result_composite_within_bounds():
    case = {"id": "unit-1", "genre": "academic_paper", "section": "results"}
    result = {
        "final_text": "结果显示，模型A的F1值为0.872，比基线提高4.6个百分点。",
        "logic_plan": ["只报告已经得到的结果", "优先给出具体数值或差异"],
        "lint": {"issues": [{"type": "punctuation", "message": "x"}]},
        "draft_source": "template",
        "repair_rounds": 0,
    }
    scored = score_result(case, result)
    assert 0.0 <= scored["scores"]["composite"] <= 100.0
    assert scored["issue_count"] == 1
    assert scored["fabrication_count"] == 0
    assert scored["draft_source"] == "template"


def test_runner_smoke_produces_report(tmp_path):
    report = runner.run_eval(limit=3, out_path=tmp_path / "eval.json")
    assert report["case_count"] == 0
    assert report["error_count"] == 3
    assert all("KBGapError" in e["error"] for e in report["errors"])
    assert report["llm_enabled"] is False, "默认走确定性基线（LLM 关闭）"
    assert "overall" in report["aggregate"]
    assert Path(report["report_path"]).exists()
    saved = json.loads(Path(report["report_path"]).read_text(encoding="utf-8"))
    assert saved["aggregate"]["overall"]["composite"] >= 0
