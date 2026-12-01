"""Assess multi-section writing against one fixed public policy document."""

import argparse
import hashlib
import json
import os
import re
import tempfile
from pathlib import Path
from time import perf_counter

from run_portfolio_eval import BACKEND, kb_expression, llm_writer, trace_check

from app.core import request_context
from app.core.config import get_settings
from app.repositories import db, user_repository
from app.services import academic_writer, catalog_seed, genre_catalog, knowledge_base, prompt_versions, source_validation
from app.services.llm_client import LLMError
from app.services.research_adapters import PublicWeb

SOURCE_URL = "https://www.gov.cn/zhengce/content/2022-06/23/content_5697299.htm"
TITLE = "国务院关于加强数字政府建设的指导意见"
DEFAULT_SOURCE = (BACKEND.parent / "docs" / "acceptance" / "evidence-completion-2026-10-25"
                  / "public-source" / "source-text.txt")
CHAPTERS = {
    "background": ("一、发展现状和总体要求", "二、构建协同高效"),
    "measures": ("二、构建协同高效", "三、构建数字政府"),
    "implementation": ("五、构建开放共享", "六、构建智能集约"),
    "evaluation": ("（四）强化考核评估。", ""),
    "recommendations": ("（二）提升网络平台支撑能力。", "（三）加强重点共性应用支撑能力。"),
}
NUMBERS = re.compile(r"\d+(?:[.,]\d+)?[%％]?")


def extract_sections(source):
    sections = {}
    for name, (first, following) in CHAPTERS.items():
        start = source.index(first)
        end = source.index(following, start + len(first)) if following else len(source)
        if not following:
            stop = source.find("\n", start + len(first) + 1)
            end = stop if stop > start else end
        lines = source[start:end].splitlines()
        sentences = []
        for line in lines:
            if re.match(r"^\s*(?:（[一二三四五六七八九十]+）|[一二三四五六七八九十]+、|\d+\.)", line):
                continue
            for sentence in re.findall(r"[^。！？\n]+[。！？]", line):
                sentence = sentence.strip()
                if 30 <= len(sentence) <= 230 and not any(mark in sentence for mark in "；;—"):
                    sentences.append(sentence)
        if len(sentences) < 2:
            raise ValueError(f"Source is missing two policy statements for {name}")
        sections[name] = "\n".join(sentences[:4])
    return sections


def seed(user, source, sections):
    category = genre_catalog.create_category(user, "academic", "公开政策长文测评")["id"]
    library = knowledge_base.create_library(user, category, "academic", "数字政府公开政策原句")["id"]
    items = [("material", {"title": TITLE, "text": "\n".join(sections.values()), "source_note": SOURCE_URL}),
             ("title", {"kind": "title", "text": TITLE, "source_title": TITLE, "source_location": SOURCE_URL}),
             ("word", {"term": "数字政府", "source_title": TITLE, "source_location": SOURCE_URL})]
    for facts in sections.values():
        for sentence in facts.splitlines():
            start = source.index(sentence)
            items.append(("template", {"kind": "body", "text": sentence, "source_title": TITLE,
                                       "source_location": f"{SOURCE_URL} · 快照字符 {start}–{start + len(sentence)}",
                                       "source_excerpt": sentence,
                                       "source_position": {"start": start, "end": start + len(sentence)}}))
    for kind, content in items:
        item = knowledge_base.add_item(user, library, "template" if kind == "title" else kind, content)
        knowledge_base.confirm_item(user, item["id"])
    return category


def check_text(body, own, others):
    source_lines = own.splitlines()
    cross_section = [line for line in others.splitlines() if line not in source_lines and line in body]
    return {"characters": len(re.sub(r"\s+", "", body)), "exact_statements": sum(line in body for line in source_lines),
            "expected_statements": len(source_lines), "cross_section_count": len(cross_section),
            "extra_numeric_tokens": sorted(set(NUMBERS.findall(body)) - set(NUMBERS.findall(own)))}


def evaluate(user, source, sections, settings):
    category = seed(user, source, sections)
    started = perf_counter()
    result = academic_writer.run_write(TITLE, "public_management", "policy_report", sections, [], category_id=category)
    controlled_duration = perf_counter() - started
    validation = source_validation.inspect(user, result["ast"], TITLE, category, "\n".join(sections.values()))
    measurements = {}
    for name, own in sections.items():
        others = "\n".join(facts for chapter, facts in sections.items() if chapter != name)
        written = result["written"][name]
        started = perf_counter()
        try:
            response = llm_writer.get_client().complete(
                [{"role": "system", "content": "按所给已确认原文写一章政策说明，覆盖所给政策要点。保留政策的语气和边界，不补造事实。只输出正文。"},
                 {"role": "user", "content": f"{TITLE}\n本章用途：{name}\n已确认原文\n{own}"}],
                max_tokens=settings.llm_max_tokens, temperature=llm_writer._TEMPERATURE)
            baseline = {"body": response.text, **check_text(response.text, own, others)}
        except LLMError as exc:
            baseline = {"error": exc.code}
        baseline["seconds"] = round(perf_counter() - started, 2)
        measurements[name] = {
            "source_characters": len(own), "baseline": baseline,
            "logicwriter": {"body": written["final_text"], **check_text(written["final_text"], own, others),
                            "complete": written["kb_complete"], "gaps": written["kb_gaps"],
                            "source_trace": trace_check(written, own),
                            "error": (written.get("llm_error") or {}).get("code")},
        }
    return {"chapters": measurements, "controlled_seconds": round(controlled_duration, 2),
            "production_doc_check": {"complete": validation["complete"], "gaps": validation["gaps"],
                                     "source_count": len(validation["source_mapping"])}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--source", type=Path, help="Use a saved UTF-8 text copy of the official document")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if not args.live:
        parser.error("--live is required for sending confirmed public excerpts to the configured model")
    try:
        if args.source or DEFAULT_SOURCE.is_file():
            raw = (args.source or DEFAULT_SOURCE).read_bytes()
        else:
            raw = PublicWeb().fetch(SOURCE_URL).text.encode("utf-8")
        source = raw.decode("utf-8-sig").replace("\r\n", "\n")
        if not source.startswith(TITLE):
            raise ValueError("choose the parsed UTF-8 text of the specified official document")
        sections = extract_sections(source)
    except (OSError, ValueError) as exc:
        parser.error(f"Could not load the public source. Provide a UTF-8 copy with --source. {exc}")
    os.environ["LW_LLM_ENABLED"] = "true"
    os.environ["LW_LLM_MAX_TOKENS"] = "1200"
    get_settings.cache_clear()
    settings = get_settings()
    if not settings.llm_model:
        parser.error("configure a local model connection")
    with tempfile.TemporaryDirectory(prefix="logicwriter-longform-") as directory:
        db.use_temp_db(Path(directory) / "longform.sqlite3")
        db.init_db()
        user = "longform-eval"
        user_repository.create_user(user, user, "disabled-evaluation-login", "member", 100_000)
        token = request_context.set_user_id(user)
        try:
            catalog_seed.ensure_official_catalog()
            prompt_versions.seed_official_prompts()
            report = evaluate(user, source, sections, settings)
        except kb_expression.KBGapError as exc:
            report = {"gate": exc.gaps}
        finally:
            request_context.reset(token)
    report.update(source_url=SOURCE_URL, source_sha256=hashlib.sha256(raw).hexdigest(), configured_model=settings.llm_model,
                  max_tokens=settings.llm_max_tokens, temperature=llm_writer._TEMPERATURE)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for chapter, outcome in report.get("chapters", {}).items():
        print(chapter, json.dumps({arm: {k: v for k, v in outcome[arm].items() if k not in {"body", "gaps"}}
                                   for arm in ("baseline", "logicwriter")}, ensure_ascii=True))
    print("document_complete", report.get("production_doc_check", {}).get("complete"))
    return 0 if "chapters" in report and not any(
        row[arm].get("error") for row in report["chapters"].values() for arm in ("baseline", "logicwriter")) else 1


if __name__ == "__main__":
    raise SystemExit(main())
