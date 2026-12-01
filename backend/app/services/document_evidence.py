"""Current, owned material evidence for artifacts and literal citations.

These checks establish exact source correspondence, not independent truth or a
claim that an entire paper was read. Client verification flags have no effect.
"""
import hashlib
import json
import re

from app.services import artifact_engine, document_images


def table_text(artifact):
    headers, rows = artifact.get("headers"), artifact.get("rows")
    if (not isinstance(headers, list) or not headers or len(headers) > 100 or
            not isinstance(rows, list) or not rows or len(rows) > 1000 or
            any(not isinstance(row, list) or len(row) != len(headers) for row in rows)):
        raise ValueError("表格须有表头和规则数据行，最多 100 列、1000 行")
    if any(not isinstance(v, (str, int, float)) or isinstance(v, bool) or
           any(c in str(v) for c in "\t\r\n") for row in [headers, *rows] for v in row):
        raise ValueError("表格单元须为文字或数值，不能含制表符和换行")
    return "\n".join("\t".join(map(str, row)) for row in [headers, *rows])


def located(materials, reference, expected=None):
    if not isinstance(reference, dict):
        raise ValueError("缺少原始资料和具体字符位置")
    material = next((m for m in materials if m["item_id"] == reference.get("material_id")), None)
    if not material or not material.get("title") or not (material.get("source_note") or material.get("source_snapshot")):
        raise ValueError("原始资料未确认、不属于当前细分类或缺少来源")
    start, end = reference.get("start"), reference.get("end")
    text = material["text"]
    if type(start) is not int or type(end) is not int or not 0 <= start < end <= len(text):
        raise ValueError("来源字符位置无效")
    quote = text[start:end]
    if expected is not None and quote != expected:
        raise ValueError("当前原文与采用内容不一致")
    return material, {"material_id": material["item_id"], "library_id": material["library_id"],
                      "source_document": material["title"], "source_note": material.get("source_note", ""),
                      "source_url": material.get("source_url", ""), "start": start, "end": end,
                      "quote": quote, "source_hash": hashlib.sha256(text.encode()).hexdigest()}


def artifact(node, materials):
    payload = node.get("artifact") or {}
    kind = node["type"]
    if kind == "table":
        expected = table_text(payload)
    elif payload.get("figure_kind") == "bar":
        regenerated = artifact_engine.render_bar_figure(payload.get("title", ""), payload.get("categories", []),
                                                        payload.get("values", []), payload.get("unit", ""))["artifact"]
        if payload.get("svg") != regenerated["svg"]:
            raise ValueError("图像与当前登记数据不一致")
        expected = table_text({"headers": ["category", "value"],
                               "rows": [[cat, str(float(value))] for cat, value in
                                        zip(payload["categories"], payload["values"])]})
    else:
        expected = payload.get("svg", "")
    _, evidence = located(materials, payload.get("source"), expected)
    if kind == "figure":
        document_images.render(payload.get("svg", ""))
    evidence.update({"type": kind, "artifact_hash": hashlib.sha256(json.dumps(
        {k: v for k, v in payload.items() if k != "source"}, sort_keys=True, ensure_ascii=False).encode()).hexdigest(),
                     "check": "exact_source_content"})
    return evidence


def citations(doc, materials):
    gaps, mappings, entries = [], [], {}
    for entry in doc.get("citations") or []:
        if not isinstance(entry, dict) or type(entry.get("id")) is not int or entry["id"] < 1:
            gaps.append("参考文献编号无效")
            continue
        cid = entry["id"]
        if cid in entries:
            gaps.append(f"参考文献编号重复 [{cid}]")
        entries[cid] = entry
    used = set()
    for section in doc["sections"]:
        for index, node in enumerate(section["nodes"], 1):
            if node.get("type") != "paragraph":
                continue
            text = node.get("text", "")
            for match in re.finditer(r"\[(\d+)\]", text):
                cid = int(match[1])
                used.add(cid)
                entry = entries.get(cid)
                if not entry:
                    gaps.append(f"正文引用 [{cid}] 缺少参考文献")
                    continue
                try:
                    claims = [e for e in node.get("citation_evidence", []) if e.get("citation_id") == cid]
                    # Every marker is bound to its preceding literal claim, so one
                    # valid quotation cannot authorize unrelated occurrences.
                    claim = next((e for e in claims if e.get("quote") and text[:match.start()].endswith(e["quote"])), None)
                    if not claim:
                        raise ValueError("每处引用须紧随有原文依据的保真引语")
                    material, evidence = located(materials, {**claim, "material_id": entry.get("material_id")}, claim["quote"])
                    snapshot = material.get("source_snapshot") or {}
                    metadata = snapshot.get("bibliographic_metadata") or snapshot
                    title = metadata.get("title") or material["title"]
                    if not entry.get("title") or entry["title"] != title:
                        raise ValueError("书目标题与已确认资料不一致")
                    canonical = {**metadata}
                    canonical["year"] = str(metadata.get("year") or metadata.get("published_at", "")[:4])
                    identifier = str(metadata.get("doi") or metadata.get("external_id", ""))
                    identifier = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", identifier, flags=re.I)
                    canonical["doi"] = identifier.lower() if re.fullmatch(r"10\.\d{4,9}/\S+", identifier) else ""
                    for key in ("authors", "year", "doi", "url", "publication"):
                        value = entry.get(key)
                        if key == "year" and value:
                            value = str(value)
                        if key == "doi" and value:
                            value = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", str(value), flags=re.I).lower()
                        if value and value != canonical.get(key):
                            raise ValueError(f"书目字段 {key} 没有一致的原始依据")
                    evidence.update({"citation_id": cid, "title": title, "document_location": f"{section['section']}/节点{index}",
                                     "check": "literal_quote_and_metadata", "independent_fact_verified": False})
                    mappings.append(evidence)
                except (ValueError, TypeError, KeyError) as exc:
                    gaps.append(f"引用 [{cid}]：{exc}")
    gaps.extend(f"参考文献 [{cid}] 未在正文引用" for cid in entries.keys() - used)
    return gaps, mappings
