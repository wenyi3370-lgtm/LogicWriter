"""MathType 公式合规（执行提示词第八节 + v0.4 formula_policy）。

要求：所有 Word 交付的数学公式（行内与独立）必须是可编辑的 MathType 嵌入
对象（OLE，ProgID Equation.DSMT*）。LaTeX 源码、普通文本、图片、Word 原生
公式都不算，也不能标记为已完成。

本模块职责：
1. environment_status()：探测本机是否具备真实的 MathType 环境（COM 注册的
   Equation.DSMT4 / MathType.Application）——探测只读注册表，不执行命令；
2. inspect_docx()：核对导出文件中的 MathType OLE 对象数量与正文公式需求数
   是否一致（供具备环境后的验收使用）；
3. 交付门禁：环境缺失时含公式文档不得标为合规终稿——导出提供明确标记的
   「待处理审阅稿」，compliance 报告如实列出未完成项与所需环境。
"""

import re
import zipfile
from io import BytesIO
from typing import Any, Dict, List

_MATHTYPE_PROG_IDS = ("Equation.DSMT4", "Equation.DSMT", "MathType.Application")


def environment_status() -> Dict[str, Any]:
    """探测 MathType 环境。只读探测，绝不在缺少环境时伪装可用。"""
    registered = []
    try:
        import winreg

        for prog_id in _MATHTYPE_PROG_IDS:
            for view in (winreg.KEY_WOW64_32KEY, winreg.KEY_WOW64_64KEY):
                try:
                    with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, prog_id, 0, winreg.KEY_READ | view):
                        if prog_id not in registered:
                            registered.append(prog_id)
                except OSError:
                    continue
    except ImportError:
        return {
            "available": False,
            "registered_prog_ids": [],
            "reason": "非 Windows 环境缺少 COM 探测与 MathType 自动化能力",
            "required": "安装 MathType（Equation.DSMT4 OLE）后重新验收公式导出",
        }
    return {
        "available": bool(registered),
        "registered_prog_ids": registered,
        "reason": "" if registered else "本机未安装 MathType（注册表无 Equation.DSMT4）",
        "required": ("逐个完成 MathType 打开、编辑、保存及重开验收" if registered else
                     "安装 MathType（Equation.DSMT4 OLE）后重新验收公式导出"),
    }


def _formula_prog_ids(docx_bytes: bytes) -> List[str]:
    """列出 DOCX 中 OLE 对象的 ProgID（嵌入对象的 binary 里含 ProgID 字符串）。"""
    found: List[str] = []
    with zipfile.ZipFile(BytesIO(docx_bytes)) as archive:
        for name in archive.namelist():
            if not name.startswith("word/embeddings/"):
                continue
            data = archive.read(name)
            for prog_id in _MATHTYPE_PROG_IDS:
                if prog_id.encode("ascii") in data:
                    found.append(prog_id)
                    break
    return found


def inspect_docx(docx_bytes: bytes, expected_formulas: int) -> Dict[str, Any]:
    """核对交付文件：MathType OLE 对象数量与正文公式需求是否一致。"""
    embedded = _formula_prog_ids(docx_bytes)
    ok = len(embedded) == expected_formulas and expected_formulas > 0
    return {
        "expected_formulas": expected_formulas,
        "mathtype_objects": len(embedded),
        "status": "structure_verified" if ok else "incomplete",
        "application_edit_verified": False,
        "note": ("对象数量符合结构要求，仍须在 MathType 中编辑、保存、重开核对。" if ok else
                 "MathType 嵌入对象数量与公式需求不一致，不得标记为合规终稿。"),
    }


class FormulaComplianceError(ValueError):
    """含未完成公式的文档请求「合规终稿」导出时抛出（路由层转 409）。"""

    def __init__(self, message: str, details: Dict[str, Any] | None = None):
        super().__init__(message)
        self.details = details or {}


def formula_needs(doc: Dict[str, Any]) -> List[Dict[str, Any]]:
    """收集 AST 中的公式节点（导出时决定是否触发门禁）。"""
    needs: List[Dict[str, Any]] = []
    for section in doc.get("sections", []):
        for node in section.get("nodes", []):
            if node.get("type") == "formula":
                needs.append(
                    {
                        "section": section.get("section", ""),
                        "label": node.get("label", ""),
                        "formula": (node.get("artifact", {}) or {}).get("formula", ""),
                    }
                )
            elif node.get("type") in {"paragraph", "inline_formula"}:
                text = re.sub(r"https?://\S+", "", node.get("text", ""))
                for match in re.finditer(
                    r"\$[^$\n]+\$|\\\(.+?\\\)|\\\[.+?\\\]|<math\b|"
                    r"(?<!\w)[A-Za-z][A-Za-z0-9_]*\s*=\s*[A-Za-z0-9_(]", text):
                    needs.append({"section": section.get("section", ""), "label": "行内公式",
                                  "formula": match.group(), "inline": True})
    return needs


_FORMULA_MARK = re.compile(r"\{\\\\?[a-zA-Z}|^_]")


def review_banner(pending_count: int) -> str:
    return (
        f"【待处理审阅材料】本文档含 {pending_count} 处公式未能以可编辑的 MathType 嵌入对象交付"
        "（当前环境缺少 MathType）。本文档不得作为合规终稿；公式需求清单见文末附录。"
    )
