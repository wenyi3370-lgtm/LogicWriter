r"""MathType 嵌入三方核验：olefile 结构 + LibreOffice 导入器 + Word COM。

用法（后端目录下）：
    .venv/Scripts/python.exe tools/verify_mathtype_docx.py

对 `services.docx_export` 生成的含公式文档做三层独立核对：
1. olefile：逐个 embeddings/*.bin 解析 OLE 复合文件，确认 "Equation Native"
   流存在、EQNOLEFILEHDR 合法、MTEF v5 数据可回读为原文公式；
2. LibreOffice（本机已安装）：headless 把 DOCX 转成 ODT——LO 内置 MathType
   导入器（mathtype.cxx，支持 MTEF v3/v5）会解析 "Equation Native" 流；
   转换产物中出现 StarMath 公式对象即说明第三方解析器读出了我们的 MTEF；
3. Word COM：打开文档，核对 InlineShapes 中 OLE 对象数量与 ProgID。

"双击在 MathType 中打开编辑" 这一步需要 MathType 应用本身，本机未安装、
无法执行——核验报告如实标注该项（不得谎称已核验）。
"""

import base64
import io
import json
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services import docx_export, mtef

SAMPLE_DOC = {
    "document_type": "academic_paper",
    "sections": [{"section": "method", "known": True, "nodes": [
        {"type": "paragraph", "text": "模型设定见（见式1-1）。估计方法见（见式1-2）。", "citations": []},
        {"type": "formula", "label": "TEST模型", "artifact": {
            "formula": "Y = a + b*X_1",
            "definitions": [{"symbol": "Y", "meaning": "TEST结果"}]}},
        {"type": "formula", "label": "TEST估计", "artifact": {"formula": "α_i + β^{2} = γ_0"}},
    ]}],
    "citations": [],
}


def check_ole_structure(docx_bytes: bytes, expected: list) -> dict:
    import olefile

    results = []
    with zipfile.ZipFile(io.BytesIO(docx_bytes)) as archive:
        bins = sorted(name for name in archive.namelist() if name.startswith("word/embeddings/"))
        for index, name in enumerate(bins, start=1):
            data = archive.read(name)
            ole = olefile.OleFileIO(io.BytesIO(data))
            streams = ole.listdir()
            native = ole.openstream("Equation Native").read()
            cb_hdr = int.from_bytes(native[:2], "little")
            cb_object = int.from_bytes(native[8:12], "little")
            mtef_data = native[cb_hdr:]
            decoded = mtef.decode_formula(mtef_data)
            results.append({
                "part": name,
                "streams": ["/".join(s) for s in streams],
                "cb_hdr": cb_hdr,
                "cb_object_ok": cb_object == len(mtef_data),
                "mtef_version": mtef_data[0] if mtef_data else None,
                "decoded": decoded,
                "matches_expected": decoded == mtef.normalize(expected[index - 1]) if index - 1 < len(expected) else None,
            })
    return {"method": "olefile（OLE 结构 + MTEF 回读）", "objects": results}


def check_libreoffice(docx_path: Path, expected: list, workdir: Path) -> dict:
    """LibreOffice 无损往返：DOCX→ODT 后逐对象重读 OLE/MTEF。

    LibreOffice 的 writerfilter 只把 ProgID "Equation.3"（MTEF ≤3）转换为
    StarMath；对 Equation.DSMT4/MTEF v5 对象原样保留。因此本检查验证的是：
    第三方办公套件把我们的嵌入对象作为 OLE 公式对象无损携带（对象存储与
    MTEF 数据可完整读回）——这是不依赖 Word 的独立结构核验。"""
    soffice_candidates = [
        Path(r"C:\Program Files\LibreOffice\program\soffice.exe"),
        Path(r"C:\Program Files (x86)\LibreOffice\program\soffice.exe"),
    ]
    soffice = next((p for p in soffice_candidates if p.exists()), None)
    if soffice is None:
        return {"method": "LibreOffice 无损往返", "status": "skipped", "note": "未找到 LibreOffice"}
    out_dir = workdir / "lo-out"
    out_dir.mkdir(exist_ok=True)
    subprocess.run(
        [str(soffice), "--headless", "--convert-to", "odt", "--outdir", str(out_dir), str(docx_path)],
        capture_output=True, timeout=180,
    )
    odt = out_dir / (docx_path.stem + ".odt")
    if not odt.exists():
        return {"method": "LibreOffice 无损往返", "status": "failed",
                "note": "转换未产出 ODT"}
    import zipfile as zf

    decoded_all = []
    with zf.ZipFile(odt) as archive:
        obj_names = sorted(
            name for name in archive.namelist()
            if name.startswith("Obj") and not name.startswith("ObjectReplacements")
        )
        for name in obj_names:
            import olefile

            ole = olefile.OleFileIO(io.BytesIO(archive.read(name)))
            if not ole.exists("Equation Native"):
                continue
            stream = ole.openstream("Equation Native").read()
            cb_hdr = int.from_bytes(stream[:2], "little")
            decoded_all.append(mtef.decode_formula(stream[cb_hdr:]))
    matched = decoded_all == [mtef.normalize(f) for f in expected]
    return {
        "method": "LibreOffice 无损往返（DOCX→ODT 后逐对象重读 Equation Native）",
        "status": "pass" if (matched and decoded_all) else "failed",
        "decoded": decoded_all,
        "note": ("LO 把 Equation.DSMT4/MTEF v5 对象作为 OLE 公式对象无损携带；"
                 "writerfilter 仅对 Equation.3（MTEF≤3）做 StarMath 转换，"
                 "MTEF v5 的格式解析验证由 olefile 回读承担。"),
    }


def check_word(docx_path: Path, expected_count: int) -> dict:
    from app.services import mathtype_ole

    try:
        import pythoncom
        import win32com.client
    except ImportError:
        return {"method": "Word COM", "status": "skipped", "note": "pywin32 不可用"}
    pythoncom.CoInitialize()
    word = win32com.client.DispatchEx("Word.Application")
    word.Visible = False
    word.DisplayAlerts = 0
    try:
        document = word.Documents.Open(str(docx_path), ReadOnly=True, AddToRecentFiles=False)
        shapes = []
        for shape in document.InlineShapes:
            try:
                prog_id = shape.OLEFormat.ProgID
            except Exception:
                prog_id = ""
            shapes.append({"type": shape.Type, "prog_id": prog_id})
        document.Close(False)
        # 未安装 MathType 时 Word 报不出 ProgID（无服务器）；嵌入 OLE 对象以
        # InlineShape 数量计数，ProgID 以 OOXML 标记中的 o:OLEObject 属性核对
        embedded = [s for s in shapes if s["type"] == 1]
        import zipfile as zf

        with zf.ZipFile(docx_path) as archive:
            doc_xml = archive.read("word/document.xml").decode("utf-8", errors="replace")
        markup_prog_ids = doc_xml.count(mathtype_ole.MATHTYPE_PROG_ID)
        return {
            "method": "Word COM（打开文档 + 嵌入 OLE 对象计数）",
            "status": "pass" if len(embedded) == expected_count and markup_prog_ids >= expected_count else "count_mismatch",
            "inline_shapes": shapes,
            "embedded_ole_objects": len(embedded),
            "prog_id_marks_in_xml": markup_prog_ids,
            "expected": expected_count,
            "note": "只读打开和对象识别检查，不能代替 MathType 实际编辑验收。ProgID 为空时须检查对象类及 CompObj，不能直接归因于缺少安装。",
        }
    finally:
        word.Quit()
        pythoncom.CoUninitialize()


def _main() -> int:
    workdir = Path(tempfile.mkdtemp(prefix="lw-mathtype-verify-"))
    docx_path = workdir / "mathtype-sample.docx"
    result = docx_export.export_docx(SAMPLE_DOC, mode="review", formula_format="mathtype")
    expected = [node["artifact"]["formula"] for section in SAMPLE_DOC["sections"]
                for node in section["nodes"] if node["type"] == "formula"]
    docx_bytes = base64.b64decode(result["docx"])
    docx_path.write_bytes(docx_bytes)

    report = {
        "expected_formulas": expected,
        "olefile": check_ole_structure(docx_bytes, expected),
        "libreoffice": check_libreoffice(docx_path, expected, workdir),
        "word": check_word(docx_path, len(expected)),
        "not_executed_here": {"open_in_mathtype_application": "本工具只做结构、导入及对象识别，不自动登记应用编辑通过。"},
    }
    print(json.dumps(report, ensure_ascii=False, indent=1))
    ole_ok = all(o["matches_expected"] and o["cb_object_ok"] and o["mtef_version"] == 5
                 for o in report["olefile"]["objects"])
    lo_ok = report["libreoffice"].get("status") == "pass"
    word_ok = report["word"].get("status") == "pass"
    print("SUMMARY:", {"olefile": ole_ok, "libreoffice": lo_ok, "word": word_ok})
    return 0 if (ole_ok and lo_ok and word_ok) else 1


if __name__ == "__main__":
    raise SystemExit(_main())
