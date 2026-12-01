"""v0.5 Document AST：解析、排序、引用一致性。"""

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import document_ast

client = TestClient(app)


def _sections(**overrides):
    base = {
        "results": "模型A的F1值为0.872。组间差异显著[1]。",
        "method": "数据来自某省政务服务平台。\n变量定义见表1[2]。",
    }
    base.update(overrides)
    return base


def _citations():
    return [
        {"id": 1, "title": "数字治理研究", "meta": {"year": 2024}},
        {"id": 2, "title": "平台治理测量"},
    ]


def test_basic_build_structure_and_stats():
    doc, problems = document_ast.build_ast("academic_paper", _sections(), _citations())
    assert doc["document_type"] == "academic_paper"
    # 第一部分改造：摘要成为 academic_paper 正式章节，排在结构首位
    assert doc["structure"] == ["abstract", "literature_review", "method", "results", "discussion", "limitations", "research_question"]
    # 章节按 pack 结构排序：method 在 results 之前
    assert [s["section"] for s in doc["sections"]] == ["method", "results"]
    assert all(s["known"] for s in doc["sections"])
    stats = doc["stats"]
    assert stats["section_count"] == 2
    assert stats["paragraph_count"] == 3  # method 2 段 + results 1 段
    assert stats["citation_mark_count"] == 2  # results [1] + method [2]
    assert stats["citation_entry_count"] == 2
    assert problems == []


def test_paragraph_split_and_citation_extraction():
    doc, _ = document_ast.build_ast("academic_paper", _sections())
    method = next(s for s in doc["sections"] if s["section"] == "method")
    assert [n["type"] for n in method["nodes"]] == ["paragraph", "paragraph"]
    assert method["nodes"][0]["text"] == "数据来自某省政务服务平台。"
    assert method["nodes"][1]["citations"] == [2]
    # 节点类型词表已为 v0.7 预留 table/figure/formula
    assert set(document_ast.NODE_TYPES) == {"paragraph", "table", "figure", "formula"}


def test_repeated_citation_deduped_in_node_counted_in_stats():
    doc, problems = document_ast.build_ast(
        "academic_paper", {"results": "结论A[1]。结论B[1]。"}, [{"id": 1, "title": "x"}]
    )
    (node,) = doc["sections"][0]["nodes"]  # 无换行，整段为一个节点
    assert node["citations"] == [1]  # 节点内去重
    assert doc["stats"]["citation_mark_count"] == 2  # 统计含重复标记
    assert problems == []


def test_unknown_section_reported_and_kept():
    doc, problems = document_ast.build_ast(
        "academic_paper", {"results": "结论。", "appendix": "附录。"}
    )
    names = [s["section"] for s in doc["sections"]]
    assert names == ["results", "appendix"]
    abstract = doc["sections"][1]
    assert abstract["known"] is False
    assert doc["stats"]["known_section_count"] == 1
    assert len(problems) == 1
    assert problems[0]["type"] == "unknown_section"
    assert problems[0]["section"] == "appendix"


def test_undefined_citation_reported():
    doc, problems = document_ast.build_ast("academic_paper", _sections(), _citations())
    # method 第二段引用了 [2]，results 引用了 [1] —— 均已定义，无问题；
    # 再构造一个未定义引用
    doc, problems = document_ast.build_ast(
        "academic_paper", {"results": "引用了不存在的文献[7]。"}, _citations()
    )
    assert any(p["type"] == "undefined_citation" and p["id"] == 7 for p in problems)
    hit = next(p for p in problems if p["type"] == "undefined_citation")
    assert hit["sections"] == ["results"]


def test_unused_citation_reported():
    citations = _citations() + [{"id": 3, "title": "没人引的文献"}]
    doc, problems = document_ast.build_ast("academic_paper", _sections(), citations)
    assert any(p["type"] == "unused_citation" and p["id"] == 3 for p in problems)


def test_no_citation_list_means_all_marks_undefined():
    doc, problems = document_ast.build_ast("academic_paper", _sections())
    ids = {p["id"] for p in problems if p["type"] == "undefined_citation"}
    assert ids == {1, 2}


def test_malformed_citation_entry_rejected():
    with pytest.raises(ValueError, match="id"):
        document_ast.build_ast("academic_paper", _sections(), [{"title": "没有id"}])
    with pytest.raises(ValueError, match="整数"):
        document_ast.build_ast("academic_paper", _sections(), [{"id": "1"}])


def test_empty_section_yields_no_nodes():
    doc, _ = document_ast.build_ast("academic_paper", {"results": "\n\n  \n"})
    assert doc["sections"][0]["nodes"] == []
    assert doc["stats"]["paragraph_count"] == 0


def test_ast_build_endpoint():
    res = client.post(
        "/api/v1/ast/build",
        json={
            "document_type": "academic_paper",
            "sections": _sections(),
            "citations": _citations(),
        },
    )
    assert res.status_code == 200
    data = res.json()
    assert data["ast"]["stats"]["paragraph_count"] == 3
    assert data["problems"] == []


def test_ast_build_endpoint_rejects_locked_genre():
    # policy_report 已于 v1.0 开放，改用仍处 Coming Soon 的公文文体
    res = client.post("/api/v1/ast/build", json={"sections": {"results": "x"}, "document_type": "government_doc"})
    assert res.status_code == 422
