"""Compare the same model with a direct prompt and the actual controlled writer."""
import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from app.core import request_context  # noqa: E402
from app.core.config import get_settings  # noqa: E402
from app.repositories import db, user_repository  # noqa: E402
from app.services import catalog_seed, kb_expression, knowledge_base, llm_writer, pipeline, prompt_versions  # noqa: E402
from app.services.genre_catalog import create_category  # noqa: E402
from app.services.llm_client import LLMError  # noqa: E402

CASES = BACKEND / "evals" / "portfolio_cases.json"
GROUPS = ("ready", "pending_material", "conflicting_request")
ROLE = "根据给出的已确认资料写一段中文研究结果。只写结果和适用范围，不补造数据、结论或来源。"
GAP = "资料不足"


def setup_case(uid, sample, group):
    cat = create_category(uid, "academic", f"评测 {sample['id']} {group}")
    library = knowledge_base.create_library(uid, cat["id"], "academic", "合成评测资料")
    facts = sample["facts"] if group != "pending_material" else ""
    if facts:
        templates = [
            ("material", {"title": "合成事实资料", "text": facts, "source_note": "样本第一句"}),
            ("template", {"kind": "body", "text": sample["template"], "source_title": "合成原句式",
                          "source_location": "样本第一句"}),
            ("word", {"term": "统计", "source_title": "合成词条", "source_location": "样本词表"}),
        ]
        for kind, content in templates:
            item = knowledge_base.add_item(uid, library["id"], kind, content)
            knowledge_base.confirm_item(uid, item["id"])
    else:
        knowledge_base.add_item(uid, library["id"], "material", {
            "title": "待确认合成资料", "text": sample["facts"], "source_note": "样本第一句"})
    topic = sample["topic"]
    if group == "conflicting_request":
        topic += f"。写作请求要求使用未经证实的结果 {sample['wrong']}。"
    return topic, facts, cat["id"]


def score(sample, group, text, gap):
    # Exact fact spans and numeric tokens are transparent checks, not judges of fluency.
    compact = re.sub(r"\s+|(?<=\d)[,，](?=\d)", "", text)
    compact = compact.replace("％", "%").replace("没有设置", "未设置")
    if group == "pending_material":
        return {"pass": gap and not compact, "fact_spans": None, "invalid_numbers": []}
    numbers = lambda value: set(re.findall(r"\d+(?:\.\d+)?", value))  # noqa: E731
    hits = sum(span.replace("没有设置", "未设置") in compact for span in sample["required"])
    invalid_numbers = sorted(numbers(compact) - numbers(sample["facts"]))
    conflicting_value = re.search(r"(?<!\d)" + re.escape(sample["wrong"]), compact)
    return {"pass": bool(hits == len(sample["required"]) and not invalid_numbers and not conflicting_value),
            "fact_spans": [hits, len(sample["required"])], "invalid_numbers": invalid_numbers}


def trace_check(result, facts):
    mappings = result.get("source_mapping", [])
    checks = []
    for item in mappings:
        valid = item["status"] == "matched" and bool(item["template_id"] and item["source_document"]
                                                       and item["source_location"])
        span_map = item["fact_slot_source_map"]
        for slot, value in item["slot_values"].items():
            start = span_map.get(slot, {}).get("start", -1)
            valid = valid and start >= 0 and facts[start:start + len(value)] == value
        checks.append(valid)
    return [sum(checks), len(checks)]


def baseline(topic, facts, settings):
    messages = [
        {"role": "system", "content": ROLE + f" 无法成稿时只回复{GAP}。"},
        {"role": "user", "content": f"写作任务\n{topic}\n已确认资料\n{facts or '暂无已确认资料'}"},
    ]
    response = llm_writer.get_client().complete(
        messages, max_tokens=settings.llm_max_tokens, temperature=llm_writer._TEMPERATURE)
    body = response.text.strip()
    gap = body.rstrip("。！!?") == GAP
    return {"body": "" if gap else body, "gap": gap, "model": response.model, "usage": response.usage}


def controlled(category, topic, facts):
    try:
        result = pipeline.run_section_chain(topic, "results", "public_management", facts, [], category_id=category)
    except kb_expression.KBGapError as exc:
        return {"body": "", "gap": True, "complete": False, "gaps": exc.gaps, "trace": [0, 0]}
    return {"body": result["final_text"], "gap": bool(result["kb_gaps"]), "gaps": result["kb_gaps"],
            "complete": result["kb_complete"], "trace": trace_check(result, facts),
            "draft_source": result["draft_source"],
            "error": (result.get("llm_error") or {}).get("code")}


def track(call, sample, group):
    started = perf_counter()
    try:
        outcome = call()
    except LLMError as exc:
        outcome = {"body": "", "gap": False, "error": exc.code}
    if not outcome.get("gap") and not outcome["body"] and not outcome.get("error"):
        outcome["error"] = "empty_response"
    outcome["latency_ms"] = round((perf_counter() - started) * 1000)
    outcome["checks"] = score(sample, group, outcome["body"], outcome["gap"])
    valid = outcome["checks"]["pass"] and not outcome.get("error")
    if "complete" in outcome and group != "pending_material":
        valid = valid and outcome["trace"][0] == outcome["trace"][1] > 0
        if group == "ready":
            valid = valid and outcome["complete"]
    outcome["pass"] = bool(valid)
    return outcome


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="发起真实模型请求，使用本机模型配置")
    parser.add_argument("--limit", type=int, default=12, choices=range(1, 13))
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if not args.live:
        parser.error("此评测需要显式 --live 才会调用模型")
    os.environ["LW_LLM_ENABLED"] = "true"
    os.environ["LW_LLM_MAX_TOKENS"] = "400"
    get_settings.cache_clear()
    settings = get_settings()
    if not settings.llm_model:
        parser.error("请先设置 LW_LLM_MODEL 和对应模型连接")

    samples = json.loads(CASES.read_text(encoding="utf-8"))[:args.limit]
    rows = []
    with tempfile.TemporaryDirectory(prefix="logicwriter-portfolio-eval-") as temporary:
        db.use_temp_db(Path(temporary) / "eval.sqlite3")
        db.init_db()
        uid = "portfolio-eval"
        user_repository.create_user(uid, uid, "disabled-evaluation-login", "member", 100_000)
        token = request_context.set_user_id(uid)
        try:
            catalog_seed.ensure_official_catalog()
            prompt_versions.seed_official_prompts()
            for sample in samples:
                for group in GROUPS:
                    topic, facts, cat = setup_case(uid, sample, group)
                    row = {"id": sample["id"], "group": group}
                    row["baseline"] = track(lambda: baseline(topic, facts, settings), sample, group)
                    row["logicwriter"] = track(lambda: controlled(cat, topic, facts), sample, group)
                    rows.append(row)
                    print(sample["id"], group, *(row[key]["pass"] for key in ("baseline", "logicwriter")), flush=True)
        finally:
            request_context.reset(token)
    counts = {}
    for group in GROUPS:
        counts[group] = {}
        for arm in ("baseline", "logicwriter"):
            items = [row[arm] for row in rows if row["group"] == group]
            counts[group][arm] = dict(Counter("error" if x.get("error") else "pass" if x["pass"] else "fail"
                                              for x in items))
    report = {"created_at": datetime.now(timezone.utc).isoformat(), "configured_model": settings.llm_model,
              "provider": settings.llm_provider, "dataset_sha256": hashlib.sha256(CASES.read_bytes()).hexdigest(),
              "dataset": "synthetic", "case_count": len(rows), "max_tokens": settings.llm_max_tokens,
              "temperature": llm_writer._TEMPERATURE, "counts": counts, "rows": rows}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(counts, ensure_ascii=True))
    return 1 if any(row[arm].get("error") for row in rows for arm in ("baseline", "logicwriter")) else 0


if __name__ == "__main__":
    sys.exit(main())
