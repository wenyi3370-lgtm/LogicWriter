"""Recompute provenance from current text and owned, confirmed KB entries.

Validation records are immutable input snapshots, never client-issued passes.
Every export checks ownership, document hash and the current KB again.
"""
import hashlib
import json
import re
import uuid

from app.repositories import workspace_repository as store
from app.services import (document_evidence, document_structure, genre_catalog, genre_pack,
                          kb_expression, knowledge_base, linter, word_math)
from app.services.kb_extraction import source_sentences
from app.services.formula_compliance import formula_needs
from app.services.mtef import UnsupportedFormula


def digest(doc: dict, title: str) -> str:
    return hashlib.sha256(json.dumps([doc, title], sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def check_text(user_id: str, category_id: str, text: str, facts: str = "",
               kind: str = "body", extra_library_ids: list | None = None,
               other_section_facts: tuple[str, ...] = ()) -> dict:
    genre_catalog.get_category(user_id, category_id)
    context = knowledge_base.confirmed_context(user_id, category_id, extra_library_ids)
    templates = kb_expression.select_templates(context["templates"], kind)
    templates = kb_expression.templates_for_section(templates, facts, other_section_facts)
    numbered = [{**t, "number": n} for n, t in enumerate(templates, 1)]
    lines = []
    for _, _, sentence in source_sentences(text.strip()):
        if not sentence.strip():
            continue
        # Prefer a template whose slots are supported, rather than a broad template
        # that happens to match the same string.
        matches = [t for t in numbered if kb_expression.match_template(sentence.strip(), t["text"]) is not None]
        chosen = next((t for t in matches if all(v in facts for v in
                      kb_expression.match_template(sentence.strip(), t["text"]).values())), None)
        lines.append(f"T{(chosen or matches[0])['number']}: {sentence.strip()}" if matches else sentence.strip())
    result = kb_expression.parse_controlled_output(
        "\n".join(lines), numbered, context["words"], context["libraries"], facts_text=facts,
    )
    if not context["words"]:
        result["gaps"].append("缺少已确认词语")
        result["complete"] = False
    return result


def inspect(user_id: str, doc: dict, title: str, category_id: str, facts: str,
            extra_library_ids: list | None = None, formula_format="word_native") -> dict:
    if formula_format not in {"word_native", "mathtype"}:
        raise ValueError("未知公式交付格式")
    if (not isinstance(doc.get("sections"), list) or not isinstance(doc.get("citations", []), list) or any(
            not isinstance(s, dict) or not isinstance(s.get("section"), str) or not isinstance(s.get("nodes"), list) or any(
                not isinstance(n, dict) or not isinstance(n.get("text", ""), str) or
                not isinstance(n.get("artifact", {}), dict) or not isinstance(n.get("citation_evidence", []), list)
                for n in s["nodes"])
            for s in doc["sections"])):
        raise ValueError("稿件 AST 章节与节点格式不正确。")
    category = genre_catalog.get_category(user_id, category_id)
    expected_genre = {"academic_paper": "academic", "policy_report": "academic",
                      "media_article": "media", "institution_publicity": "institutional"}.get(doc.get("document_type"))
    if expected_genre != category["genre_id"]:
        raise ValueError("文体与细分类不一致。")
    pack = genre_pack.load_pack(doc["document_type"])
    gaps, mapping = [], []
    formula_mapping = []
    context = knowledge_base.confirmed_context(user_id, category_id, extra_library_ids)
    material_libraries = {library["id"] for library in knowledge_base.list_libraries(user_id)
                          if library["category_id"] == category_id}
    materials = [m for m in context["materials"] if m["library_id"] in material_libraries]
    artifact_mapping, transition_checks = [], []
    def check_formula(formula, definitions, location):
        try:
            word_math.equation(formula)
        except UnsupportedFormula as exc:
            gaps.append(f"{location}：{exc}")
            return
        material = next((m for m in context["materials"] if m["library_id"] in material_libraries and
                         formula in m.get("text", "") and
                         m.get("title") and (m.get("source_note") or m.get("source_snapshot"))), None)
        if not material:
            gaps.append(f"{location}公式缺少当前授权库中已确认、可定位的原始资料")
            return
        position = material["text"].index(formula)
        formula_mapping.append({"document_location": location, "formula": formula,
                                "material_id": material["item_id"], "library_id": material["library_id"],
                                "source_document": material["title"], "start": position,
                                "end": position + len(formula), "source_note": material.get("source_note", ""),
                                "source_hash": hashlib.sha256(material["text"].encode()).hexdigest(),
                                "basis": "user_confirmed_material", "definition_sources": []})
        definitions = definitions or []
        covered = "".join(str(d.get("symbol", "")) for d in definitions)
        from xml.etree import ElementTree as ET
        root = ET.fromstring(word_math.equation(formula))
        ns = {"m": word_math.NAMESPACE}
        symbols = "".join(run.find("m:t", ns).text or "" for run in root.findall(".//m:r", ns)
                          if run.find('m:rPr/m:sty', ns).get('{'+word_math.NAMESPACE+'}val') == "i")
        if any(ch.isalpha() and ch not in covered for ch in symbols):
            gaps.append(f"{location}公式变量尚未完整登记定义")
        for definition in definitions:
            if (not definition.get("symbol") or definition["symbol"] not in formula or
                    not definition.get("meaning") or definition["meaning"] not in material["text"]):
                gaps.append(f"{location}公式变量定义缺少原文依据")
                continue
            symbol, meaning = definition["symbol"], definition["meaning"]
            # Both words occurring somewhere is insufficient: the source must
            # associate this symbol with this meaning, not another variable's.
            association = re.search(r"(?<![A-Za-z0-9_α-ωΑ-Ω])" + re.escape(symbol) +
                                    r"(?![A-Za-z0-9_α-ωΑ-Ω])\s*(?:表示|代表|为|：|:|=|\t|\|)\s*" +
                                    re.escape(meaning), material["text"])
            if not association:
                gaps.append(f"{location}公式符号与含义缺少对应的原文定义")
            else:
                formula_mapping[-1]["definition_sources"].append({"symbol": symbol, "meaning": meaning,
                    "start": association.start(), "end": association.end(), "quote": association.group()})
    kind = {"academic": "title", "media": "viral_title", "institutional": "institution_title"}[category["genre_id"]]
    def add(text, purpose, location):
        purpose = purpose or kind
        text = re.sub(r"\[\d+\]", "", text)
        parsed = check_text(user_id, category_id, text, facts, purpose, extra_library_ids)
        gaps.extend(f"{location}：{g}" for g in parsed["gaps"])
        if not parsed["complete"] and not parsed["gaps"]:
            gaps.append(f"{location}缺少已确认原句式或必要内容")
        for item in parsed["source_mapping"]:
            mapping.append({**item, "document_location": location, "sentence_id": len(mapping) + 1})
        issues = linter.lint_text(text, "general_academic", "", [], language_rules=genre_pack.language_rules(pack))["issues"]
        literal_source = any(text and text in m["text"] and m.get("title") and
                             (m.get("source_note") or m.get("source_snapshot")) for m in materials)
        gaps.extend(f"{location}：{i['message']}" for i in issues if i.get("type") in {"punctuation", "fabrication"}
                    and not (i.get("rule_id") == "punctuation:quotation_marks" and literal_source))
        return parsed["complete"]
    add(title, kind, "标题")
    present = {s.get("section") for s in doc.get("sections", []) if s.get("nodes")}
    section_ids = [s.get("section") for s in doc["sections"]]
    if len(section_ids) != len(set(section_ids)):
        gaps.append("稿件含重复章节")
    for required in genre_pack.structure(pack):
        if required not in present:
            gaps.append(f"缺少必要章节 {required}")
    chapters = [s.get("section") for s in doc["sections"] if s.get("section") != "abstract"]
    for section in doc.get("sections", []):
        sid = section.get("section", "")
        if section.get("title"):
            add(section["title"], kind, f"{sid}/标题")
        elif category["genre_id"] == "academic":
            gaps.append(f"{sid}缺少有来源的章节标题")
        if sid not in genre_pack.structure(pack):
            gaps.append(f"未知章节 {sid}")
        if not any(n.get("type") == "paragraph" and n.get("text", "").strip() for n in section["nodes"]):
            gaps.append(f"{sid}缺少必要正文")
        structure_gaps, transitions, lines = document_structure.inspect_section(
            section, chapters.index(sid) + 1 if sid != "abstract" else 0,
            category["genre_id"] == "academic" and sid != "abstract", add)
        gaps.extend(structure_gaps)
        transition_checks.extend(transitions)
        transition_locations = {loc for t in transitions for loc in t["source_locations"]}
        for text, heading, where in lines:
            if not heading and where not in transition_locations:
                add(text, "abstract" if sid == "abstract" else "body", where)
        for n, node in enumerate(section.get("nodes", []), 1):
            location = f"{sid}/节点{n}"
            if node.get("type") == "paragraph":
                if formula_format == "word_native":
                    for need in formula_needs({"sections": [{"nodes": [node]}]}):
                        try:
                            expression = word_math.inline_expression(need["formula"])
                            check_formula(expression, node.get("formula_definitions", []), location)
                        except UnsupportedFormula as exc:
                            gaps.append(f"{location}：{exc}")
            elif node.get("type") in {"figure", "table"}:
                artifact = node.get("artifact") or {}
                add(artifact.get("title", ""), node["type"] + "_caption", location + "/题名")
                try:
                    artifact_mapping.append({**document_evidence.artifact(node, materials), "document_location": location})
                except (ValueError, TypeError, KeyError, ImportError) as exc:
                    gaps.append(f"{location}图表内容及来源：{exc}")
            elif node.get("type") == "formula":
                if formula_format == "mathtype":
                    gaps.append(f"{location}尚无该公式的 MathType 应用打开编辑验收")
                else:
                    artifact = node.get("artifact") or {}
                    check_formula(artifact.get("formula", ""), artifact.get("definitions", []), location)
            else:
                gaps.append(f"{location}产物内容及来源尚未完成核对")
    citation_gaps, citation_mapping = document_evidence.citations(doc, materials)
    gaps.extend(citation_gaps)
    if formula_format == "mathtype" and formula_needs(doc):
        gaps.append("公式尚未逐个完成 MathType 应用打开和编辑验收，包含行内公式")
    # An abstract needs evidence for each of the five agreed components.
    if "abstract" in present:
        roles = {i.get("abstract_role") for i in knowledge_base.confirmed_context(user_id, category_id)["templates"]
                 if any(m["template_id"] == i["item_id"] for m in mapping)}
        for role in ("background", "object", "method", "conclusions", "contribution"):
            if role not in roles:
                gaps.append(f"摘要缺少已登记依据 {role}")
    return {"complete": bool(mapping) and not gaps, "gaps": gaps, "source_mapping": mapping,
            "formula_mapping": formula_mapping, "formula_format": formula_format,
            "artifact_mapping": artifact_mapping, "citation_mapping": citation_mapping,
            "transition_checks": transition_checks}


def validate(user_id: str, doc: dict, title: str, category_id: str, facts: str,
             extra_library_ids: list | None = None, formula_format="word_native") -> dict:
    result = inspect(user_id, doc, title, category_id, facts, extra_library_ids, formula_format)
    record_id = "kbv_" + uuid.uuid4().hex
    store.put("kb_validation", record_id,
              {"hash": digest(doc, title), "category_id": category_id, "facts": facts,
               "extra_library_ids": extra_library_ids or [], "formula_format": formula_format,
               "result": result}, user_id=user_id)
    return {"validation_id": record_id, **result}


def for_export(user_id: str, doc: dict, title: str, validation_id: str, formula_format="word_native") -> dict:
    record = store.get("kb_validation", validation_id, user_id=user_id) if validation_id else None
    if not record or record["payload"]["hash"] != digest(doc, title):
        return {"complete": False, "gaps": ["缺少本用户当前稿件的服务端来源检查，正文编辑后须重新检查"],
                "source_mapping": []}
    data = record["payload"]
    if formula_needs(doc) and data.get("formula_format", "mathtype") != formula_format:
        return {"complete": False, "gaps": ["公式交付格式已变更，请重新执行当前稿件检查"], "source_mapping": []}
    return inspect(user_id, doc, title, data["category_id"], data["facts"], data["extra_library_ids"], formula_format)
