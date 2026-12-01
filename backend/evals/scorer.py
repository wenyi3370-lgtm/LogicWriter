"""评测评分器：四维机械评分（0-100，越高越好）。

- logic_task_coverage 逻辑任务覆盖：章节 logic_tasks 拆出的内容词在成稿中的
  出现比例（逐任务判定，命中任一关键词即算覆盖）；
- fact_fidelity 事实忠实：fabrication（疑似编造）issue 每条扣 20；
- rule_compliance 规则合规：lint issue 每条扣 10；
- readability 可读性：句长均值贴近目标区间、超长句与重复句占比低。

composite = coverage×0.30 + fidelity×0.25 + compliance×0.25 + readability×0.20。
评分口径故意全部机械化：不需要人工或模型裁判即可在 CI 里复现。
"""

import re
from typing import Any, Dict, List

_WEIGHTS = {
    "logic_task_coverage": 0.30,
    "fact_fidelity": 0.25,
    "rule_compliance": 0.25,
    "readability": 0.20,
}


def _bigrams(sentence: str) -> set:
    """中文二元组：评测的词面重合单位（无分词依赖）。"""
    cleaned = re.sub(r"[，。、；：！？!?,.\s]", "", sentence or "")
    if len(cleaned) < 2:
        return set()
    return {cleaned[i: i + 2] for i in range(len(cleaned) - 1)}


def task_keyword_coverage(text: str, logic_tasks: List[str]) -> float:
    """逻辑任务覆盖的词面代理：每个任务与成稿的二元组重合率，逐任务平均。

    这是**词面重合**指标——衡量成稿与章节任务的词汇呼应程度，
    不能判定语义层面的任务完成（那需要模型裁判或人工，属后续迭代）。
    用于同一口径下的相对比较（回归对比、模型/提示词横向对比）。
    """
    tasks = [task for task in logic_tasks if task and task.strip()]
    if not tasks:
        return 100.0
    text_bigrams = _bigrams(text)
    if not text_bigrams:
        return 0.0
    ratios = []
    for task in tasks:
        task_bigrams = _bigrams(task)
        if not task_bigrams:
            continue
        overlap = len(task_bigrams & text_bigrams) / len(task_bigrams)
        ratios.append(overlap)
    if not ratios:
        return 0.0
    return round(sum(ratios) / len(ratios) * 100, 1)


def fact_fidelity_score(fabrication_count: int) -> float:
    """疑似编造每条扣 20 分。"""
    return float(max(0, 100 - fabrication_count * 20))


def rule_compliance_score(issue_count: int) -> float:
    """lint issue（含标点/格式等机械类）每条扣 10 分。"""
    return float(max(0, 100 - issue_count * 10))


def readability_score(text: str) -> float:
    """句长均值贴近 32 字、超长句（>70 字）与重复句占比越低越好。"""
    sentences = [
        s.strip() for s in re.split(r"[。！？；;]", text or "") if len(s.strip()) >= 4
    ]
    if not sentences:
        return 0.0
    lengths = [len(s) for s in sentences]
    avg = sum(lengths) / len(lengths)
    long_ratio = sum(1 for length in lengths if length > 70) / len(lengths)
    repeat_ratio = 1 - len(set(sentences)) / len(sentences)
    score = 100 - abs(avg - 32) * 1.5 - long_ratio * 30 - repeat_ratio * 40
    return round(max(0.0, min(100.0, score)), 1)


def score_result(case: Dict[str, Any], result: Dict[str, Any]) -> Dict[str, Any]:
    """对单条用例的链路输出评分，返回逐维分数与原始计数。"""
    issues = result.get("lint", {}).get("issues", [])
    fabrication_count = sum(1 for issue in issues if issue.get("type") == "fabrication")
    final_text = result.get("final_text", "")

    coverage = task_keyword_coverage(final_text, result.get("logic_plan", []))
    fidelity = fact_fidelity_score(fabrication_count)
    compliance = rule_compliance_score(len(issues))
    readability = readability_score(final_text)
    composite = round(
        coverage * _WEIGHTS["logic_task_coverage"]
        + fidelity * _WEIGHTS["fact_fidelity"]
        + compliance * _WEIGHTS["rule_compliance"]
        + readability * _WEIGHTS["readability"],
        1,
    )
    return {
        "id": case["id"],
        "genre": case["genre"],
        "section": case["section"],
        "draft_source": result.get("draft_source"),
        "repair_rounds": result.get("repair_rounds", 0),
        "issue_count": len(issues),
        "fabrication_count": fabrication_count,
        "scores": {
            "logic_task_coverage": coverage,
            "fact_fidelity": fidelity,
            "rule_compliance": compliance,
            "readability": readability,
            "composite": composite,
        },
    }


def aggregate(case_scores: List[Dict[str, Any]]) -> Dict[str, Any]:
    """按总体与文体汇总各维均值。"""
    dimensions = list(_WEIGHTS) + ["composite"]

    def mean_over(rows):
        if not rows:
            return {dim: 0.0 for dim in dimensions}
        return {
            dim: round(sum(r["scores"][dim] for r in rows) / len(rows), 1)
            for dim in dimensions
        }

    genres = sorted({row["genre"] for row in case_scores})
    return {
        "overall": mean_over(case_scores),
        "by_genre": {genre: mean_over([r for r in case_scores if r["genre"] == genre]) for genre in genres},
    }
