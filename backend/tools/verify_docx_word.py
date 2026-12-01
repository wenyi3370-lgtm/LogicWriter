r"""Word 实机验收：用本机 Word（COM）打开导出的 DOCX，核对七类强制格式。

用法（后端目录下）：
    .venv/Scripts/python.exe tools/verify_docx_word.py

流程：
1. 用 services.docx_export 生成覆盖全部样式角色的样例文档（含图表与四级标题）；
2. 通过 COM 启动本机 Word 打开（只读），逐段读取字体、字号、加粗、段前段后、
   固定行距、对齐与首行缩进；
3. 与 REQUIRED_STYLES 逐项比对，输出逐项 JSON 结果；
4. 退出 Word 进程，删除临时文件。文档不会被修改。

网页/Markdown 预览不能代替本验收（执行提示词第七节）。
"""

import base64
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services import docx_export

SAMPLE_DOC = {
    "document_type": "academic_paper",
    "sections": [
        {"section": "abstract", "known": True, "nodes": [
            {"type": "paragraph", "text": "这是摘要正文，用于核对正文样式。", "citations": []},
        ]},
        {"section": "method", "known": True, "nodes": [
            {"type": "paragraph", "text": "第一章标题下的正文段落。\n1.1 数据来源\n二级标题下的正文段落。\n1.1.1 采样细节\n三级标题下的正文段落。\n（1）四级条目一\n四级条目正文。", "citations": []},
            {"type": "table", "label": "TEST表", "artifact": {"headers": ["列A", "列B"], "rows": [["1", "2"]]}},
            {"type": "figure", "label": "TEST图", "artifact": {"svg": "<svg xmlns='http://www.w3.org/2000/svg'/>"}},
            {"type": "paragraph", "text": "正文引用（见表1-1）。", "citations": []},
        ]},
    ],
    "citations": [{"id": 1, "title": "TEST引用，仅供排版核对"}],
}

# 段落文本 → 期望样式（与 docx_export.REQUIRED_STYLES 对应）
EXPECTATIONS = [
    ("学术论文", "doc_title"),
    ("摘要", "heading_1"),
    ("这是摘要正文，用于核对正文样式。", "body"),
    ("研究方法", "heading_1"),
    ("第一章标题下的正文段落。", "body"),
    ("1.1 数据来源", "heading_2"),
    ("1.1.1 采样细节", "heading_3"),
    ("（1）四级条目一", "heading_4"),
    ("表1-1 TEST表", "table_caption"),
    ("图1-1 TEST图", "figure_caption"),
    ("参考文献", "heading_1"),
]


def _write_sample(path: Path) -> dict:
    result = docx_export.export_docx(SAMPLE_DOC)
    path.write_bytes(base64.b64decode(result["docx"]))
    return result


def _main() -> int:
    workdir = Path(tempfile.mkdtemp(prefix="lw-word-verify-"))
    sample = workdir / "sample.docx"
    export_result = _write_sample(sample)
    print("export problems:", export_result["problems"])

    import win32com.client
    import pythoncom

    pythoncom.CoInitialize()
    word = win32com.client.DispatchEx("Word.Application")
    word.Visible = False
    word.DisplayAlerts = 0
    report = []
    try:
        document = word.Documents.Open(str(sample), ReadOnly=True, AddToRecentFiles=False)
        for paragraph in document.Paragraphs:
            text = paragraph.Range.Text.strip().rstrip("\r\x07")
            style_id = next((sid for needle, sid in EXPECTATIONS if text == needle), None)
            if style_id is None:
                continue
            font = paragraph.Range.Font
            fmt = paragraph.Format
            east_asia = font.NameFarEast
            latin = font.NameAscii
            size_pt = round(font.Size, 1)
            bold = bool(font.Bold)  # 1=True, 0=False
            line_rule = fmt.LineSpacingRule  # 4 = wdLineSpaceExactly
            line_pt = round(fmt.LineSpacing, 1) if line_rule == 4 else None
            before = round(fmt.SpaceBefore, 1)
            after = round(fmt.SpaceAfter, 1)
            align = fmt.Alignment  # 0 left / 1 center / 3 justify
            indent_chars = round(fmt.CharacterUnitFirstLineIndent, 1)
            report.append({
                "text": text, "style": style_id,
                "east_asia": east_asia, "latin": latin, "size_pt": size_pt,
                "bold": bold, "line_rule_exact": line_rule == 4, "line_pt": line_pt,
                "before_pt": before, "after_pt": after,
                "align": {0: "left", 1: "center", 3: "both", 2: "right"}.get(align, align),  # OOXML 两端对齐叫 both
                "first_line_indent_chars": indent_chars,
            })
        document.Close(False)
    finally:
        word.Quit()
        pythoncom.CoUninitialize()

    expected = docx_export.REQUIRED_STYLES
    failures = []
    missing = {needle for needle, _ in EXPECTATIONS} - {row["text"] for row in report}
    if missing:
        print("FAILED: expected paragraphs missing", sorted(missing))
        return 1
    for row in report:
        spec = expected[row["style"]]
        checks = {
            "east_asia": row["east_asia"] == spec["east_asia"],
            "size_pt": abs(row["size_pt"] - spec["size"] / 2) < 0.2,
            "bold": row["bold"] == bool(spec.get("bold")),
            "latin": not spec.get("latin") or row["latin"] == spec["latin"],
            "line_exact": (not spec.get("line")) or row["line_rule_exact"],
            "line_pt": (not spec.get("line")) or abs((row["line_pt"] or 0) - spec["line"] / 20) < 0.5,
            "before_pt": abs(row["before_pt"] - spec["before"] / 20) < 0.6,
            "after_pt": abs(row["after_pt"] - spec["after"] / 20) < 0.6,
            "align": (not spec.get("align")) or row["align"] == spec["align"],
            "indent_chars": (not spec.get("indent")) or abs(row["first_line_indent_chars"] - 2) < 0.2,
        }
        row["checks"] = checks
        if not all(checks.values()):
            failures.append(row)

    print(json.dumps(report, ensure_ascii=False, indent=1))
    if failures:
        print(f"FAILED {len(failures)} paragraphs:")
        for row in failures:
            print(" -", row["text"][:30], row["checks"])
        return 1
    print("WORD VERIFY OK: all expected sampled paragraphs match required styles")
    print("TEST formatting fixture only. Figure content, MathType editing and real-material human review are not accepted by this check.")
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
