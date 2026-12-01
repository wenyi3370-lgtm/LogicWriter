"""Security and actual output regressions. All records use conftest's temporary DB."""
import base64
import copy
import io
import zipfile
from xml.etree import ElementTree as ET

import pytest

from app.core import request_context
from app.services import (artifact_engine, catalog_seed, document_evidence, document_images, document_structure,
                          docx_export, genre_catalog, knowledge_base as kb, source_validation, word_math)
from app.services.mtef import UnsupportedFormula


@pytest.fixture
def package():
    catalog_seed.ensure_official_catalog()
    uid = request_context.require_user_id()
    cat = genre_catalog.create_category(uid, "media", "复杂稿件测试")
    lib = kb.create_library(uid, cat["id"], "media", "TEST资料")
    def save(kind, content):
        item = kb.add_item(uid, lib["id"], kind, content)
        kb.confirm_item(uid, item["id"])
        return item["id"]
    quote = "服务内容来自原始资料"
    body = quote + "。"
    for kind, text in [("viral_title", "资料报道"), ("body", body), ("body", "请见（见图2-1）（见表2-1）。"),
                       ("table_caption", "原始数据"), ("figure_caption", "原始数据")]:
        save("template", {"text": text, "kind": kind, "source_title": "TEST原始资料", "source_location": "第1段"})
    save("word", {"term": "服务", "source_title": "TEST原始资料", "source_location": "第1段"})
    table = artifact_engine.render_table("原始数据", ["类别", "数值"], [["甲", "1"], ["乙", "2"]])["artifact"]
    figure = artifact_engine.render_bar_figure("原始数据", ["甲", "乙"], [1, 2])["artifact"]
    table_text = document_evidence.table_text(table)
    chart_text = "category\tvalue\n甲\t1.0\n乙\t2.0"
    text = quote + "\n" + table_text + "\n" + chart_text
    material = save("material", {"title": "TEST原始资料", "text": text, "source_note": "TEST第1页"})
    for payload, snippet in [(table, table_text), (figure, chart_text)]:
        start = text.index(snippet)
        payload["source"] = {"material_id": material, "start": start, "end": start + len(snippet)}
    doc = {"document_type": "media_article", "sections": [
        {"section": s, "nodes": [{"type": "paragraph", "text": body}]} for s in ("lead", "body", "closing")],
        "citations": [{"id": 1, "title": "TEST原始资料", "material_id": material}]}
    doc["sections"][1]["nodes"][0] = {"type": "paragraph", "text": quote + "[1]。",
        "citation_evidence": [{"citation_id": 1, "quote": quote, "start": 0, "end": len(quote)}]}
    doc["sections"][1]["nodes"] += [{"type": "paragraph", "text": "请见（见图2-1）（见表2-1）。"},
        {"type": "table", "label": "数据表", "artifact": table}, {"type": "figure", "label": "数据图", "artifact": figure}]
    return uid, cat["id"], material, doc


def check(package):
    uid, cat, _, doc = package
    return source_validation.validate(uid, doc, "资料报道", cat, "")


def test_complex_final_contains_real_image_and_exact_evidence(package):
    result = check(package)
    assert result["complete"], result["gaps"]
    assert len(result["artifact_mapping"]) == 2 and len(result["citation_mapping"]) == 1
    assert not result["citation_mapping"][0]["independent_fact_verified"]
    exported = docx_export.export_docx(package[3], "final", title_text="资料报道", validation_id=result["validation_id"])
    assert exported["compliance"]["is_compliant_final"]
    with zipfile.ZipFile(io.BytesIO(base64.b64decode(exported["docx"]))) as archive:
        assert archive.read("word/media/figure1.png").startswith(b"\x89PNG")
        root = ET.fromstring(archive.read("word/document.xml"))
        assert len(root.findall('.//{http://schemas.openxmlformats.org/wordprocessingml/2006/main}drawing')) == 1
        assert "literal_quote_and_metadata" in archive.read("word/document.xml").decode()


@pytest.mark.parametrize("change", ["title", "claim", "position", "undefined", "uncited", "duplicate", "second_claim"])
def test_citation_cannot_authorize_wrong_claim_or_metadata(package, change):
    doc = package[3]
    entry, node = doc["citations"][0], doc["sections"][1]["nodes"][0]
    if change == "title":
        entry["title"] = "虚构标题"
    elif change == "claim":
        node["text"] = "完全无关论断[1]。"
    elif change == "position":
        node["citation_evidence"][0]["start"] = 1
    elif change == "undefined":
        doc["citations"] = []
    elif change == "uncited":
        node["text"] = "服务内容来自原始资料。"
    elif change == "duplicate":
        doc["citations"].append(copy.deepcopy(entry))
    else:
        node["text"] += "无关论断[1]。"
    assert not check(package)["complete"]


@pytest.mark.parametrize("change", ["data", "svg", "position", "cross_user", "cross_category", "pending"])
def test_artifact_source_rechecked_and_isolated(package, change):
    uid, cat, material, doc = package
    figure = doc["sections"][1]["nodes"][-1]["artifact"]
    if change == "data":
        figure["values"][0] = 999
    elif change == "svg":
        figure["svg"] = figure["svg"].replace("#4C78A8", "#FF0000")
    elif change == "position":
        figure["source"]["start"] = 0
    elif change == "pending":
        kb.update_item(uid, material, {"title": "TEST原始资料", "text": "已变更", "source_note": "TEST"})
    else:
        owner = uid if change == "cross_category" else "another-owner"
        lib = kb.create_library(owner, "another-category", "media", "别的库")
        item = kb.add_item(owner, lib["id"], "material", {"title": "别的资料", "text": "原始资料", "source_note": "TEST"})
        kb.confirm_item(owner, item["id"])
        figure["source"]["material_id"] = item["id"]
    assert not source_validation.inspect(uid, doc, "资料报道", cat, "")["complete"]


def test_export_rechecks_source_after_validation(package):
    result = check(package)
    uid, _, material, doc = package
    kb.update_item(uid, material, {"title": "已修改", "text": "数据已修改"})
    with pytest.raises(ValueError):
        docx_export.export_docx(doc, "final", title_text="资料报道", validation_id=result["validation_id"])


def test_literal_quotation_requires_actual_current_material(package):
    uid, _, material, doc = package
    original = kb._get_item(uid, material)["payload"]
    content = original["content"]
    quote = '引文保留“数字政府”。'
    item = kb.add_item(uid, original["library_id"], "template", {"kind": "body", "text": quote,
                        "source_title": "TEST原始资料", "source_location": "第1页"})
    kb.confirm_item(uid, item["id"])
    doc["sections"][0]["nodes"][0]["text"] = quote
    assert any("引号" in g for g in check(package)["gaps"])
    kb.update_item(uid, material, {**content, "text": content["text"] + '\n' + quote})
    kb.confirm_item(uid, material)
    assert check(package)["complete"]


def test_citation_doi_and_year_use_actual_parent_metadata(package):
    uid, _, material, doc = package
    content = kb._get_item(uid, material)["payload"]["content"]
    kb.update_item(uid, material, {**content, "source_snapshot": {"bibliographic_metadata": {
        "title": "TEST原始资料", "external_id": "10.1234/Example", "published_at": "2022-06-23", "authors": ["作者甲"]}}})
    kb.confirm_item(uid, material)
    doc["citations"][0].update({"year": 2022, "doi": "https://doi.org/10.1234/example", "authors": ["作者甲"]})
    assert check(package)["complete"]
    doc["citations"][0]["doi"] = "10.1234/another"
    assert not check(package)["complete"]


@pytest.mark.parametrize("svg", [
    '<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"><image href="file:///x"/></svg>',
    '<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"><rect fill="url(http://localhost/x)"/></svg>',
    '<svg xmlns="http://www.w3.org/2000/svg" width="100000" height="10"/>',
    '<!DOCTYPE svg [<!ENTITY x SYSTEM "file:///x">]><svg/>',
    '<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"><script>bad</script></svg>',
])
def test_svg_resources_and_unbounded_images_rejected(svg):
    with pytest.raises(ValueError):
        document_images.render(svg)


def test_invalid_image_review_is_explicit_not_final(package):
    doc = package[3]
    doc["sections"][1]["nodes"][-1]["artifact"]["svg"] = ""
    result = docx_export.export_docx(doc)
    assert any(p["type"] == "image_not_embedded" for p in result["problems"])
    assert not result["compliance"]["is_compliant_final"]


def test_heading_levels_transitions_and_numbering():
    calls = []
    def add(text, kind, where):
        calls.append((text, kind, where))
        return True
    section = {"section": "method", "nodes": [{"type": "paragraph", "text":
        "章的过渡段。\n1.1 一级子节\n节的过渡段。\n1.1.1 二级子节\n（1）项目甲\n（2）项目乙\n正文。"}]}
    gaps, transitions, _ = document_structure.inspect_section(section, 1, True, add)
    assert not gaps
    assert len(transitions) == 2 and all(t["source_checked"] for t in transitions)
    assert [c[1] for c in calls].count("transition") == 2
    assert [c[1] for c in calls].count("title") == 4
    section["nodes"][0]["text"] = "1.1 一级子节\n1.1.1 二级子节\n（2）项目乙\n1.1.1.1 错误层级"
    gaps, _, _ = document_structure.inspect_section(section, 1, True, add)
    assert any("过渡段" in g for g in gaps) and any("顺序编号" in g for g in gaps)
    assert any("不能使用" in g for g in gaps)


@pytest.mark.parametrize("text,tag", [
    (r"\sum_{i=1}^{n}{x_i}", "nary"), (r"\int_0^1{x^2 dx}", "nary"),
    (r"A=\begin{bmatrix}a&b\\c&d\end{bmatrix}", "m"),
    (r"\begin{pmatrix}\frac{a}{b}&0\\0&\sqrt{x}\end{pmatrix}", "d"),
    (r"\begin{matrix}a&\begin{matrix}b&c\end{matrix}\end{matrix}", "m"),
])
def test_complex_formulas_are_structured_native_objects(text, tag):
    root = ET.fromstring(word_math.equation(text))
    assert root.find('.//{' + word_math.NAMESPACE + '}' + tag) is not None


@pytest.mark.parametrize("text", [r"\begin{matrix}a&b\\c\end{matrix}", r"\int_0^1", r"\sum_1_2{x}",
                                    r"\begin{matrix}a\end{bmatrix}", r"\begin{matrix}&a\end{matrix}"])
def test_incomplete_complex_formula_still_rejected(text):
    with pytest.raises(UnsupportedFormula):
        word_math.equation(text)
