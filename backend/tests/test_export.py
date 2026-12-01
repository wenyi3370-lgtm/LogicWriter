"""Markdown 导出回归（迭代 2）：to_markdown 序列化 + /api/v1/export/markdown。
DOCX 导出回归（迭代 3）：docx_export 最小 OOXML + /api/v1/export/docx。"""

import base64
import io
import zipfile

from fastapi.testclient import TestClient

from app.main import app
from app.services import artifact_engine, document_ast, docx_export

client = TestClient(app)


def _ast_with_all_node_types():
    table = artifact_engine.render_table("各模型对比", ["模型", "F1"], [["模型A", "0.872"]])["artifact"]
    figure = artifact_engine.render_bar_figure("各模型F1值", ["模型A"], [0.872])["artifact"]
    formula = artifact_engine.validate_formula(
        "Y = a + b*X1", [{"symbol": "Y", "meaning": "审批时长"}]
    )["artifact"]
    doc, _ = document_ast.build_ast(
        "academic_paper",
        {"results": "正文见表1。\n\n正文第二段。"},
        citations=[{"id": 1, "title": "某研究"}, {"id": 2}],
        artifacts=[
            {"kind": "table", "label": "表1", "section": "results", "after_paragraph": -1, "artifact": table},
            {"kind": "figure", "label": "图1", "section": "results", "after_paragraph": -1, "artifact": figure},
            {"kind": "formula", "label": "式1", "section": "results", "after_paragraph": -1, "artifact": formula},
        ],
    )
    return doc


def test_to_markdown_headings_paragraphs_citations():
    doc = _ast_with_all_node_types()
    md = document_ast.to_markdown(doc)
    assert md.startswith("# 学术论文\n")
    assert "## 实证结果" in md, "章节标题用 pack 的 label"
    assert "正文见表1。" in md
    assert "## 参考文献" in md
    assert "[1] 某研究" in md
    assert "[2]" in md, "无题名条目也保留编号"


def test_to_markdown_inlines_table_figure_formula():
    doc = _ast_with_all_node_types()
    md = document_ast.to_markdown(doc)
    assert "**表1 各模型对比**" in md
    assert "| 模型 | F1 |" in md
    assert "| 模型A | 0.872 |" in md
    assert "data:image/svg+xml;base64," in md
    base64.b64decode(md.split("data:image/svg+xml;base64,")[1].split(")")[0])  # 可解码
    assert "**式1** `Y = a + b*X1`" in md
    assert "Y：审批时长" in md


def test_to_markdown_escapes_pipes_in_cells():
    table = artifact_engine.render_table("t", ["列"], [["含|竖线"]])["artifact"]
    doc, _ = document_ast.build_ast(
        "academic_paper", {"results": "x"},
        artifacts=[{"kind": "table", "label": "表1", "section": "results",
                    "after_paragraph": -1, "artifact": table}],
    )
    md = document_ast.to_markdown(doc)
    assert "含\\|竖线" in md


def test_to_markdown_unknown_document_type_falls_back_to_id():
    doc = {"document_type": "not_a_pack", "sections": [{"section": "results", "known": False,
                                                        "nodes": [{"type": "paragraph", "text": "内容", "citations": []}]}],
           "citations": []}
    md = document_ast.to_markdown(doc)
    assert md.startswith("# not_a_pack")
    assert "## results（未知章节）" in md


def test_export_endpoint_roundtrip():
    doc = _ast_with_all_node_types()
    res = client.post("/api/v1/export/markdown", json={"ast": doc})
    assert res.status_code == 200
    data = res.json()
    assert data["filename"].endswith(".md")
    assert "## 实证结果" in data["markdown"]


def test_export_endpoint_rejects_incomplete_ast():
    res = client.post("/api/v1/export/markdown", json={"ast": {"nope": 1}})
    assert res.status_code == 400
    assert "无法导出" in res.json()["error"]["message"]


# ---------------- DOCX 导出（迭代 3） ----------------


def _document_xml(docx_b64: str) -> str:
    archive = zipfile.ZipFile(io.BytesIO(base64.b64decode(docx_b64)))
    return archive.read("word/document.xml").decode("utf-8")


def test_export_docx_roundtrip_contains_all_node_types():
    doc = _ast_with_all_node_types()
    result = docx_export.export_docx(doc)
    assert result["filename"].endswith(".docx")
    archive = zipfile.ZipFile(io.BytesIO(base64.b64decode(result["docx"])))
    # Native Word math needs no OLE binaries; the data figure is genuinely embedded.
    assert set(archive.namelist()) == {
        "[Content_Types].xml", "_rels/.rels", "word/document.xml",
        "word/_rels/document.xml.rels", "word/media/figure1.png",
    }
    xml = archive.read("word/document.xml").decode("utf-8")
    assert "学术论文" in xml, "文档标题用 pack 的 label"
    assert "实证结果" in xml
    assert "正文见表1。" in xml and "正文第二段。" in xml
    assert "表1-1 各模型对比" in xml, "表格 caption 使用当前章内编号和已核对标题"
    assert "模型A" in xml and "0.872" in xml
    assert "式1" in xml and '<m:oMath ' in xml, "公式使用 Word 原生可编辑 OMML"
    assert "Y：审批时长" in xml, "公式符号表"
    assert "参考文献" in xml and "[1] 某研究" in xml and "[2]" in xml


def test_export_docx_embeds_actual_figure():
    doc = _ast_with_all_node_types()
    xml = _document_xml(docx_export.export_docx(doc)["docx"])
    svg = artifact_engine.render_bar_figure("t", ["c"], [1])["artifact"]["svg"]
    assert svg[:20] not in xml and "<svg" not in xml, "SVG 不得内嵌"
    assert '<w:drawing>' in xml and 'r:embed="rIdFigure1"' in xml
    assert "DOCX 导出暂不内嵌图像" not in xml


def test_export_docx_escapes_xml():
    table = artifact_engine.render_table("t", ["列"], [['含<>&"竖线']])["artifact"]
    doc, _ = document_ast.build_ast(
        "academic_paper",
        {"results": "<script>alert(1)</script>"},
        artifacts=[{"kind": "table", "label": "表1", "section": "results",
                    "after_paragraph": -1, "artifact": table}],
    )
    xml = _document_xml(docx_export.export_docx(doc)["docx"])
    assert "<script>" not in xml and "<b>" not in xml
    assert "&lt;script&gt;" in xml and "含&lt;&gt;&amp;\"竖线" in xml


def test_export_docx_pads_short_rows():
    table = artifact_engine.render_table("t", ["甲", "乙"], [["只有一格"]])["artifact"]
    doc, _ = document_ast.build_ast(
        "academic_paper", {"results": "x"},
        artifacts=[{"kind": "table", "label": "表1", "section": "results",
                    "after_paragraph": -1, "artifact": table}],
    )
    xml = _document_xml(docx_export.export_docx(doc)["docx"])
    assert xml.count("<w:tc>") == 4, "表头 2 格 + 数据行补空后 2 格"
    assert "只有一格" in xml


def test_export_docx_endpoint_roundtrip():
    doc = _ast_with_all_node_types()
    res = client.post("/api/v1/export/docx", json={"ast": doc})
    assert res.status_code == 200
    data = res.json()
    assert data["filename"].endswith(".docx")
    assert zipfile.is_zipfile(io.BytesIO(base64.b64decode(data["docx"])))


def test_export_docx_endpoint_rejects_incomplete_ast():
    res = client.post("/api/v1/export/docx", json={"ast": {"nope": 1}})
    assert res.status_code == 400
    assert "无法导出" in res.json()["error"]["message"]
