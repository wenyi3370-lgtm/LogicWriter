import base64
import io
import zipfile
from xml.etree import ElementTree as ET

import pytest
from fastapi.testclient import TestClient

from app.core import request_context
from app.services import catalog_seed, docx_export, genre_catalog, knowledge_base as kb, source_validation, word_math
from app.services.mtef import UnsupportedFormula


def document(formula="x=a"):
    doc = {"document_type": "media_article", "sections": [
        {"section": sid, "nodes": [{"type": "paragraph", "text": "方法采用访谈法。"}]}
        for sid in ("lead", "body", "closing")]}
    doc["sections"][1]["nodes"] += [
        {"type": "paragraph", "text": "公式见（见式2-1）。"},
        {"type": "formula", "label": "式甲", "artifact": {"formula": formula, "definitions": [
            {"symbol": "x", "meaning": "结果"}, {"symbol": "a", "meaning": "参数"}]}}]
    return doc


@pytest.fixture
def confirmed():
    catalog_seed.ensure_official_catalog()
    uid = request_context.require_user_id()
    cat = genre_catalog.create_category(uid, "media", "原生公式测试")
    lib = kb.create_library(uid, cat["id"], "media", "TEST表达库")
    for kind, text in [("viral_title", "关于【主题】的报道"), ("body", "方法采用【对象】。"),
                       ("body", "公式见（见式2-1）。")]:
        item = kb.add_item(uid, lib["id"], "template", {"kind": kind, "text": text,
                           "source_title": "TEST原文", "source_location": "第1段"})
        kb.confirm_item(uid, item["id"])
    item = kb.add_item(uid, lib["id"], "word", {"term": "访谈法", "source_title": "TEST原文", "source_location": "第1段"})
    kb.confirm_item(uid, item["id"])
    material = kb.add_item(uid, lib["id"], "material", {"title": "TEST公式原文", "source_note": "第1页第1式",
                            "text": "原始公式 x=a。x 表示结果。a 表示参数。"})
    return uid, cat["id"], material["id"]


def test_native_final_requires_current_confirmed_formula_source(confirmed):
    uid, cat, material = confirmed
    doc = document()
    initial = source_validation.validate(uid, doc, "关于访谈法的报道", cat, "访谈法 x=a")
    assert not initial["complete"] and any("公式缺少" in g for g in initial["gaps"])
    kb.confirm_item(uid, material)
    checked = source_validation.validate(uid, doc, "关于访谈法的报道", cat, "访谈法")
    assert checked["complete"], checked["gaps"]
    mapped = checked["formula_mapping"][0]
    assert mapped["material_id"] == material and mapped["end"] - mapped["start"] == 3
    result = docx_export.export_docx(doc, "final", title_text="关于访谈法的报道", validation_id=checked["validation_id"])
    assert result["compliance"]["is_compliant_final"]
    assert result["compliance"]["formulas"]["native_word_objects"] == 1
    with zipfile.ZipFile(io.BytesIO(base64.b64decode(result["docx"]))) as archive:
        assert "附录：公式来源" in archive.read("word/document.xml").decode()
    assert not source_validation.for_export("other-user", doc, "关于访谈法的报道", checked["validation_id"])["complete"]


    other_cat = genre_catalog.create_category(uid, "media", "另一个类别")
    other = source_validation.inspect(uid, doc, "关于访谈法的报道", other_cat["id"], "访谈法 x=a")
    assert not other["complete"] and not other["formula_mapping"]
    original_library = kb._get_item(uid, material)["payload"]["library_id"]
    other = source_validation.inspect(uid, doc, "关于访谈法的报道", other_cat["id"], "访谈法 x=a", [original_library])
    assert not other["complete"] and not other["formula_mapping"]  # expression-library opt-in cannot import category facts
    kb.update_item(uid, material, {"text": "原文已修改，不包含旧公式。"})
    assert not source_validation.for_export(uid, doc, "关于访谈法的报道", checked["validation_id"])["complete"]


def test_meaning_from_another_variable_cannot_be_reassigned(confirmed):
    uid, cat, material = confirmed
    kb.confirm_item(uid, material)
    doc = document()
    doc['sections'][1]['nodes'][-1]['artifact']['definitions'][0]['meaning'] = '参数'
    result = source_validation.validate(uid, doc, '关于访谈法的报道', cat, '访谈法')
    assert not result['complete']
    assert any('对应的原文定义' in gap for gap in result['gaps'])


def test_format_change_and_missing_variable_definitions_block_final(confirmed):
    uid, cat, material = confirmed
    kb.confirm_item(uid, material)
    doc = document()
    checked = source_validation.validate(uid, doc, "关于访谈法的报道", cat, "访谈法")
    switched = source_validation.for_export(uid, doc, "关于访谈法的报道", checked["validation_id"], "mathtype")
    assert not switched["complete"] and "格式已变更" in switched["gaps"][0]
    doc["sections"][1]["nodes"][-1]["artifact"]["definitions"] = []
    result = source_validation.inspect(uid, doc, "关于访谈法的报道", cat, "访谈法")
    assert not result["complete"] and any("变量" in g for g in result["gaps"])


def test_native_export_does_not_call_mathtype_and_has_no_ole_or_images(monkeypatch):
    def forbidden(*a, **k):
        raise AssertionError("Native export must not require MathType")
    monkeypatch.setattr("app.services.mathtype_ole.build_object", forbidden)
    doc = document(r"\frac{x_1^2}{\sqrt{a}}")
    doc["sections"][0]["nodes"][0]["text"] = "行内 $x_1^2$。"
    result = docx_export.export_docx(doc)
    with zipfile.ZipFile(io.BytesIO(base64.b64decode(result["docx"]))) as archive:
        assert not any(n.startswith(("word/media/", "word/embeddings/")) for n in archive.namelist())
        root = ET.fromstring(archive.read("word/document.xml"))
    ns = {"m": word_math.NAMESPACE}
    assert len(root.findall(".//m:oMath", ns)) == 2
    for tag in ("sSubSup", "f", "rad"):
        assert root.find(".//m:" + tag, ns) is not None
    assert not result["compliance"]["is_compliant_final"]  # review is always review


@pytest.mark.parametrize("formula", [r"\unknown{x}", r"\frac{x}", "x_{", "x__2", "", "x" * 4001])
def test_unsupported_or_malformed_formulas_are_not_claimed_converted(formula):
    with pytest.raises(UnsupportedFormula):
        word_math.equation(formula)
    result = docx_export.export_docx(document(formula))
    assert result["compliance"]["formulas"]["pending"] == 1
    assert result["compliance"]["formulas"]["status"] == "incomplete"


def test_export_api_defaults_to_native_and_rejects_unknown_format():
    from app.main import app
    with TestClient(app) as client:
        response = client.post("/api/v1/export/docx", json={"ast": document()})
        assert response.status_code == 200
        assert response.json()["compliance"]["formulas"]["format"] == "word_native"
        assert client.post("/api/v1/export/docx", json={"ast": document(), "formula_format": "image"}).status_code == 422
        assert client.post("/api/v1/export/docx", json={"ast": document(), "mode": "final"}).status_code == 409
