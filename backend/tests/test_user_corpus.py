"""User Corpus：切分、上传、检索优先级。"""

from app.repositories import user_corpus_repository
from app.services import user_corpus


def test_split_articles_by_blank_line():
    raw = "# 文章A\n内容甲。\n\n文章B正文。\n\n---\n\n文章C正文。"
    articles = user_corpus.split_articles(raw)
    assert len(articles) == 3
    assert articles[0]["title"] == "文章A"
    assert articles[0]["content"].startswith("内容甲")


def test_split_sentences_filters_short():
    segs = user_corpus.split_sentences("好。这是一个长度足够的句子，可以被保留下来。短句。")
    assert len(segs) == 1
    assert "这是一个长度足够" in segs[0]


def test_extract_terms_drops_stopwords():
    terms = user_corpus.extract_terms("人工智能对博物馆传播的影响", "本文分析结果。")
    assert "人工智能" in terms or "博物馆" in terms
    assert "本文" not in terms


def test_upload_and_stats(tmp_path):
    result = user_corpus.upload_articles(
        [{"title": "旧文", "content": "本研究采用双重差分方法识别政策效应。样本覆盖全国两百个城市。"}]
    )
    assert result["segments"] == 2
    assert user_corpus_repository.count_segments() == 2


def test_user_segments_rank_above_builtin():
    user_corpus.upload_articles(
        [{"title": "旧文", "content": "制度压力显著降低了地方政府的环保投入增长速度。"}],
        domain="public_management",
    )
    terms = user_corpus.extract_terms("制度压力与环保投入", "")
    hits = user_corpus.retrieve_user_segments("public_management", terms, 6)
    assert hits, "相关用户表达应被命中"
    assert all(h["source"] == "user_corpus" for h in hits)


def test_clear_corpus():
    user_corpus.upload_articles([{"title": "", "content": "这是一个足够长的句子，用于测试清空功能。"}])
    assert user_corpus_repository.count_segments() == 1
    assert user_corpus.clear_corpus()["deleted"] == 1
    assert user_corpus_repository.count_segments() == 0


# ---- FTS 检索路径（决策 37）：候选下沉，评分语义不变 ----

_MULTI_TERM_CONTENT = "制度压力与市场化改革共同塑造了地方政府的政策选择。市场化改革的进程值得关注。"


def test_retrieve_multi_term_overlap_ranks_higher():
    user_corpus.upload_articles([{"title": "文A", "content": _MULTI_TERM_CONTENT}])
    hits = user_corpus.retrieve_user_segments("public_management", ["制度压力", "市场化"], 6)
    assert len(hits) == 2
    assert "制度压力" in hits[0]["text"], "双词命中的片段应排在单词命中之前"
    assert hits[0]["source"] == "user_corpus"
    assert hits[0]["phrase"] == hits[0]["text"], "phrase 与内置语料同键"


def test_retrieve_two_char_term_via_like_path():
    """2 字词走 LIKE 候选（trigram MATCH 不支持 <3 字符），行为与旧实现一致。"""
    user_corpus.upload_articles([{"title": "文A", "content": "数字治理的提升路径有赖于跨部门的数据共享机制。"}])
    hits = user_corpus.retrieve_user_segments("public_management", ["治理"], 6)
    assert len(hits) == 1
    assert "治理" in hits[0]["text"]


def test_retrieve_mixed_term_lengths_merge_candidates():
    user_corpus.upload_articles([{
        "title": "文A",
        "content": "制度压力与市场化改革共同塑造了地方政府的政策选择。基层治理的效能取决于数据共享。",
    }])
    hits = user_corpus.retrieve_user_segments("public_management", ["市场化", "治理"], 6)
    assert len(hits) == 2, "MATCH 候选与 LIKE 候选应合并去重"


def test_retrieve_empty_terms_returns_latest_top_k():
    user_corpus.upload_articles([{"title": "文A", "content": "第一句的内容足够长了。第二句的内容也足够长。第三句的内容照样够长。"}])
    hits = user_corpus.retrieve_user_segments("public_management", [], 2)
    assert len(hits) == 2
    assert "第三句" in hits[0]["text"], "同分候选按最新优先"
    assert "第二句" in hits[1]["text"]


def test_retrieve_top_k_caps_results():
    content = "。".join(f"治理相关的第{n}号内容片段长度足够" for n in range(5)) + "。"
    user_corpus.upload_articles([{"title": "文A", "content": content}])
    hits = user_corpus.retrieve_user_segments("public_management", ["治理"], 3)
    assert len(hits) == 3


def test_retrieve_falls_back_to_scan_without_fts():
    """FTS 表缺失（trigram 缺失/初始化失败自愈）时回退全量扫描，结果一致。"""
    user_corpus.upload_articles([{"title": "文A", "content": _MULTI_TERM_CONTENT}])
    terms = ["制度压力", "市场化"]
    with_fts = user_corpus.retrieve_user_segments("public_management", terms, 6)

    with user_corpus_repository.db.db() as conn:
        conn.executescript(
            "DROP TRIGGER IF EXISTS trg_corpus_segments_fts_au;"
            "DROP TRIGGER IF EXISTS trg_corpus_segments_fts_ad;"
            "DROP TRIGGER IF EXISTS trg_corpus_segments_fts_ai;"
            "DROP TABLE IF EXISTS corpus_segments_fts;"
        )
    assert not user_corpus_repository.fts_ready()
    without_fts = user_corpus.retrieve_user_segments("public_management", terms, 6)
    assert without_fts == with_fts, "降级路径结果必须与 FTS 路径一致"


def test_retrieve_scale_smoke():
    """2000 段规模冒烟：候选查询功能正确、同分按最新优先（不断言耗时）。"""
    items = [{"title": f"文{i}", "segments": [f"第{i}批的制度压力与治理效能评估数据。"]} for i in range(2000)]
    user_corpus_repository.insert_articles(items)
    assert user_corpus_repository.count_segments() == 2000
    hits = user_corpus.retrieve_user_segments("public_management", ["制度压力"], 6)
    assert len(hits) == 6
    assert "第1999批" in hits[0]["text"], "全部同分时应返回最新写入的片段"
