"""v0.4 Genre Pack：加载、校验、接入。"""

import pytest

from app.services import genre_pack, linter, logic_checker, planner


def test_load_academic_pack():
    pack = genre_pack.load_pack("academic_paper")
    assert pack["genre"] == "academic_paper"
    assert "results" in pack["sections"]
    assert pack["language"]["allow_semicolon"] is False


def test_locked_genre_rejected():
    with pytest.raises(ValueError, match="Coming Soon"):
        genre_pack.load_pack("social_media")


def test_unknown_genre_rejected():
    with pytest.raises(ValueError, match="未知文体"):
        genre_pack.load_pack("nope")


def test_missing_pack_file_rejected(tmp_path, monkeypatch):

    from app.core import constants as _c  # noqa: F401  确保常量已加载
    from app.core.constants import DOCUMENT_TYPES

    monkeypatch.setattr(genre_pack, "PACK_DIR", tmp_path)
    DOCUMENT_TYPES["fake_genre"] = {"label": "假文体", "status": "open"}
    try:
        with pytest.raises(FileNotFoundError):
            genre_pack.load_pack("fake_genre")
    finally:
        DOCUMENT_TYPES.pop("fake_genre")


def test_pack_matches_builtin_constants():
    """academic pack 与内置常量一致是 v0.1 基线不回归的前提。"""
    from app.core.constants import SECTION_FUNCTION, SECTION_LOGIC, SECTION_LOGIC_RULES, SUSPICIOUS_TERMS

    pack = genre_pack.load_pack("academic_paper")
    for sid, tasks in SECTION_LOGIC.items():
        assert pack["sections"][sid]["logic_tasks"] == tasks
    for sid, fn in SECTION_FUNCTION.items():
        assert pack["sections"][sid]["discourse_function"] == fn
    for sid, rules in SECTION_LOGIC_RULES.items():
        pack_rules = [(r["pattern"], r["message"]) for r in pack["sections"][sid]["forbidden_patterns"]]
        assert pack_rules == rules
    assert pack["language"]["suspicious_terms"] == SUSPICIOUS_TERMS


def test_linter_accepts_pack_language_rules():
    pack = genre_pack.load_pack("academic_paper")
    result = linter.lint_text("技术赋能推动了发展。", "public_management", "results", [],
                              language_rules=genre_pack.language_rules(pack))
    assert any(i["type"] == "neologism" for i in result["issues"])


def test_logic_checker_accepts_pack():
    pack = genre_pack.load_pack("academic_paper")
    issues = logic_checker.check_section_logic("结果显示模型表现良好，未来研究将扩大样本。", "results", pack=pack)
    assert issues


def test_planner_accepts_pack():
    pack = genre_pack.load_pack("academic_paper")
    assert planner.plan("results", "", pack=pack) == pack["sections"]["results"]["logic_tasks"]
    # 未定义在 pack 中的章节回落到内置表
    assert planner.plan("unknown_section", "", pack=pack) == planner.plan("unknown_section", "")


def test_list_genres_shape():
    genres = genre_pack.list_genres()
    ids = {g["id"] for g in genres}
    assert {"academic_paper", "policy_report"} <= ids
    # 第一部分改造：媒体文章与机构宣传稿 pack 开放；顺序与 DOCUMENT_TYPES 定义一致
    assert genre_pack.open_genres() == ["academic_paper", "policy_report", "media_article", "institution_publicity"]
