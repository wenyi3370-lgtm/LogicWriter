"""Current-document provenance regressions. Every fixture uses the temporary database."""
import pytest

from app.core import request_context
from app.services import (academic_writer, catalog_seed, docx_export, genre_catalog, kb_expression,
                          knowledge_base, llm_writer, pipeline, prompt_versions, source_validation)


def test_unmatched_words_never_complete():
    result = kb_expression.parse_controlled_output(
        "T1: 本研究采用访谈法。",
        [{"number": 1, "text": "本研究采用【方法】。"}],
        [{"term": "访谈法"}], [], facts_text="访谈法",
    )
    assert result["complete"] is False
    assert result["gaps"]


def test_arbitrary_ast_cannot_be_compliant():
    doc = {"document_type": "academic_paper", "sections": [
        {"section": "introduction", "nodes": [{"type": "paragraph", "text": "无来源正文。"}]}]}
    assert not docx_export.export_docx(doc)["compliance"]["is_compliant_final"]
    with pytest.raises(ValueError):
        docx_export.export_docx(doc, mode="final")


def test_new_generation_requires_category():
    with pytest.raises(ValueError, match="细分类"):
        pipeline.run_section_chain("测试主题", "introduction", "public_management", "", [])


def test_multichapter_writer_does_not_use_a_literal_from_another_chapter(monkeypatch):
    uid = request_context.require_user_id()
    catalog_seed.ensure_official_catalog()
    prompt_versions.seed_official_prompts()
    category = genre_catalog.create_category(uid, "academic", "政策长文测试")["id"]
    library = knowledge_base.create_library(uid, category, "academic", "公开表达")["id"]
    sections = {"background": "原有政务窗口设在市政服务中心。", "measures": "申请人可以使用统一门户提交材料。"}
    for kind, item in [("template", {"kind": "body", "text": text}) for text in sections.values()] + [
        ("word", {"term": "政务窗口"}),
    ]:
        entry = knowledge_base.add_item(uid, library, kind, {**item, "source_title": "公开材料",
                                                              "source_location": "原文第 1 段"})
        knowledge_base.confirm_item(uid, entry["id"])
    def draft(topic, chapter, facts, hits, **kwargs):
        assert facts == sections[chapter]
        assert facts in kwargs["kb_block"]
        assert all(other not in kwargs["kb_block"] for other in sections.values() if other != facts)
        assert [hit["phrase"] for hit in hits] == [facts]
        return {"source": "llm", "text": "T1: " + facts}
    monkeypatch.setattr(llm_writer, "write_draft", draft)
    result = academic_writer.run_write("便民窗口", "public_management", "policy_report", sections, [], category_id=category)
    assert {name: row["final_text"] for name, row in result["written"].items()} == sections
    assert all(row["kb_complete"] for row in result["written"].values())
    saved_chapter = source_validation.check_text(uid, category, sections["measures"], sections["background"],
                                                  other_section_facts=(sections["measures"],))
    assert not saved_chapter["complete"]


def test_new_custom_category_inherits_genre_and_reaches_kb_check():
    uid = request_context.require_user_id()
    catalog_seed.ensure_official_catalog()
    prompt_versions.seed_official_prompts()
    category = genre_catalog.create_category(uid, "academic", "自建学术细分类")
    cid = category["id"]
    parent = prompt_versions.active_prompt(uid, "genre", "academic")["official"]
    assert prompt_versions.active_prompt(uid, "category", cid)["active"] == parent
    assert prompt_versions.save_user_copy(uid, "category", cid, "自建类别偏好")["using_user_copy"]
    assert prompt_versions.restore_default(uid, "category", cid)["active"] == parent
    with pytest.raises(kb_expression.KBGapError, match="没有已确认"):
        pipeline.run_section_chain("测试主题", "results", "public_management", "", [], category_id=cid)


def test_fixed_expression_has_actual_template_source_record():
    result = kb_expression.parse_controlled_output(
        "T1: 本研究采用访谈法。",
        [{"number": 1, "text": "本研究采用【方法】。", "item_id": "test-template",
          "library_id": "test-library", "source_title": "TEST原文", "source_location": "第1页第2段"}],
        [{"term": "访谈法"}], [{"id": "test-library", "version": 1}], facts_text="访谈法",
    )
    assert result["complete"]
    mapping = result["source_mapping"][0]
    assert mapping["status"] == "matched" and not mapping["unmatched_words"]
    assert mapping["fixed_expression_sources"][0]["text"] == "本研究采用"
    assert mapping["fixed_expression_sources"][0]["template_id"] == "test-template"


def test_fact_slot_cannot_swallow_additional_sentences():
    result = kb_expression.parse_controlled_output(
        "T1: 研究对象为平台。另行编造一句。",
        [{"number": 1, "text": "研究对象为【对象】。", "item_id": "test",
          "source_title": "TEST原文", "source_location": "第1段"}], [], [],
        facts_text="平台。另行编造一句",
    )
    assert not result["complete"] and result["source_mapping"][0]["unverified_slots"]


@pytest.mark.parametrize("text", ["公式为 $y=x+1$。", "公式为 \\(y=x+1\\)。", "计算 X = a + b。"])
def test_inline_formula_is_pending_in_review(text):
    doc = {"document_type": "academic_paper", "sections": [
        {"section": "method", "nodes": [{"type": "paragraph", "text": text}]}]}
    result = docx_export.export_docx(doc)
    assert result["compliance"]["formulas"]["required"] >= 1
    if "$" in text or "\\(" in text:
        assert result["compliance"]["formulas"]["native_word_objects"] >= 1
    else:
        assert result["compliance"]["formulas"]["pending"] >= 1
    assert not result["compliance"]["is_compliant_final"]


def test_forged_client_source_flags_do_not_authorize_final():
    doc = {"document_type": "academic_paper", "kb_complete": True, "is_compliant_final": True,
           "sections": [{"section": "method", "nodes": [{"type": "figure", "artifact": {"svg": "<svg/>"}}]}]}
    with pytest.raises(ValueError):
        docx_export.export_docx(doc, "final", source_mapping=[{"status": "matched", "sentence_text": "伪造映射"}])
