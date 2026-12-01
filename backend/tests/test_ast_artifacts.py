"""v1.0 AST × Artifact：渲染产物挂载为 AST 节点 + 产物引用一致性。"""

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import document_ast

client = TestClient(app)


def _sections(**overrides):
    base = {
        "results": "模型A的F1值为0.872，组间差异显著[1]。\n各模型对比见表1。",
        "method": "数据来自某省政务服务平台。\n变量定义见文献[2]。",
    }
    base.update(overrides)
    return base


def _citations():
    return [
        {"id": 1, "title": "数字治理研究", "meta": {"year": 2024}},
        {"id": 2, "title": "平台治理测量"},
    ]


def _table_artifact():
    return {
        "artifact_type": "table",
        "title": "各模型F1值对比",
        "headers": ["模型", "F1"],
        "rows": [["模型A", "0.872"], ["基线", "0.826"]],
        "col_count": 2,
        "row_count": 2,
        "valid": True,
    }


def test_table_artifact_inserted_after_paragraph():
    artifacts = [{"kind": "table", "label": "表1", "section": "results", "after_paragraph": 0,
                  "artifact": _table_artifact()}]
    doc, problems = document_ast.build_ast("academic_paper", _sections(), _citations(), artifacts)
    results = next(s for s in doc["sections"] if s["section"] == "results")
    types = [n["type"] for n in results["nodes"]]
    # 段落0 之后插入表格节点
    assert types == ["paragraph", "table", "paragraph"]
    node = results["nodes"][1]
    assert node["label"] == "表1"
    assert node["artifact"]["artifact_type"] == "table"
    assert doc["stats"]["artifact_count"] == 1
    assert doc["stats"]["paragraph_count"] == 4  # 产物不计入段落数（method 2 段 + results 2 段）
    # 正文提到「见表1」且已挂载 -> 无产物问题
    assert problems == []


def test_artifact_at_section_end_by_default():
    artifacts = [{"kind": "table", "label": "表1", "section": "results", "artifact": _table_artifact()}]
    doc, problems = document_ast.build_ast("academic_paper", _sections(), _citations(), artifacts)
    results = next(s for s in doc["sections"] if s["section"] == "results")
    assert [n["type"] for n in results["nodes"]] == ["paragraph", "paragraph", "table"]
    assert problems == []


def test_figure_and_formula_kinds():
    sections = _sections(
        results="模型A的F1值为0.872。趋势见图1。",
        method="数据来自某省政务服务平台。由式1可得效应量。",
    )
    artifacts = [
        {"kind": "figure", "label": "图1", "section": "results", "artifact": {"svg": "<svg></svg>", "title": "x"}},
        {"kind": "formula", "label": "式1", "section": "method", "artifact": {"formula": "Y = a + b*X1", "symbols": ["Y"]}},
    ]
    doc, problems = document_ast.build_ast("academic_paper", sections, None, artifacts)
    results = next(s for s in doc["sections"] if s["section"] == "results")
    method = next(s for s in doc["sections"] if s["section"] == "method")
    assert results["nodes"][-1]["type"] == "figure"
    assert method["nodes"][-1]["type"] == "formula"
    assert doc["stats"]["artifact_count"] == 2
    assert problems == []


def test_artifact_unknown_section_reported_and_skipped():
    artifacts = [{"kind": "table", "label": "表1", "section": "abstract", "artifact": _table_artifact()}]
    doc, problems = document_ast.build_ast("academic_paper", _sections(), _citations(), artifacts)
    assert doc["stats"]["artifact_count"] == 0
    assert any(p["type"] == "artifact_unknown_section" and p["label"] == "表1" for p in problems)


def test_out_of_range_position_clamped_to_end_with_report():
    artifacts = [{"kind": "table", "label": "表1", "section": "results", "after_paragraph": 9,
                  "artifact": _table_artifact()}]
    doc, problems = document_ast.build_ast("academic_paper", _sections(), _citations(), artifacts)
    results = next(s for s in doc["sections"] if s["section"] == "results")
    assert results["nodes"][-1]["type"] == "table"  # 兜底放到章节末尾
    assert doc["stats"]["artifact_count"] == 1
    assert any(p["type"] == "artifact_position_invalid" for p in problems)


def test_duplicate_label_reported():
    artifacts = [
        {"kind": "table", "label": "表1", "section": "results", "artifact": _table_artifact()},
        {"kind": "table", "label": "表1", "section": "method", "artifact": _table_artifact()},
    ]
    _, problems = document_ast.build_ast("academic_paper", _sections(), _citations(), artifacts)
    assert any(p["type"] == "duplicate_artifact_label" for p in problems)


def test_missing_artifact_reference_reported():
    sections = _sections(results="模型A优于基线。对比细节见表2。")
    artifacts = [{"kind": "table", "label": "表1", "section": "results", "artifact": _table_artifact()}]
    _, problems = document_ast.build_ast("academic_paper", sections, _citations(), artifacts)
    assert any(p["type"] == "missing_artifact_reference" and p["label"] == "表2" for p in problems)


def test_unreferenced_artifact_reported():
    sections = _sections(results="模型A的F1值为0.872。组间差异显著。")
    artifacts = [{"kind": "table", "label": "表1", "section": "results", "artifact": _table_artifact()}]
    _, problems = document_ast.build_ast("academic_paper", sections, _citations(), artifacts)
    assert any(p["type"] == "unreferenced_artifact" and p["label"] == "表1" for p in problems)


def test_no_artifacts_keeps_v05_behavior():
    """不传 artifacts 时与 v0.5 行为完全一致（含正文提到表1但不检查）。"""
    doc, problems = document_ast.build_ast("academic_paper", _sections(), _citations())
    assert doc["stats"]["artifact_count"] == 0
    assert problems == []
    assert all(n["type"] == "paragraph" for s in doc["sections"] for n in s["nodes"])


def test_malformed_artifact_rejected():
    with pytest.raises(ValueError, match="未知产物类别"):
        document_ast.build_ast("academic_paper", _sections(), None,
                               [{"kind": "chart", "label": "图1", "section": "results", "artifact": {}}])
    with pytest.raises(ValueError, match="label"):
        document_ast.build_ast("academic_paper", _sections(), None,
                               [{"kind": "table", "label": "  ", "section": "results", "artifact": {}}])
    with pytest.raises(ValueError, match="headers"):
        document_ast.build_ast("academic_paper", _sections(), None,
                               [{"kind": "table", "label": "表1", "section": "results", "artifact": {"rows": []}}])
    with pytest.raises(ValueError, match="after_paragraph"):
        document_ast.build_ast("academic_paper", _sections(), None,
                               [{"kind": "table", "label": "表1", "section": "results", "after_paragraph": "0",
                                 "artifact": _table_artifact()}])


def test_ast_build_endpoint_with_artifacts():
    res = client.post(
        "/api/v1/ast/build",
        json={
            "document_type": "academic_paper",
            "sections": _sections(),
            "citations": _citations(),
            "artifacts": [
                {"kind": "table", "label": "表1", "section": "results", "after_paragraph": 0,
                 "artifact": _table_artifact()}
            ],
        },
    )
    assert res.status_code == 200
    data = res.json()
    results = next(s for s in data["ast"]["sections"] if s["section"] == "results")
    assert results["nodes"][1]["type"] == "table"
    assert data["ast"]["stats"]["artifact_count"] == 1
    assert data["problems"] == []


def test_ast_build_endpoint_rejects_bad_kind_and_blank_label():
    res = client.post(
        "/api/v1/ast/build",
        json={
            "sections": _sections(),
            "artifacts": [{"kind": "chart", "label": "图1", "section": "results", "artifact": {}}],
        },
    )
    assert res.status_code == 422
    res = client.post(
        "/api/v1/ast/build",
        json={
            "sections": _sections(),
            "artifacts": [{"kind": "table", "label": "   ", "section": "results",
                           "artifact": _table_artifact()}],
        },
    )
    assert res.status_code == 422


def test_write_endpoint_accepts_artifacts(controlled_kb):
    res = client.post(
        "/api/v1/write",
        json={"category_id":"public_management",
            "topic": "人工智能如何影响博物馆数字传播",
            "sections": {"results": "模型A的F1值为0.872。对比见表1。"},
            "artifacts": [
                {"kind": "table", "label": "表1", "section": "results",
                 "artifact": _table_artifact()}
            ],
        },
    )
    assert res.status_code == 200
    data = res.json()
    assert data["ast"]["stats"]["artifact_count"] == 1
    results = next(s for s in data["ast"]["sections"] if s["section"] == "results")
    assert any(n["type"] == "table" for n in results["nodes"])
