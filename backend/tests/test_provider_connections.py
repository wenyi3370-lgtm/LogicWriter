"""Provider fallback, content levels, MCP permissions and local profile isolation."""
import base64
import importlib.util
import sys
import types
from pathlib import Path

import pytest

from app.services import formula_compliance, paper_search_connector, research_adapters as a


def open_work():
    return {"id": "https://openalex.org/W1", "doi": "https://doi.org/10.1234/example",
            "title": "Original title", "abstract_inverted_index": {"Original": [0], "abstract.": [1]},
            "best_oa_location": {"is_oa": True, "pdf_url": "https://example.org/full.pdf",
                                 "license": "cc-by", "version": "publishedVersion"},
            "locations": [{"is_oa": False, "pdf_url": "https://example.org/private.pdf"}]}


def test_open_access_resolves_doi_without_claiming_full_text(monkeypatch):
    calls = []
    monkeypatch.setattr(a, "read_json", lambda url: calls.append(url) or open_work())
    s = a.OpenAccess().search("https://doi.org/10.1234/example", 1)[0]
    assert "10.1234/example" in calls[0] and "email=" not in calls[0]
    assert s.provider == "openalex" and s.content_level == "abstract"
    assert s.text == "Original abstract." and s.license == "cc-by"
    assert len(s.attachments) == 1 and s.attachments[0]["access"] == "oa_link_not_fetched"
    assert base64.b64decode(s.raw).startswith(b'{"id"')


def test_open_access_no_available_full_text_is_explicit(monkeypatch):
    monkeypatch.setattr(a, "read_json", lambda _: {"id": "W1"})
    s = a.OpenAccess().search("10.1234/example", 1)[0]
    assert s.content_level == "bibliography" and not s.text and not s.attachments
    assert s.warnings
    with pytest.raises(a.AcquisitionError, match="DOI"):
        a.OpenAccess().search("not a DOI", 1)


def test_scholar_rate_limit_fallback_preserves_actual_source(monkeypatch):
    def read(url):
        if "semanticscholar" in url:
            raise a.AcquisitionError("rate_limited", "HTTP 429")
        return {"results": [open_work()]}
    monkeypatch.setattr(a, "read_json", read)
    s = a.SemanticScholar().search("original", 1)[0]
    assert s.provider == "openalex" and "429" in s.warnings[0]
    assert s.bibliographic_metadata["acquisition"]["requested_provider"] == "semantic_scholar"


def test_scholar_other_failures_are_not_masked(monkeypatch):
    def fail(_):
        raise a.AcquisitionError("waiting_auth", "403")
    monkeypatch.setattr(a, "read_json", fail)
    with pytest.raises(a.AcquisitionError) as exc:
        a.SemanticScholar().search("test", 1)
    assert exc.value.code == "waiting_auth"


def test_mcp_source_records_real_transport_and_upstream(monkeypatch):
    call = paper_search_connector.call
    monkeypatch.setattr(paper_search_connector, "call", lambda tool, args: [
        {"doi": "10.1234/example", "url": "https://doi.org/10.1234/example", "title": "Original",
         "abstract": "<jats:p>Original abstract.</jats:p>", "authors": ["Author"]}])
    s = a.PaperSearchMCP().search("original", 1)[0]
    assert s.text == "Original abstract." and s.content_level == "abstract"
    assert s.bibliographic_metadata["transport"] == "mcp"
    assert s.bibliographic_metadata["upstream"] == "crossref"
    with pytest.raises(ValueError, match="未开放"):
        call("delete_paper", {})


def test_mcp_not_advertised_when_runtime_missing(monkeypatch):
    monkeypatch.setattr(paper_search_connector, "installed", lambda: False)
    entries = [c for c in a.capabilities() if c["id"] == "paper_search_mcp"]
    assert len(entries) == 1 and not entries[0]["actions"]


def test_mathtype_object_count_is_not_application_acceptance(monkeypatch):
    monkeypatch.setattr(formula_compliance, "_formula_prog_ids", lambda _: ["Equation.DSMT4"])
    result = formula_compliance.inspect_docx(b"test", 1)
    assert result["status"] == "structure_verified" and not result["application_edit_verified"]


def test_instsci_user_profiles_do_not_read_shared_config(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("instsci_user", Path(__file__).parents[1] / "tools/instsci_user.py")
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    roots = [tool.profile_root(uid) for uid in ("user-a", "user-b")]
    assert roots[0] != roots[1] and all(p.is_relative_to(tmp_path) for p in roots)
    configs = []
    config_module = types.ModuleType("instsci.config")
    class Config:
        @classmethod
        def load(cls, path=None):
            configs.append(path)
            # Even explicit path overrides in a user config must stay scoped.
            return types.SimpleNamespace(cnki_profile_dir="shared-profile")
    config_module.Config = Config
    package = types.ModuleType("instsci")
    package.config = config_module
    cli = types.ModuleType("instsci.cli")
    loaded = []
    cli.app = lambda args: loaded.append((Config.load().cnki_profile_dir, args))
    for name, value in {"instsci": package, "instsci.config": config_module, "instsci.cli": cli}.items():
        monkeypatch.setitem(sys.modules, name, value)
    # Each real invocation is a fresh process. Restore the original method between simulated processes.
    original = Config.__dict__["load"]
    for root in roots:
        Config.load = original
        monkeypatch.setattr(sys, "argv", ["child", str(root), "session-doctor"])
        exec(tool.CHILD, {})
    assert configs == [r / "config.json" for r in roots]
    assert [p for p, _ in loaded] == [str(r / "cnki-profile") for r in roots]
    assert all(args[1] == "--browser-profile" for _, args in loaded)
