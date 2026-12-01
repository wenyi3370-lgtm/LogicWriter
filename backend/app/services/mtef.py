"""公式 → MTEF v5（MathType 原生格式）编码器与回读解码器。

按 MathType 官方 MTEF v5 规范（dessci MTEF5 文档；rtf2latex2e 镜像
https://rtf2latex2e.sourceforge.net/MTEF5.html）实现。生成的二进制写入
OLE 对象的 "Equation Native" 流（EQNOLEFILEHDR 头 + MTEF 数据），
ProgID 为 Equation.DSMT4——即 MathType 原生可编辑公式的存储格式。

支持子集（与 Artifact Engine 的公式输入一致）：
- 拉丁字母、数字、希腊字母（Unicode 直写）、常用运算符与括号；
- 下标/上标：`X_1`、`X_{12}`、`X^{n}`（TMPL tmSUB=27 / tmSUP=28）；
- 其余结构（分式、积分、矩阵等）抛 UnsupportedFormula，公式保持
  待处理状态，不得静默降级（v0.4 formula_policy）。

每条公式编码后立即用 decode_formula 回读比对——内容不一致的公式
不允许作为 MathType 对象交付（数量、内容一致性核对的一部分）。
"""

import re
from typing import Any, List, Tuple

# —— MTEF v5 记录类型（规范 §Records）——
END = 0
LINE = 1
CHAR = 2
TMPL = 3
SIZE = 9

# —— TMPL selector（规范 §Template selector）——
TM_ROOT = 10
TM_FRACT = 11
TM_SUB = 27
TM_SUP = 28
TM_SUBSUP = 29

# —— CHAR 选项位 ——
OPT_CHAR_EMBELL = 0x01
OPT_NUDGE = 0x08
# —— LINE 选项位 ——
OPT_LINE_NULL = 0x01

# —— typeface 样式（规范 §Typeface values，编码时偏移 +128）——
TF_TEXT = 1
TF_FUNCTION = 2
TF_VARIABLE = 3
TF_LCGREEK = 4
TF_UCGREEK = 5
TF_SYMBOL = 6
TF_NUMBER = 8

MTEF_VERSION = 5
PLATFORM_WINDOWS = 1
PRODUCT_MATHTYPE = 0
PRODUCT_VERSION = 7
PRODUCT_SUBVERSION = 4
APP_KEY = b"DSMT4\x00"

_SYMBOL_CHARS = set("=+-*/<>()[],.|≤≥≠±×÷{}^_'~")


class UnsupportedFormula(ValueError):
    """公式含未支持结构：保持待处理，不得静默降级。"""


def _char_typeface(ch: str) -> int:
    if "\u03b1" <= ch <= "\u03c9" or ch in "\u03d5\u03f1\u03f5":  # 小写希腊
        return TF_LCGREEK
    if "\u0391" <= ch <= "\u03a9":  # 大写希腊
        return TF_UCGREEK
    if ch.isdigit():
        return TF_NUMBER
    if ch.isalpha():
        return TF_VARIABLE
    if ch in _SYMBOL_CHARS:
        return TF_SYMBOL
    return TF_TEXT


# ---------- 公式文本 → 节点 ----------

def parse_formula(text: str) -> List[Tuple[str, Any]]:
    """线性公式文本 → 节点列表。

    节点：("char", ch) | ("sub", base_nodes, script_nodes)
        | ("sup", base_nodes, script_nodes) | ("subsup", base, sub, sup)。
    下标/上标基只取紧邻的一个字符（X_12 解析为 (X)_1 2？不——取整段
    {..} 或单个字符，连写数字视为整体下标文本的一部分由后续字符接续）。
    """
    nodes: List[Tuple[str, Any]] = []
    i = 0
    raw = (text or "").strip()
    n = len(raw)
    while i < n:
        ch = raw[i]
        if ch.isspace():
            i += 1
            continue
        if ch in "^_":
            if not nodes:
                raise UnsupportedFormula(f"公式以下标/上标开头，无法解析：{raw!r}")
            i += 1
            script, i = _read_group(raw, i)
            kind = "sub" if ch == "_" else "sup"
            # 连续 sub+sup → subsup（X_1^2）
            if i < n and raw[i] in "^_":
                i += 1
                script2, i = _read_group(raw, i)
                if kind == "sub":
                    nodes.append(("subsup", nodes.pop(), script, script2))
                else:
                    nodes.append(("subsup", nodes.pop(), script2, script))
            else:
                nodes.append((kind, nodes.pop(), script))
            continue
        if ch == "\\":
            raise UnsupportedFormula(f"公式包含未支持的 LaTeX 结构：{raw!r}")
        nodes.append(("char", ch))
        i += 1
    return nodes


def _read_group(raw: str, i: int) -> Tuple[List[Tuple[str, Any]], int]:
    """读 ^/_ 的参数：{...} 整组或单个字符；花括号不平衡报不支持。"""
    if i >= len(raw):
        raise UnsupportedFormula(f"下标/上标缺少内容：{raw!r}")
    if raw[i] == "{":
        depth = 0
        j = i
        while j < len(raw):
            if raw[j] == "{":
                depth += 1
            elif raw[j] == "}":
                depth -= 1
                if depth == 0:
                    return parse_formula(raw[i + 1 : j]), j + 1
            j += 1
        raise UnsupportedFormula(f"花括号不平衡：{raw!r}")
    return [("char", raw[i])], i + 1


# ---------- 节点 → MTEF 二进制 ----------

def encode_formula(text: str, *, inline: bool = False) -> bytes:
    """公式文本 → 完整 MTEF v5 流（头部 + SIZE + LINE 内容 + END）。

    行内公式 equation options bit0=1（规范 §MTEF header）。"""
    nodes = parse_formula(text)
    header = bytes(
        [MTEF_VERSION, PLATFORM_WINDOWS, PRODUCT_MATHTYPE, PRODUCT_VERSION, PRODUCT_SUBVERSION]
    )
    app_key = APP_KEY  # MTEF v5 uses a NUL-terminated key, with no length byte.
    eq_options = 0x01 if inline else 0x00
    size_record = bytes([SIZE, 101]) + (-12 * 32).to_bytes(2, "little", signed=True)
    body = _encode_nodes(nodes)
    line = bytes([LINE, 0x00]) + body + bytes([END])
    return header + app_key + bytes([eq_options]) + size_record + line + bytes([END])


def _encode_nodes(nodes: List[Tuple[str, Any]]) -> bytes:
    out = bytearray()
    for node in nodes:
        if node[0] == "char":
            out += _encode_char(node[1])
        elif node[0] in ("sub", "sup", "subsup"):
            out += _encode_script(node)
        else:
            raise UnsupportedFormula(f"未知节点：{node[0]}")
    return bytes(out)


def _encode_char(ch: str) -> bytes:
    typeface = _char_typeface(ch)
    # CHAR：tag, options=0, typeface(+128 偏移), 16 位 MTCode（Unicode）
    return bytes([CHAR, 0x00, typeface + 128]) + ord(ch).to_bytes(2, "little")


def _encode_script(node: Tuple[str, Any]) -> bytes:
    kind = node[0]
    base = node[1]
    if kind == "sub":
        selector = TM_SUB
    elif kind == "sup":
        selector = TM_SUP
    else:
        selector = TM_SUBSUP
    # ScrBoxClass follows its base and always contains subscript and superscript
    # slots. The base is not a child slot (Wiris MTEF v5 subobject order).
    out = bytearray(_encode_nodes(_as_nodes(base)))
    out += bytes([TMPL, 0x00, selector, 0x00, 0x00, 11])  # SIZE_SUB
    sub = node[2] if kind in {"sub", "subsup"} else None
    sup = node[3] if kind == "subsup" else node[2] if kind == "sup" else None
    for script in (sub, sup):
        out += (bytes([LINE, OPT_LINE_NULL]) if script is None else
                bytes([LINE, 0x00]) + _encode_nodes(script) + bytes([END]))
    out += bytes([END, 10])  # template END, SIZE_FULL
    return bytes(out)


def _as_nodes(value: Any) -> List[Tuple[str, Any]]:
    if isinstance(value, list):
        return value
    if isinstance(value, tuple) and value and value[0] == "char":
        return [value]
    return [("char", str(value))]


# ---------- MTEF 二进制 → 线性文本（回读核对） ----------

def decode_formula(data: bytes) -> str:
    """把 MTEF v5 流解码回线性文本（round-trip 核对用）。

    对象逐个读取：模板按 selector 决定槽位数，槽位各是独立对象
    （CHAR 或自带 END 终止的 LINE），模板列表以 END 收尾。"""
    pos = 0

    def u8() -> int:
        nonlocal pos
        value = data[pos]
        pos += 1
        return value

    def u16() -> int:
        nonlocal pos
        value = int.from_bytes(data[pos : pos + 2], "little")
        pos += 2
        return value

    if len(data) < 12 or data[0] != MTEF_VERSION:
        raise UnsupportedFormula("不是完整的 MTEF v5 流")
    try:
        pos = data.index(0, 5) + 2  # NUL-terminated app key, then equation options
    except ValueError:
        raise UnsupportedFormula("MTEF 应用标识未结束") from None

    def read_object() -> str:
        nonlocal pos
        tag = u8()
        if tag == END:  # 防御：空槽
            pos -= 1
            return ""
        if tag in (10, 11, 12, 13, 14):  # FULL/SUB/SUB2/SYM/SUBSYM：单字节
            return ""
        if tag == SIZE:  # 显式磅值形态（本编码器只产生这一种）
            flag = u8()
            if flag == 101:
                pos += 2
            elif flag == 100:
                u8()
                pos += 2
            else:
                pos += 1
            return ""
        options = u8()
        if tag == LINE:
            if options & OPT_LINE_NULL:
                return ""
            return read_list()
        if tag == CHAR:
            if options & OPT_NUDGE:
                _skip_nudge()
            u8()  # typeface（+128 偏移）
            mtcode = u16()
            return chr(mtcode) if mtcode else ""
        if tag == TMPL:
            if options & OPT_NUDGE:
                _skip_nudge()
            selector = u8()
            variation = u8()
            if variation & 0x80:
                variation = (variation & 0x7F) | (u8() << 8)
            u8()  # 模板专属选项
            while data[pos] in (10, 11, 12, 13, 14):
                read_object()
            sub_text = read_object()
            sup_text = read_object()
            if selector == TM_SUB:
                text = f"_{{{sub_text}}}"
            elif selector == TM_SUP:
                text = f"^{{{sup_text}}}"
            elif selector == TM_SUBSUP:
                text = f"_{{{sub_text}}}^{{{sup_text}}}"
            else:
                raise UnsupportedFormula(f"未支持的模板 selector={selector}")
            if u8() != END:
                raise UnsupportedFormula(f"模板列表缺少 END（selector={selector}）")
            return text
        raise UnsupportedFormula(f"MTEF 含未支持记录类型：{tag}")

    def read_list() -> str:
        nonlocal pos
        parts: List[str] = []
        while True:
            if pos >= len(data):
                raise UnsupportedFormula("MTEF 流提前结束（缺少 END）")
            if data[pos] == END:
                pos += 1
                return "".join(parts)
            parts.append(read_object())

    # 顶层：[SIZE 等前置记录] + LINE + 对象列表 + END（规范 §Structure）
    while True:
        tag = u8()
        if tag == SIZE:
            flag = u8()
            if flag == 101:
                pos += 2
            elif flag == 100:
                u8()
                pos += 2
            else:
                pos += 1
            continue
        break
    if tag != LINE:
        raise UnsupportedFormula(f"MTEF 顶层应为 LINE，实际为 {tag}")
    options = u8()
    if options & OPT_LINE_NULL:
        return ""
    return read_list()


def _skip_nudge() -> None:
    """nudge：两字节或六字节（规范 §Nudge values）。占位实现——本编码器不产生 nudge。"""
    raise UnsupportedFormula("不预期 MTEF 流包含 nudge")


def normalize(text: str) -> str:
    """round-trip 比对基准：标准线性形（无空白；下标/上标一律带花括号，
    与 decode_formula 的输出约定一致）。"""
    nodes = parse_formula(text)
    return _serialize(nodes)


def _serialize(nodes: List[Tuple[str, Any]]) -> str:
    parts: List[str] = []
    for node in nodes:
        if node[0] == "char":
            parts.append(node[1])
        elif node[0] == "sub":
            parts.append(f"{_serialize(_as_nodes(node[1]))}_{{{_serialize(node[2])}}}")
        elif node[0] == "sup":
            parts.append(f"{_serialize(_as_nodes(node[1]))}^{{{_serialize(node[2])}}}")
        else:  # subsup
            parts.append(
                f"{_serialize(_as_nodes(node[1]))}_{{{_serialize(node[2])}}}^{{{_serialize(node[3])}}}"
            )
    return "".join(parts)


def linear_text(text: str) -> str:
    """公式的线性预览文本（WMF 预览用）：下标/上标平铺。"""
    try:
        nodes = parse_formula(text)
    except UnsupportedFormula:
        return text
    out: List[str] = []

    def walk(items: List[Tuple[str, Any]]) -> None:
        for node in items:
            if node[0] == "char":
                out.append(node[1])
            elif node[0] in ("sub", "sup"):
                walk(_as_nodes(node[1]))
                walk(node[2])
            else:  # subsup：base + sub + sup
                walk(_as_nodes(node[1]))
                walk(node[2])
                walk(node[3])

    walk(nodes)
    return "".join(out).strip()


_FORMULA_LATIN = re.compile(r"^[A-Za-z0-9\u0391-\u03c9=+\-*/().,|≤≥≠±×÷^_{}\[\]\s]+$")


def is_supported(text: str) -> bool:
    """是否属于受支持子集（快速预判；最终以 encode 成功为准）。"""
    return bool(text) and bool(_FORMULA_LATIN.match(text))
