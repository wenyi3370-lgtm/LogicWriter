"""Drafter：初稿生成。"""

from app.services.drafter import draft_text, split_facts
from app.services.language_engine import retrieve


def test_split_facts_on_multiple_delimiters():
    # 分隔符为换行 / 句号 / 分号；逗号只做首尾清理，不切分
    assert split_facts("甲，乙。丙；丁\n戊") == ["甲，乙", "丙", "丁", "戊"]


def test_split_facts_strips_surrounding_punctuation():
    assert split_facts(" 甲。\n 乙， ") == ["甲", "乙"]


def test_results_section_uses_corpus_starter():
    hits = retrieve("public_management", "results", 3)
    draft = draft_text("主题", "results", "数值提高了0.1", hits)
    assert draft.startswith(hits[0]["phrase"])


def test_results_section_without_facts_gives_hint():
    draft = draft_text("主题", "results", "", [])
    assert "建议补充" in draft


def test_literature_review_ends_with_gap():
    draft = draft_text("主题", "literature_review", "", [])
    assert "仍不充分" in draft


def test_unknown_section_returns_generic_draft():
    assert draft_text("主题", "unknown", "", []) == "围绕主题开展写作。"


def test_every_known_section_produces_text():
    for section in ["results", "literature_review", "method", "discussion", "limitations", "research_question"]:
        assert draft_text("主题", section, "事实甲", []).strip()
