"""MathType OLE 对象构造：Equation.DSMT4 复合文件 + WMF 预览图。

产出即 Word「嵌入对象」里存放的 word/embeddings/oleObjectN.bin：
- "Equation Native" 流 = EQNOLEFILEHDR（28 字节）+ MTEF v5 数据；
- 附带 "\\x01Ole" 标记流（嵌入式 OLE 的常规伴随流）。

预览图是手写 WMF（零第三方依赖，与导出器同哲学）：用 Times New Roman
把公式的线性文本画出来。MathType 用户双击对象时由 MTEF 数据打开编辑，
预览图只承担未安装 MathType 时的可见性。

ProgID 用 Equation.DSMT4（MathType 4+ 的注册 ProgID）。
"""

import struct
from uuid import UUID
from typing import Any, Dict, Tuple

from app.services import mtef

MATHTYPE_PROG_ID = "Equation.DSMT4"
MATHTYPE_CLSID = "{0002CE03-0000-0000-C000-000000000046}"
_OLE_CLASSES = {MATHTYPE_PROG_ID: MATHTYPE_CLSID,
                "Equation.3": "{0002CE02-0000-0000-C000-000000000046}"}


def _eqn_native_stream(mtef_data: bytes) -> bytes:
    """EQNOLEFILEHDR（28 字节）+ MTEF 数据。"""
    header = struct.pack(
        "<HIHIIIII",
        0x1C,        # cbHdr：EQNOLEFILEHDR 固定 28 字节
        0x00020000,  # version
        0,           # cf（剪贴板格式，嵌入场景由 OOXML ProgID 决定）
        len(mtef_data),  # cbObject
        0, 0, 0, 0,      # reserved
    )
    return header + mtef_data


def _compobj_stream(prog_id: str, clipboard_format: str = "MathType EF") -> bytes:
    """\x01CompObj 流（ObjectHeader，非流式变体）：携带用户类型与 ProgID，
    供 Word/资源管理器识别对象类型。结构按 MS-OLEDS ObjectHeader 惯例：
    MS-OLEDS 2.3.7/2.3.8 要求 28 字节头，后面才是 ANSI 字符串。
    旧实现缺少其中 16 字节，Word 因而不能读取对象类型。"""
    def lpstr(text: str) -> bytes:
        raw = text.encode("ascii") + b"\x00"
        return len(raw).to_bytes(4, "little") + raw

    header = (b"\x01\x00\xfe\xff" + b"\x03\x0a\x00\x00" + b"\xff\xff\xff\xff" +
              UUID(_OLE_CLASSES[prog_id]).bytes_le)
    return header + lpstr("MathType Equation") + lpstr(clipboard_format) + lpstr(prog_id)


def build_ole_bytes(formula: str, *, inline: bool = False,
                    prog_id: str = MATHTYPE_PROG_ID,
                    clipboard_format: str = "MathType EF") -> bytes:
    """公式 → OLE 复合文件字节（Equation Native + \\x01Ole + \\x01CompObj）。"""
    try:
        import pythoncom
        from win32com import storagecon
    except ImportError as exc:
        raise mtef.UnsupportedFormula("MathType 兼容格式需要 Windows 和 pywin32，当前可使用 Word 原生公式。") from exc

    if prog_id not in _OLE_CLASSES:
        raise mtef.UnsupportedFormula("未登记的 OLE 公式对象类型")

    mtef_data = mtef.encode_formula(formula, inline=inline)
    # 写入前先回读核对：内容不一致的公式不允许作为 MathType 对象交付
    decoded = mtef.decode_formula(mtef_data)
    if decoded != mtef.normalize(formula):
        raise mtef.UnsupportedFormula(f"公式 MTEF 回读不一致：{formula!r} → {decoded!r}")

    import tempfile
    from pathlib import Path

    with tempfile.TemporaryDirectory(prefix="lw-mtef-", ignore_cleanup_errors=True) as tmp:
        path = Path(tmp) / "equation.bin"
        mode = storagecon.STGM_CREATE | storagecon.STGM_READWRITE | storagecon.STGM_SHARE_EXCLUSIVE
        storage = pythoncom.StgCreateDocfile(str(path), mode, 0)
        try:
            storage.SetClass(pythoncom.MakeIID(_OLE_CLASSES[prog_id]))
            _write_stream(storage, "Equation Native", _eqn_native_stream(mtef_data))
            _write_stream(storage, "\x01Ole", b"\x01\x00\x00\x00")
            _write_stream(storage, "\x01CompObj", _compobj_stream(prog_id, clipboard_format))
            storage.Commit(storagecon.STGC_DEFAULT)
        finally:
            # 显式释放 IStorage 句柄，否则文件被 COM 锁住，临时目录清理会失败
            del storage
            pythoncom.CoFreeUnusedLibraries()
        return path.read_bytes()


def _write_stream(storage: Any, name: str, data: bytes) -> None:
    from win32com import storagecon

    mode = storagecon.STGM_WRITE | storagecon.STGM_SHARE_EXCLUSIVE
    stream = storage.CreateStream(name, mode, 0, 0)
    stream.Write(data)


# ---------- WMF 预览 ----------

_WMF_PLACEABLE_KEY = 0x9AC6CDD7
META_SETMAPMODE = 0x0103
META_SETWINDOWORG = 0x020B
META_SETWINDOWEXT = 0x020C
META_CREATEFONTINDIRECT = 0x02FF
META_SELECTOBJECT = 0x012D
META_TEXTOUT = 0x0521
META_DELETEOBJECT = 0x0108
META_EOF = 0x0000


def _record(function: int, params: Tuple[int, ...]) -> bytes:
    """一条 WMF 记录：DWORD 尺寸（含自身，单位：字）+ 功能字 + 参数字。"""
    words = len(params)
    size = 3 + words
    return struct.pack("<I H", size, function) + struct.pack(f"<{words}H", *params)


def build_preview_wmf(text: str) -> bytes:
    """公式的 WMF 预览：Times New Roman 线性文本（HiMetric 级简单版）。"""
    display = (text or "").strip() or " "
    width_units = max(60 * len(display), 300)   # 每字符约 3pt 宽（60 单位/pt）
    height_units = 400                           # 约 20pt 高
    records = bytearray()
    records += _record(META_SETMAPMODE, (1,))    # MM_TEXT
    records += _record(META_SETWINDOWORG, (0, 0))
    records += _record(META_SETWINDOWEXT, (width_units, height_units))
    # LOGFONT：height 30（约 11pt），Times New Roman
    facename = "Times New Roman".encode("ascii") + b"\x00"
    facename = facename.ljust(32, b"\x00")
    logfont = struct.pack(
        "<hhhhh B B B B B B B B",
        -30, 0, 0, 0, 400,  # 高度（负值=字符高度）、宽、倾角、方向、常规粗细
        0, 0, 0, 1,         # 斜体、下划线、删除线、DEFAULT_CHARSET
        0, 2, 2, 34,        # 输出精度、裁剪精度、PROOF_QUALITY、DEFAULT_PITCH|FF_ROMAN
    ) + facename
    records += _record(META_CREATEFONTINDIRECT, struct.unpack(f"<{len(logfont)//2}H", logfont))
    records += _record(META_SELECTOBJECT, (0,))
    encoded = display.encode("gbk", errors="replace")
    padded = encoded + (b"\x00" if len(encoded) % 2 else b"")
    text_words = struct.unpack(f"<{len(padded)//2}H", padded)
    records += _record(META_TEXTOUT, (len(encoded), *text_words, 60, 20))
    records += _record(META_DELETEOBJECT, (0,))
    records += _record(META_EOF, ())

    header_words = 9
    total_words = header_words + len(records) // 2
    standard = struct.pack(
        "<HHHHHHH", 1, header_words, 0x0300, total_words, 1, total_words, 0
    )
    # placeable 头（Word/WPS 识别更稳）：键 + 句柄 + bbox + inch + 校验和
    # 校验和 = 前 10 个字（键 2 字 + 句柄 + bbox 4 字 + inch 前占位不含）按规范为键、句柄、bbox 的 XOR
    key_low, key_high = _WMF_PLACEABLE_KEY & 0xFFFF, _WMF_PLACEABLE_KEY >> 16
    bbox = (0, 0, width_units, height_units)
    checksum = key_low ^ key_high
    for value in bbox:
        checksum ^= value
    placeable = (
        struct.pack("<HHHHHHH", key_low, key_high, 0, *bbox)
        + struct.pack("<IH", 1440, checksum & 0xFFFF)
    )
    return placeable + standard + bytes(records)


def build_object(formula: str, *, inline: bool = False,
                 prog_id: str = MATHTYPE_PROG_ID,
                 clipboard_format: str = "MathType EF") -> Dict[str, Any]:
    """完整 MathType 嵌入对象：OLE 复合文件 + WMF 预览 + 展示文本。

    返回 {ole, wmf, preview_text, mtef_roundtrip, prog_id}。
    公式不受支持时抛 UnsupportedFormula（调用方把该公式保持为待处理）。

    prog_id 默认 Equation.DSMT4（MathType 4+）；核验工具可用 "Equation.3"
    生成孪生对象，让 LibreOffice 的 MathType 导入器独立解析同一份 MTEF。"""
    preview_text = mtef.linear_text(formula)
    ole = build_ole_bytes(formula, inline=inline, prog_id=prog_id,
                          clipboard_format=clipboard_format)
    wmf = build_preview_wmf(preview_text)
    return {
        "ole": ole,
        "wmf": wmf,
        "preview_text": preview_text,
        "mtef_roundtrip": "pass",
        "prog_id": prog_id,
    }
