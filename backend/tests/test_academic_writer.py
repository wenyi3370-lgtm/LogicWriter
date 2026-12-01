"""v0.6 Academic Write：多章节逐章写作链路 + Document AST 组装。"""

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import academic_writer

client = TestClient(app)

@pytest.fixture(autouse=True)
def _controlled(controlled_kb):
    pass

_SECTIONS = {
    "results": "模型A的F1值为0.872，比基线高0.034，组间差异显著。",
    "method": "数据来自某省政务服务平台，共3264条办件记录。变量定义为审批时长与材料齐全率。",
}
_CITATIONS = [{"id": 1, "title": "数字治理研究"}]


def test_pipeline_refactor_keeps_generate_response_shape():
    """run_section_chain 抽取后 /api/generate 的响应字段不变。"""
    res = client.post(
        "/api/v1/generate",
        json={"category_id": "public_management", "topic": "人工智能与博物馆数字传播", "section": "results",
              "facts": "模型A的F1值为0.872"},
    )
    assert res.status_code == 200
    for key in ["logic_plan", "discourse_function", "corpus_hits", "draft", "lint", "final_text", "provenance"]:
        assert key in res.json()


def test_write_two_sections_full_chain():
    result = academic_writer.run_write(
        "政务服务平台审批效率", "public_management", "academic_paper", _SECTIONS, [], category_id="public_management"
    )
    assert result["document_type"] == "academic_paper"
    assert set(result["written"]) == {"method", "results"}
    for name, chain in result["written"].items():
        for key in ["logic_plan", "discourse_function", "corpus_hits", "draft", "lint", "final_text", "provenance"]:
            assert key in chain, f"{name} 缺少 {key}"
        assert chain["final_text"]
        assert chain["logic_plan"]  # 每章独立 plan


def test_written_sections_follow_pack_order_in_ast():
    result = academic_writer.run_write(
        "政务服务平台审批效率", "public_management", "academic_paper", _SECTIONS, [], category_id="public_management"
    )
    ast = result["ast"]
    # 结构定义中 method 在 results 之前
    assert [s["section"] for s in ast["sections"]] == ["method", "results"]
    assert ast["stats"]["section_count"] == 2
    assert all(s["nodes"] for s in ast["sections"])


def test_unknown_section_skipped_not_written():
    sections = dict(_SECTIONS, appendix="附录材料。")
    result = academic_writer.run_write(
        "政务服务平台审批效率", "public_management", "academic_paper", sections, [], category_id="public_management"
    )
    assert "appendix" not in result["written"]
    assert any(s["section"] == "appendix" for s in result["skipped_sections"])
    # AST 只表示实际写出的文档：未知章节由 skipped_sections 报告，
    # problems 保持只针对成稿本身
    assert not any(p["type"] == "unknown_section" for p in result["problems"])


def test_lint_issues_surface_per_section():
    sections = {"results": "技术赋能推动了平台发展，审批时间大幅缩短。"}
    result = academic_writer.run_write(
        "数字政务", "public_management", "academic_paper", sections, ["赋能"], category_id="public_management"
    )
    chain = result["written"]["results"]
    # lint 对应终稿文字（建议制 2.0）：赋能已被词换词替换为支持，终稿无此词；
    # 初稿诊断保留在 draft_lint，供追溯。
    draft_types = {i["type"] for i in chain["draft_lint"]["issues"]}
    assert "neologism" in draft_types
    assert chain["draft_lint"]["risk_score"] > 0
    assert "neologism" in {i["type"] for i in chain["lint"]["issues"]}
    assert "赋能" in chain["final_text"]  # confirmed structure is not mechanically rewritten


def test_citations_flow_into_ast():
    result = academic_writer.run_write(
        "政务服务平台审批效率", "public_management", "academic_paper",
        _SECTIONS, [], category_id="public_management", citations=_CITATIONS,
    )
    assert result["ast"]["citations"] == _CITATIONS
    # 成稿不含引用标记 -> 报告未使用引用
    assert any(p["type"] == "unused_citation" for p in result["problems"])


def test_write_endpoint():
    res = client.post(
        "/api/v1/write",
        json={"category_id": "public_management",
            "topic": "政务服务平台审批效率",
            "domain": "public_management",
            "document_type": "academic_paper",
            "sections": _SECTIONS,
            "citations": _CITATIONS,
        },
    )
    assert res.status_code == 200
    data = res.json()
    assert set(data["written"]) == {"method", "results"}
    assert data["ast"]["stats"]["section_count"] == 2
    assert data["skipped_sections"] == []


def test_write_endpoint_rejects_locked_genre():
    # policy_report 已于 v1.0 开放，改用仍处 Coming Soon 的公文文体
    res = client.post(
        "/api/v1/write",
        json={"category_id": "public_management", "topic": "主题", "sections": {"results": "材料。"}, "document_type": "government_doc"},
    )
    assert res.status_code == 422


def test_write_endpoint_rejects_empty_sections():
    res = client.post("/api/v1/write", json={"category_id": "public_management", "topic": "主题名", "sections": {}})
    assert res.status_code == 422
