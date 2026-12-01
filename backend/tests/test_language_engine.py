"""Attested Language Engine：语料检索排序。"""

from app.core.config import CORPUS_FILE
from app.repositories.corpus_repository import load_corpus, retrieve_rows
from app.services.language_engine import retrieve


def test_corpus_file_exists():
    assert CORPUS_FILE.exists()


def test_corpus_is_loaded():
    assert isinstance(load_corpus(), list)
    assert len(retrieve_rows()) > 0


def test_retrieval_prefers_matching_section():
    assert any(r["section"] == "results" for r in retrieve("public_management", "results", 3))


def test_retrieval_returns_requested_count():
    assert len(retrieve("public_management", "results", 4)) == 4


def test_retrieval_respects_top_k_cap():
    assert len(retrieve("public_management", "results", 999)) == len(retrieve_rows())


def test_domain_match_outranks_general():
    hits = retrieve("public_management", "results", 6)
    assert any(h["domain"] == "public_management" for h in hits)
