"""服务层 — Artifact Engine：表格渲染 / 数据柱状图 / 公式校验（v0.7）。

补充规划第八章红线：
- 没有真实数据就不生成伪表、伪图——数据由用户提供，服务只做渲染与校验；
- 图形完全由真实数据渲染，SVG 由本服务直接产出，不引第三方绘图依赖；
- 不做装饰性插图。
"""

import math
import re
from typing import Any, Dict, List

# SVG 尺寸与边距（学术风格：素色、无装饰）
_SVG_W, _SVG_H = 680, 360
_MARGIN_LEFT, _MARGIN_RIGHT, _MARGIN_TOP, _MARGIN_BOTTOM = 64, 24, 32, 48
_BAR_COLOR = "#4C78A8"
_AXIS_COLOR = "#333333"
_GRID_COLOR = "#DDDDDD"
_TEXT_COLOR = "#333333"

# 公式中的常见函数名，不算「未定义变量」
_FUNCTION_NAMES = {
    "sin", "cos", "tan", "log", "ln", "exp", "sqrt", "abs", "max", "min", "sum", "avg",
}
_SYMBOL_TOKEN = re.compile(r"\b[A-Za-z][A-Za-z0-9_]*\b")
_VALID_SYMBOL = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")


def _xml_escape(text: str) -> str:
    return (
        str(text)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def _fmt_value(v: float) -> str:
    """数值标签：整数不带小数，小数保留至多 4 位。"""
    if float(v).is_integer():
        return str(int(v))
    return f"{v:.4f}".rstrip("0").rstrip(".")


# ---------------- 表格 ----------------

def render_table(title: str, headers: List[str], rows: List[List[Any]]) -> Dict[str, Any]:
    """渲染表格。没有数据就拒绝生成，不做伪表（红线）。

    - headers 为空或 rows 为空：ValueError（无数据即无表格）；
    - 某行列数与表头不一致：逐行报告 column_mismatch，整表标记 valid=False。
    """
    if not headers or not any(h.strip() for h in headers):
        raise ValueError("表格缺少表头，无法渲染")
    if not rows:
        raise ValueError("表格没有数据行，拒绝生成无真实数据的表格")

    col_count = len(headers)
    problems: List[Dict[str, Any]] = []
    norm_rows: List[List[str]] = []
    for idx, row in enumerate(rows, start=1):
        cells = [str(c) for c in row]
        if len(cells) != col_count:
            problems.append(
                {
                    "type": "column_mismatch",
                    "row": idx,
                    "expected": col_count,
                    "actual": len(cells),
                    "message": f"第 {idx} 行有 {len(cells)} 列，与表头 {col_count} 列不一致",
                }
            )
        norm_rows.append(cells)

    artifact = {
        "artifact_type": "table",
        "title": title,
        "headers": [str(h) for h in headers],
        "rows": norm_rows,
        "col_count": col_count,
        "row_count": len(norm_rows),
        "valid": not problems,
    }
    return {"artifact": artifact, "problems": problems}


# ---------------- 柱状图 ----------------

def _nice_max(v: float) -> float:
    """把 y 轴上限取整到 1/2/5 × 10^n，刻度更干净。"""
    if v <= 0:
        return 1.0
    exp = math.floor(math.log10(v))
    base = 10 ** exp
    for m in (1, 2, 5, 10):
        if v <= m * base:
            return m * base
    return 10 * base


def render_bar_figure(title: str, categories: List[str], values: List[float], unit: str = "") -> Dict[str, Any]:
    """渲染基础柱状图 SVG。图形完全由真实数据渲染（红线）。

    - 任一输入为空、长度不一致、含非数值：ValueError（数据不合法即不渲染）；
    - 输出自产 SVG 字符串，零第三方绘图依赖。
    """
    if not categories or not values:
        raise ValueError("柱状图缺少类别或数值，拒绝渲染无数据的图形")
    if len(categories) != len(values):
        raise ValueError(f"类别数 {len(categories)} 与数值数 {len(values)} 不一致，拒绝渲染")
    nums: List[float] = []
    for v in values:
        try:
            n = float(v)
        except (TypeError, ValueError):
            raise ValueError(f"数值项不是数字：{v!r}，拒绝用编造数值渲染图形")
        if not math.isfinite(n):
            raise ValueError(f"数值项不是有限数字（NaN 或无穷大）：{v!r}，拒绝渲染")
        nums.append(n)
    if any(n < 0 for n in nums):
        raise ValueError("柱状图暂不支持负值，请检查数据")

    top = _nice_max(max(nums) if max(nums) > 0 else 1.0)
    plot_w = _SVG_W - _MARGIN_LEFT - _MARGIN_RIGHT
    plot_h = _SVG_H - _MARGIN_TOP - _MARGIN_BOTTOM
    n = len(nums)
    slot = plot_w / n
    bar_w = slot * 0.6
    y_scale = plot_h / top

    parts: List[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {_SVG_W} {_SVG_H}" role="img">',
        f"<title>{_xml_escape(title)}</title>",
        f"<rect width=\"{_SVG_W}\" height=\"{_SVG_H}\" fill=\"#FFFFFF\"/>",
        # 标题
        f'<text x="{_SVG_W / 2}" y="20" text-anchor="middle" font-size="14" fill="{_TEXT_COLOR}">'
        f"{_xml_escape(title)}</text>",
    ]

    # y 轴刻度线与标签（4 段）
    for i in range(5):
        val = top * i / 4
        y = _MARGIN_TOP + plot_h - val * y_scale
        parts.append(
            f'<line x1="{_MARGIN_LEFT}" y1="{y:.1f}" x2="{_SVG_W - _MARGIN_RIGHT}" y2="{y:.1f}" '
            f'stroke="{_GRID_COLOR}" stroke-width="1"/>'
        )
        parts.append(
            f'<text x="{_MARGIN_LEFT - 6}" y="{y + 4:.1f}" text-anchor="end" font-size="11" '
            f'fill="{_TEXT_COLOR}">{_fmt_value(val)}</text>'
        )

    # 坐标轴
    parts.append(
        f'<line x1="{_MARGIN_LEFT}" y1="{_MARGIN_TOP}" x2="{_MARGIN_LEFT}" '
        f'y2="{_MARGIN_TOP + plot_h}" stroke="{_AXIS_COLOR}" stroke-width="1.5"/>'
    )
    axis_y = _MARGIN_TOP + plot_h
    parts.append(
        f'<line x1="{_MARGIN_LEFT}" y1="{axis_y}" x2="{_SVG_W - _MARGIN_RIGHT}" y2="{axis_y}" '
        f'stroke="{_AXIS_COLOR}" stroke-width="1.5"/>'
    )

    # 柱体与标签
    for idx, (cat, val) in enumerate(zip(categories, nums)):
        h = val * y_scale
        x = _MARGIN_LEFT + idx * slot + (slot - bar_w) / 2
        y = axis_y - h
        parts.append(
            f'<rect x="{x:.1f}" y="{y:.1f}" width="{bar_w:.1f}" height="{h:.1f}" '
            f'fill="{_BAR_COLOR}"/>'
        )
        if val > 0:
            parts.append(
                f'<text x="{x + bar_w / 2:.1f}" y="{y - 5:.1f}" text-anchor="middle" '
                f'font-size="11" fill="{_TEXT_COLOR}">{_fmt_value(val)}</text>'
            )
        label = str(cat)
        if len(label) > 8:
            label = label[:7] + "…"
        parts.append(
            f'<text x="{x + bar_w / 2:.1f}" y="{axis_y + 16:.1f}" text-anchor="middle" '
            f'font-size="11" fill="{_TEXT_COLOR}">{_xml_escape(label)}</text>'
        )

    if unit:
        parts.append(
            f'<text x="{_SVG_W - _MARGIN_RIGHT}" y="{_MARGIN_TOP - 8}" text-anchor="end" '
            f'font-size="11" fill="{_TEXT_COLOR}">单位：{_xml_escape(unit)}</text>'
        )

    parts.append("</svg>")
    artifact = {
        "artifact_type": "figure",
        "figure_kind": "bar",
        "title": title,
        "categories": [str(c) for c in categories],
        "values": nums,
        "unit": unit,
        "svg": "".join(parts),
    }
    return {"artifact": artifact, "problems": []}


# ---------------- 公式 ----------------

def validate_formula(formula: str, definitions: List[Dict[str, str]]) -> Dict[str, Any]:
    """校验公式：变量定义完整、符号一致。

    - 公式为空：ValueError；
    - 公式中的符号没有定义：undefined_symbol（problem）；
    - 定义了但公式未使用：unused_definition（problem）；
    - 定义条目的符号名不合法：invalid_symbol（problem）。
    v0.7 只处理拉丁符号（Y = a + b*X1 形式），LaTeX 命令与希腊字母为后续版本。
    """
    if not formula or not formula.strip():
        raise ValueError("公式为空，无法校验")

    used = [
        t for t in _SYMBOL_TOKEN.findall(formula)
        if t.lower() not in _FUNCTION_NAMES
    ]
    used_set = set(used)

    problems: List[Dict[str, Any]] = []
    defined: Dict[str, str] = {}
    for d in definitions or []:
        symbol = str(d.get("symbol", "")).strip()
        meaning = str(d.get("meaning", "")).strip()
        if not _VALID_SYMBOL.match(symbol):
            problems.append(
                {
                    "type": "invalid_symbol",
                    "symbol": symbol,
                    "message": f"符号 {symbol or '(空)'} 不是合法的变量名（字母开头，仅含字母数字下划线）",
                }
            )
            continue
        if symbol in defined and defined[symbol] != meaning:
            problems.append(
                {
                    "type": "inconsistent_definition",
                    "symbol": symbol,
                    "message": f"符号 {symbol} 被重复定义且含义不一致",
                }
            )
        defined[symbol] = meaning

    for symbol in sorted(used_set - set(defined)):
        problems.append(
            {
                "type": "undefined_symbol",
                "symbol": symbol,
                "message": f"公式中的变量 {symbol} 没有定义",
            }
        )
    for symbol in sorted(set(defined) - used_set):
        problems.append(
            {
                "type": "unused_definition",
                "symbol": symbol,
                "message": f"定义的符号 {symbol} 未出现在公式中",
            }
        )

    artifact = {
        "artifact_type": "formula",
        "formula": formula.strip(),
        "symbols": sorted(used_set),
        "definitions": [{"symbol": s, "meaning": m} for s, m in sorted(defined.items())],
        "valid": not problems,
    }
    return {"artifact": artifact, "problems": problems}
