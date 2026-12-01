"""v0.7 Artifact Engine：表格 / 柱状图 / 公式校验（红线：无真实数据不生成）。"""

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import artifact_engine

client = TestClient(app)


# ---------------- 表格 ----------------

def test_render_table_ok():
    out = artifact_engine.render_table(
        "模型对比", ["模型", "F1"], [["A", "0.872"], ["B", "0.838"]]
    )
    assert out["artifact"]["valid"] is True
    assert out["artifact"]["row_count"] == 2
    assert out["problems"] == []


def test_table_rejects_empty_rows():
    with pytest.raises(ValueError, match="拒绝生成"):
        artifact_engine.render_table("空表", ["A", "B"], [])


def test_table_rejects_empty_headers():
    with pytest.raises(ValueError, match="表头"):
        artifact_engine.render_table("无表头", ["", " "], [["1", "2"]])


def test_table_column_mismatch_reported_not_faked():
    out = artifact_engine.render_table(
        "对比", ["模型", "F1"], [["A", "0.872"], ["B"]]
    )
    assert out["artifact"]["valid"] is False
    assert len(out["problems"]) == 1
    p = out["problems"][0]
    assert p["type"] == "column_mismatch" and p["row"] == 2


def test_api_table_endpoint():
    res = client.post(
        "/api/v1/artifacts/table",
        json={"title": "t", "headers": ["A", "B"], "rows": [["1", "2"]]},
    )
    assert res.status_code == 200
    assert res.json()["artifact"]["valid"] is True


def test_api_table_rejects_no_data():
    res = client.post("/api/v1/artifacts/table", json={"headers": ["A"], "rows": []})
    assert res.status_code == 422


# ---------------- 柱状图 ----------------

def test_render_bar_svg_from_real_data():
    out = artifact_engine.render_bar_figure(
        "各模型F1", ["模型A", "模型B"], [0.872, 0.838], unit="F1"
    )
    svg = out["artifact"]["svg"]
    assert svg.count('fill="#4C78A8"') == 2  # 两根柱子，完全由数据决定
    assert "viewBox=\"0 0 680 360\"" in svg
    assert "模型A" in svg and "0.872" in svg
    assert out["problems"] == []


def test_bar_svg_escapes_xml_specials():
    out = artifact_engine.render_bar_figure("A&B <测试>", ["x<y"], [1.0])
    svg = out["artifact"]["svg"]
    assert "A&amp;B &lt;测试&gt;" in svg
    assert "x&lt;y" in svg


def test_figure_rejects_length_mismatch():
    with pytest.raises(ValueError, match="不一致"):
        artifact_engine.render_bar_figure("t", ["A", "B"], [1.0])


def test_figure_rejects_non_numeric():
    with pytest.raises(ValueError, match="编造数值"):
        artifact_engine.render_bar_figure("t", ["A", "B"], [1.0, "很高"])


def test_figure_rejects_negative():
    with pytest.raises(ValueError, match="负值"):
        artifact_engine.render_bar_figure("t", ["A"], [-1.0])


def test_api_figure_endpoint():
    res = client.post(
        "/api/v1/artifacts/figure",
        json={"title": "F1 对比", "categories": ["A", "B"], "values": [0.872, 0.838]},
    )
    assert res.status_code == 200
    assert res.json()["artifact"]["figure_kind"] == "bar"


def test_api_figure_rejects_non_numeric():
    res = client.post(
        "/api/v1/artifacts/figure",
        json={"categories": ["A"], "values": ["很高"]},
    )
    assert res.status_code == 422


# ---------------- 公式 ----------------

def test_formula_ok():
    out = artifact_engine.validate_formula(
        "Y = a + b*X1",
        [{"symbol": "Y", "meaning": "审批时长"}, {"symbol": "a", "meaning": "截距"},
         {"symbol": "b", "meaning": "系数"}, {"symbol": "X1", "meaning": "材料齐全率"}],
    )
    assert out["artifact"]["valid"] is True
    assert out["artifact"]["symbols"] == ["X1", "Y", "a", "b"]
    assert out["problems"] == []


def test_formula_undefined_symbol_reported():
    out = artifact_engine.validate_formula("Y = a + b*X2", [{"symbol": "Y", "meaning": "y"}])
    types = {p["type"] for p in out["problems"]}
    assert "undefined_symbol" in types
    assert out["artifact"]["valid"] is False


def test_formula_unused_definition_reported():
    out = artifact_engine.validate_formula(
        "Y = a", [{"symbol": "Y", "meaning": "y"}, {"symbol": "z", "meaning": "没用"}]
    )
    assert any(p["type"] == "unused_definition" and p["symbol"] == "z" for p in out["problems"])


def test_formula_function_names_not_variables():
    out = artifact_engine.validate_formula(
        "Y = log(X)", [{"symbol": "Y", "meaning": "y"}, {"symbol": "X", "meaning": "x"}]
    )
    assert "log" not in out["artifact"]["symbols"]
    assert out["problems"] == []


def test_formula_inconsistent_definitions_reported():
    out = artifact_engine.validate_formula(
        "Y = a",
        [{"symbol": "Y", "meaning": "时长"}, {"symbol": "a", "meaning": "截距"},
         {"symbol": "a", "meaning": "斜率"}],
    )
    assert any(p["type"] == "inconsistent_definition" for p in out["problems"])


def test_formula_invalid_symbol_name_reported():
    out = artifact_engine.validate_formula("Y = a", [{"symbol": "Y", "meaning": "y"}, {"symbol": "1x", "meaning": "坏名字"}])
    assert any(p["type"] == "invalid_symbol" for p in out["problems"])


def test_api_formula_endpoint():
    res = client.post(
        "/api/v1/artifacts/formula",
        json={
            "formula": "Y = a + b*X1",
            "definitions": [
                {"symbol": "Y", "meaning": "审批时长"},
                {"symbol": "a", "meaning": "截距"},
                {"symbol": "b", "meaning": "系数"},
                {"symbol": "X1", "meaning": "材料齐全率"},
            ],
        },
    )
    assert res.status_code == 200
    assert res.json()["artifact"]["valid"] is True


def test_api_formula_rejects_empty():
    res = client.post("/api/v1/artifacts/formula", json={"formula": " "})
    assert res.status_code == 422
