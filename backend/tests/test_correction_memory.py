"""Correction Memory 与 Provenance。"""

from app.services.correction_memory import learn_correction
from app.services.provenance import provenance


def test_learns_removed_defensive_phrases():
    result = learn_correction("在当前口径下，结论成立。", "结论成立。", "results")
    assert "在当前口径下" in result["removed_patterns"]


def test_detects_compact_preference():
    long_text = "在当前口径下，本文围绕该问题展开了较为系统的分析与讨论。"
    result = learn_correction(long_text, "结论成立。", "results")
    assert any("紧凑" in p for p in result["learned_preferences"])


def test_detects_numeric_preference():
    result = learn_correction("效果有所提升。", "效果提升3.2个百分点。", "results")
    assert any("数值" in p for p in result["learned_preferences"])


def test_fallback_when_nothing_detected():
    result = learn_correction("原文内容。", "原文内容。", "results")
    assert len(result["learned_preferences"]) == 1


def test_provenance_without_hits_is_all_free_generation():
    assert provenance("任何成稿文本。", [])["free_generation"] == 100


def test_provenance_sums_to_100():
    hits = [{"source": "demo_academic_corpus", "domain": "public_management",
             "phrase": "制度压力显著影响地方行为选择"}]
    result = provenance("制度压力显著影响地方行为选择，这是本节的核心发现。", hits)
    assert sum(result.values()) == 100


def test_provenance_attributes_only_phrases_present_in_text():
    """片段真实出现在成稿里才计入该层份额（决策 32）。"""
    hits = [
        {"source": "demo_academic_corpus", "domain": "public_management",
         "phrase": "制度压力显著影响地方行为选择"},
        {"source": "demo_academic_corpus", "domain": "public_management",
         "phrase": "这条片段根本不在成稿里出现"},
    ]
    result = provenance("开头。制度压力显著影响地方行为选择。结尾还有不少自由发挥的内容。", hits)
    assert result["domain_corpus"] > 0
    assert result["user_corpus"] == 0
    assert result["free_generation"] > 0


def test_provenance_user_layer_wins_overlap():
    """同一字符被多层命中时归入优先级最高的层（用户语料优先）。"""
    phrase = "技术采纳的路径依赖特征值得深入研究"
    hits = [
        {"source": "user_corpus", "domain": "public_management", "phrase": phrase},
        {"source": "demo_academic_corpus", "domain": "general_academic", "phrase": phrase},
    ]
    result = provenance(f"前缀。{phrase}。后缀内容自由生成。", hits)
    assert result["user_corpus"] > 0
    assert result["general_corpus"] == 0


def test_provenance_short_phrases_ignored():
    """短于 4 字的片段不参与归因,避免碎片误归因。"""
    hits = [{"source": "demo_academic_corpus", "domain": "public_management", "phrase": "结果"}]
    result = provenance("结果显示一切正常。", hits)
    assert result["free_generation"] == 100


def test_provenance_empty_text_is_all_free():
    assert provenance("", [{"source": "demo_academic_corpus", "domain": "general_academic", "phrase": "结果显示"}])["free_generation"] == 100
