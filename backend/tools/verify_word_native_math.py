"""Generate TEST OMML, then edit/save/reopen it through Word's object API.

No desktop input, Computer Use, private documents, credentials or real database.
"""
import argparse
import base64
import hashlib
import json
import shutil
import sys
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services import artifact_engine, docx_export, word_math

FORMULAS = ["Y=a+b*X_1", "α_i+β^{2}=γ_0", r"\frac{a+b}{c}", r"\sqrt{X_1^2+Y^2}", "x_i^2",
            r"\sum_{i=1}^{n}{x_i}", r"\int_0^1{x^2 dx}", r"A=\begin{bmatrix}a&b\\c&d\end{bmatrix}"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=True)
    nodes = [{"type": "paragraph", "text": "TEST 行内公式 $E=mc^2$。" +
              "".join(f"独立公式（见式1-{n}）。" for n in range(1, len(FORMULAS) + 1)) +
              "测试数据图（见图1-1）。测试数据表（见表1-1）。"}]
    nodes += [{"type": "formula", "label": f"TEST公式{n}", "artifact": {"formula": formula}}
              for n, formula in enumerate(FORMULAS, 1)]
    nodes += [{"type": "figure", "label": "TEST图", "artifact": artifact_engine.render_bar_figure(
        "TEST可见数据图", ["TEST甲", "TEST乙"], [1, 2])["artifact"]},
        {"type": "table", "label": "TEST表", "artifact": artifact_engine.render_table(
            "TEST原生表格", ["项目", "数值"], [["TEST甲", "1"], ["TEST乙", "2"]])["artifact"]}]
    ast = {"document_type": "academic_paper", "sections": [{"section": "method", "nodes": nodes}], "citations": []}
    result = docx_export.export_docx(ast, title_text="TEST Word 原生可编辑公式，非正式研究材料")
    original = out / "word-native-formulas.docx"
    edited = out / "word-native-formulas-edited.docx"
    original.write_bytes(base64.b64decode(result["docx"]))
    shutil.copy2(original, edited)
    with zipfile.ZipFile(original) as archive:
        xml = ET.fromstring(archive.read("word/document.xml"))
        native_count = len(xml.findall(".//{" + word_math.NAMESPACE + "}oMath"))
        assert native_count == len(FORMULAS) + 1 and not any(n.startswith("word/embeddings/") for n in archive.namelist())
        assert archive.read("word/media/figure1.png").startswith(b"\x89PNG")
    report = {"test_artifact": True, "format": "OMML", "source_validation": result["compliance"]["sources"],
              "formal_content_review": False, "structure_count": native_count,
              "original_sha256": hashlib.sha256(original.read_bytes()).hexdigest()}
    import pythoncom
    import win32com.client

    pythoncom.CoInitialize()
    word = win32com.client.DispatchEx("Word.Application")
    word.Visible = False
    word.DisplayAlerts = 0
    document = None
    try:
        document = word.Documents.Open(str(edited), ReadOnly=False, AddToRecentFiles=False)
        assert document.OMaths.Count == len(FORMULAS) + 1, "Word did not recognize all native equations"
        report["word_images"] = document.InlineShapes.Count
        report["word_tables"] = document.Tables.Count
        assert document.InlineShapes.Count == 1 and document.Tables.Count == 1
        report["before"] = [e.Range.Text for e in document.OMaths]
        target = document.OMaths.Item(1).Range
        target.Text = "E=mc^3"
        if not target.OMaths.Count:
            document.OMaths.Add(target)
        target.OMaths.Item(1).BuildUp()
        document.Save()
        document.Close(False)
        document = word.Documents.Open(str(edited), ReadOnly=True, AddToRecentFiles=False)
        report["after_reopen"] = [e.Range.Text for e in document.OMaths]
        report["word_native_count_after_reopen"] = document.OMaths.Count
        assert document.OMaths.Count == len(FORMULAS) + 1
        assert document.InlineShapes.Count == 1 and document.Tables.Count == 1
        assert "3" in report["after_reopen"][0] and report["before"][0] != report["after_reopen"][0]
        assert report["before"][1:] == report["after_reopen"][1:], "Other equations changed during editing"
        document.Close(False)
        document = None
        report["word_edit_save_reopen"] = "passed"
        report["edited_sha256"] = hashlib.sha256(edited.read_bytes()).hexdigest()
    finally:
        if document is not None:
            document.Close(False)
        word.Quit()
        pythoncom.CoUninitialize()
        (out / "word-native-check.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=True))


if __name__ == "__main__":
    main()
