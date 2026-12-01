"""Editable Office Math (OMML), independent of Word/MathType installation.

Only explicit supported syntax is accepted. Unknown commands remain review gaps.
"""
import re
from xml.sax.saxutils import escape

from app.services.mtef import UnsupportedFormula

NAMESPACE = "http://schemas.openxmlformats.org/officeDocument/2006/math"
POLICY_VERSION = "2026-10-25-word-native-v1"
INLINE = re.compile(r"\$([^$\n]+)\$|\\\((.+?)\\\)|\\\[(.+?)\\\]")
SYMBOLS = dict(zip(
    "alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu nu xi omicron pi rho sigma tau upsilon phi chi psi omega".split(),
    "αβγδεζηθικλμνξοπρστυφχψω"))
SYMBOLS.update({"Gamma": "Γ", "Delta": "Δ", "Theta": "Θ", "Lambda": "Λ", "Xi": "Ξ", "Pi": "Π",
                "Sigma": "Σ", "Phi": "Φ", "Psi": "Ψ", "Omega": "Ω", "times": "×", "cdot": "·",
                "leq": "≤", "geq": "≥", "neq": "≠", "pm": "±", "infty": "∞"})


def _run(text):
    style = "i" if text.isalpha() else "p"
    return f'<m:r><m:rPr><m:sty m:val="{style}"/></m:rPr><m:t>' + escape(text) + '</m:t></m:r>'


class _Parser:
    def __init__(self, text):
        self.text, self.pos, self.depth = text, 0, 0

    def skip(self):
        while self.pos < len(self.text) and self.text[self.pos].isspace():
            self.pos += 1

    def group(self):
        self.skip()
        if self.pos >= len(self.text) or self.text[self.pos] != "{":
            raise UnsupportedFormula("分式、根式等结构的参数须用花括号标记")
        self.pos += 1
        self.depth += 1
        if self.depth > 20:
            raise UnsupportedFormula("公式嵌套超过 20 层")
        value = self.sequence(True)
        self.depth -= 1
        if not value:
            raise UnsupportedFormula("公式结构参数不能为空")
        return value

    def atom(self):
        self.skip()
        if self.pos >= len(self.text):
            raise UnsupportedFormula("公式缺少参数")
        ch = self.text[self.pos]
        if ch == "{":
            return self.group()
        if ch in "}_^$":
            raise UnsupportedFormula("公式上下标或花括号不完整")
        self.pos += 1
        if ch != "\\":
            if ord(ch) < 32 or ch in "&":
                raise UnsupportedFormula("公式含未支持的控制符或矩阵分隔符")
            return _run(ch)
        match = re.match(r"[A-Za-z]+", self.text[self.pos:])
        if not match:
            raise UnsupportedFormula("未支持的公式转义")
        command = match.group()
        self.pos += len(command)
        if command in SYMBOLS:
            return _run(SYMBOLS[command])
        if command == "frac":
            numerator, denominator = self.group(), self.group()
            return f'<m:f><m:num>{numerator}</m:num><m:den>{denominator}</m:den></m:f>'
        if command == "sqrt":
            value = self.group()
            return '<m:rad><m:radPr><m:degHide m:val="1"/></m:radPr><m:deg/><m:e>' + value + '</m:e></m:rad>'
        if command in {"sum", "prod", "int", "iint", "oint"}:
            scripts = self.scripts()
            value = self.group()
            symbol = {"sum": "∑", "prod": "∏", "int": "∫", "iint": "∬", "oint": "∮"}[command]
            return (f'<m:nary><m:naryPr><m:chr m:val="{symbol}"/>'
                    f'<m:subHide m:val="{int("_" not in scripts)}"/>'
                    f'<m:supHide m:val="{int("^" not in scripts)}"/></m:naryPr>'
                    f'<m:sub>{scripts.get("_", "")}</m:sub><m:sup>{scripts.get("^", "")}</m:sup>'
                    f'<m:e>{value}</m:e></m:nary>')
        if command == "begin":
            match = re.match(r"\{(matrix|pmatrix|bmatrix)\}", self.text[self.pos:])
            if not match:
                raise UnsupportedFormula("只支持 matrix、pmatrix 和 bmatrix 矩阵环境")
            environment = match[1]
            self.pos += len(match[0])
            start, cursor, nesting = self.pos, self.pos, 1
            # Balance nested environments before splitting rows/cells. Their separators
            # belong to the nested matrix, not the enclosing one.
            while nesting:
                token = re.search(r"\\(begin|end)\{(matrix|pmatrix|bmatrix)\}", self.text[cursor:])
                if not token:
                    raise UnsupportedFormula("矩阵环境未结束")
                begin, end = cursor + token.start(), cursor + token.end()
                nesting += 1 if token[1] == "begin" else -1
                if not nesting:
                    if token[2] != environment:
                        raise UnsupportedFormula("矩阵环境名称不匹配")
                    content = self.text[start:begin]
                    self.pos = end
                    break
                cursor = end
            rows, row, cell, depth = [], [], [], 0
            for token in re.split(r"(\\begin\{(?:matrix|pmatrix|bmatrix)\}|\\end\{(?:matrix|pmatrix|bmatrix)\}|\\\\|&)", content):
                if token.startswith(r"\begin{"):
                    depth += 1
                elif token.startswith(r"\end{"):
                    depth -= 1
                if depth == 0 and token in {"&", r"\\"}:
                    row.append("".join(cell))
                    cell = []
                    if token == r"\\":
                        rows.append(row)
                        row = []
                else:
                    cell.append(token)
            row.append("".join(cell))
            rows.append(row)
            if len(rows) > 20 or max(map(len, rows)) > 20 or len({len(r) for r in rows}) != 1:
                raise UnsupportedFormula("矩阵须为不超过 20 行、20 列的规则矩阵")
            cells = []
            for row in rows:
                parsed = []
                for value in row:
                    parser = _Parser(value)
                    parser.depth = self.depth + 1
                    if parser.depth > 20 or not value.strip():
                        raise UnsupportedFormula("矩阵单元不能为空或嵌套过深")
                    parsed.append('<m:e>' + parser.sequence() + '</m:e>')
                cells.append('<m:mr>' + ''.join(parsed) + '</m:mr>')
            matrix = '<m:m>' + ''.join(cells) + '</m:m>'
            if environment == "matrix":
                return matrix
            left, right = ("(", ")") if environment == "pmatrix" else ("[", "]")
            return f'<m:d><m:dPr><m:begChr m:val="{left}"/><m:endChr m:val="{right}"/></m:dPr><m:e>{matrix}</m:e></m:d>'
        if command in {"sin", "cos", "tan", "log", "ln", "exp", "lim", "min", "max"}:
            return '<m:r><m:rPr><m:sty m:val="p"/></m:rPr><m:t>' + command + '</m:t></m:r>'
        raise UnsupportedFormula(f"Word 原生公式暂不支持命令 {command}")

    def scripts(self):
        scripts = {}
        while True:
            self.skip()
            if self.pos >= len(self.text) or self.text[self.pos] not in "_^":
                return scripts
            marker = self.text[self.pos]
            self.pos += 1
            if marker in scripts:
                raise UnsupportedFormula("同一对象重复设置上下标")
            scripts[marker] = self.atom()

    def sequence(self, grouped=False):
        items = []
        while True:
            self.skip()
            if self.pos == len(self.text):
                if grouped:
                    raise UnsupportedFormula("公式花括号未结束")
                break
            if self.text[self.pos] == "}":
                if not grouped:
                    raise UnsupportedFormula("公式存在多余的右花括号")
                self.pos += 1
                break
            base = self.atom()
            scripts = self.scripts()
            if len(scripts) == 2:
                base = f'<m:sSubSup><m:e>{base}</m:e><m:sub>{scripts["_"]}</m:sub><m:sup>{scripts["^"]}</m:sup></m:sSubSup>'
            elif scripts:
                marker = next(iter(scripts))
                tag, slot = ("sSub", "sub") if marker == "_" else ("sSup", "sup")
                base = f'<m:{tag}><m:e>{base}</m:e><m:{slot}>{scripts[marker]}</m:{slot}></m:{tag}>'
            items.append(base)
        return "".join(items)


def equation(text: str) -> str:
    if not isinstance(text, str) or not text.strip() or len(text) > 4000:
        raise UnsupportedFormula("公式不能为空且不能超过 4000 字符")
    body = _Parser(text.strip()).sequence()
    return f'<m:oMath xmlns:m="{NAMESPACE}">{body}</m:oMath>'


def inline_expression(marked: str) -> str:
    match = INLINE.fullmatch(marked)
    if not match:
        raise UnsupportedFormula("行内公式请使用 $...$、\\(...\\) 或公式节点明确标记")
    return next(group for group in match.groups() if group is not None)


def policy() -> dict:
    return {"id": "mathtype_required", "version": POLICY_VERSION, "required": True,
            "default_format": "word_native", "decision": "用户于 2026-10-25 明确改用 Word 内置公式编辑器",
            "rules": ["Word 默认交付为可编辑的原生公式 OMML，不依赖 MathType 授权。",
                      "公式及变量须来自本用户当前类别已确认资料，不编造模型或推导。",
                      "无法转换的公式列为待处理，不能以图片或普通文本宣称完成。",
                      "历史 MathType 导出仅在明确选择时保留，不能把旧格式检查记录用于新格式终稿。"]}
