"""评测运行器：逐用例执行写作链路，产出评分报告（JSON）。

默认 LLM 关闭（确定性基线，报告可复现）；use_llm=True 时跟随 LW_LLM_*
配置调用模型——用于模型/提示词横向对比。报告写入 evals/reports/。
"""

import json
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.core.config import get_settings
from app.schemas.requests import GenerateRequest
from app.services import pipeline
from evals import scorer

EVALS_DIR = Path(__file__).resolve().parent
CASES_FILE = EVALS_DIR / "cases.jsonl"
REPORTS_DIR = EVALS_DIR / "reports"


def load_cases(path: Path = CASES_FILE, limit: Optional[int] = None) -> List[Dict[str, Any]]:
    cases: List[Dict[str, Any]] = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                cases.append(json.loads(line))
            if limit is not None and len(cases) >= limit:
                break
    return cases


def run_eval(
    cases_path: Path = CASES_FILE,
    limit: Optional[int] = None,
    use_llm: Optional[bool] = None,
    out_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """跑评测并返回报告。use_llm=None 表示跟随当前配置。"""
    settings = get_settings()
    llm_enabled = settings.llm_enabled if use_llm is None else use_llm

    case_scores: List[Dict[str, Any]] = []
    errors: List[Dict[str, Any]] = []
    for case in load_cases(cases_path, limit):
        try:
            result = pipeline.run_pipeline(GenerateRequest(**case))
        except Exception as exc:  # 单用例失败不中断整个评测
            errors.append({"id": case["id"], "error": f"{type(exc).__name__}: {exc}"})
            continue
        case_scores.append(scorer.score_result(case, result))

    aggregate = scorer.aggregate(case_scores)
    report = {
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "llm_enabled": llm_enabled,
        "case_count": len(case_scores),
        "error_count": len(errors),
        "errors": errors,
        "aggregate": aggregate,
        "cases": case_scores,
    }

    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    target = out_path or (REPORTS_DIR / f"eval-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json")
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    report["report_path"] = str(target)
    return report


def summarize(report: Dict[str, Any]) -> str:
    """人类可读的一屏摘要。"""
    overall = report["aggregate"]["overall"]
    lines = [
        f"评测完成：{report['case_count']} 条用例（LLM {'启用' if report['llm_enabled'] else '关闭'}，失败 {report['error_count']} 条）",
        "总体均值：",
    ]
    for dim, value in overall.items():
        lines.append(f"  {dim:22s} {value}")
    by_genre = report["aggregate"].get("by_genre", {})
    for genre, values in by_genre.items():
        lines.append(f"  [{genre}] composite = {values.get('composite')}")
    lines.append(f"报告：{report.get('report_path')}")
    return "\n".join(lines)
