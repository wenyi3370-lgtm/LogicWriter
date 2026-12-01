"""Document AST to DOCX: required Word styles, provenance, editable equations.

零第三方依赖：zipfile + 手拼 XML 三件套，与既有实现同哲学。第一部分改造要点：

1. **七类强制样式**（v0.4 document_format，执行提示词第七节）：一级标题黑体二号
   居中、二级三级仿宋、正文宋体/Times New Roman 小四两端对齐首行缩进两个字符，
   全部固定行距（exact），段前段后按磅设置；表题在表上方、图题在图下方。
2. **章节内图表编号**：图{章}-{序} 与 表{章}-{序} 独立计数，正文必须有
   （见图x-y）/（见表x-y）交叉引用，编号、图题、表题一致，缺失或不一致进
   problems 报告，不静默。
3. 用户于 2026-10-25 明确改用 Word 内置公式。默认 OMML，兼容显式选择
   MathType 的历史导出。转换失败、来源或内容缺口仍阻止终稿。

层级识别：章节标题 = 一级；段内行首 `1.1` = 二级、`1.1.1` = 三级、`（1）` = 四级。
四级不用 1.1.1.1（structure_policy）。
"""

import base64
import re
import zipfile
from io import BytesIO
from typing import Any, Dict, List
from xml.sax.saxutils import escape

from app.services import document_images, genre_pack, word_math
from app.services.formula_compliance import (
    FormulaComplianceError,
    environment_status,
    formula_needs,
    review_banner,
)
from app.services import mathtype_ole
from app.services.mtef import UnsupportedFormula

_FILENAME = "logicwriter-document.docx"

_CONTENT_TYPES = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="xml" ContentType="application/xml"/>'
    '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
    '<Default Extension="bin" ContentType="application/vnd.openxmlformats-officedocument.oleObject"/>'
    '<Default Extension="wmf" ContentType="image/x-wmf"/>'
    '<Default Extension="png" ContentType="image/png"/>'
    "</Types>"
)

_DOCUMENT_RELS_TEMPLATE = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">{rels}</Relationships>'
)

_RELS = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" '
    'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
    'Target="word/document.xml"/>'
    "</Relationships>"
)

_DOCUMENT = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    ' xmlns:v="urn:schemas-microsoft-com:vml"'
    ' xmlns:o="urn:schemas-microsoft-com:office:office"'
    ' xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
    "<w:body>{body}"
    '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
    '<w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440"/></w:sectPr>'
    "</w:body></w:document>"
)

# —— 七类强制样式（v0.4 required_word_format；line_rule=exact 固定行距）——
# half_points：字号半磅；spacing 单位 twips（磅×20）。
REQUIRED_STYLES: Dict[str, Dict[str, Any]] = {
    "heading_1": {"east_asia": "黑体", "size": 44, "bold": True, "before": 360, "after": 240,
                  "line": 600, "align": "center", "indent": 0},
    "heading_2": {"east_asia": "仿宋", "size": 28, "bold": True, "before": 120, "after": 120,
                  "line": 480, "align": "left", "indent": 0},
    "heading_3": {"east_asia": "仿宋", "size": 24, "bold": True, "before": 120, "after": 120,
                  "line": 480, "align": "left", "indent": 0},
    # 四级加粗未指定：不加 <w:b/>（不新增强制参数）
    "heading_4": {"east_asia": "宋体", "size": 24, "bold": False, "before": 0, "after": 0,
                  "line": 480, "align": None, "indent": 200},
    "body": {"east_asia": "宋体", "latin": "Times New Roman", "size": 24, "bold": False,
             "before": 0, "after": 0, "line": 440, "align": "both", "indent": 200},
    "table_caption": {"east_asia": "宋体", "size": 21, "bold": False, "before": 120, "after": 0,
                      "line": None, "align": None, "indent": 0},
    "figure_caption": {"east_asia": "宋体", "size": 21, "bold": False, "before": 0, "after": 120,
                       "line": None, "align": None, "indent": 0},
    # 文档总标题沿用一级标题样式
    "doc_title": {"east_asia": "黑体", "size": 44, "bold": True, "before": 360, "after": 240,
                  "line": 600, "align": "center", "indent": 0},
}

_H2_PATTERN = re.compile(r"^\d{1,2}\.\d{1,2}(?!\.\d)(\s|$)")
_H3_PATTERN = re.compile(r"^\d{1,2}\.\d{1,2}\.\d{1,2}(\s|$)")
_H4_PATTERN = re.compile(r"^（\d{1,2}）|^\(\d{1,2}\)")
# 正文中的图表交叉引用：（见图1-2）/见表1-2/见图1-2 等写法
_XREF_PATTERN_TEMPLATE = r"[（(]?\s*(?:如|见)?\s*{kind}\s*{number}\s*[）)、，。；]"


def _styled_paragraph(text: str, style_id: str, outline: int | None = None) -> str:
    """按 REQUIRED_STYLES 生成一个 w:p。"""
    style = REQUIRED_STYLES[style_id]
    run_props = f'<w:rFonts w:ascii="{style.get("latin", "Times New Roman")}" w:hAnsi="{style.get("latin", "Times New Roman")}" w:eastAsia="{style["east_asia"]}"/>'
    if style.get("bold"):
        run_props += "<w:b/>"
    run_props += f'<w:sz w:val="{style["size"]}"/>'
    para_props = ""
    spacing = f'<w:spacing w:before="{style["before"]}" w:after="{style["after"]}"'
    if style.get("line"):
        spacing += f' w:line="{style["line"]}" w:lineRule="exact"'
    spacing += "/>"
    para_props += spacing
    if style.get("align"):
        para_props += f'<w:jc w:val="{style["align"]}"/>'
    if style.get("indent"):
        para_props += '<w:ind w:firstLineChars="200" w:firstLine="480"/>'
    if outline is not None:
        para_props += f'<w:outlineLvl w:val="{outline}"/>'
    return (
        f"<w:p><w:pPr>{para_props}</w:pPr><w:r><w:rPr>{run_props}</w:rPr>"
        f'<w:t xml:space="preserve">{escape(text)}</w:t></w:r></w:p>'
    )


def _plain_paragraph(text: str) -> str:
    """无样式段落（公式待处理标记等特殊内容沿用正文样式）。"""
    return _styled_paragraph(text, "body", outline=None)


def _paragraph_style_for_line(text: str) -> tuple[str, int | None]:
    """段内标题层级识别：1.1 → 二级；1.1.1 → 三级；（1） → 四级；否则正文。"""
    stripped = text.strip()
    if _H3_PATTERN.match(stripped) and len(stripped) <= 60:
        return "heading_3", 2
    if _H2_PATTERN.match(stripped) and len(stripped) <= 60:
        return "heading_2", 1
    if _H4_PATTERN.match(stripped) and len(stripped) <= 60:
        return "heading_4", None
    return "body", None


def _caption(node: Dict[str, Any]) -> str:
    artifact = node.get("artifact", {})
    # Labels are internal identifiers. Only the checked title belongs in the
    # caption; export assigns the chapter/sequence number itself.
    return (artifact.get("title") or "").strip()


def _table(node: Dict[str, Any]) -> str:
    artifact = node.get("artifact", {})
    headers = [str(h) for h in artifact.get("headers", [])]

    def table_row(cells: List[str], *, bold: bool) -> str:
        return f"<w:tr>{''.join(_cell(cell, bold=bold) for cell in cells)}</w:tr>"

    borders = "<w:tblBorders>" + "".join(
        f'<w:{side} w:val="single" w:sz="4" w:space="0" w:color="auto"/>'
        for side in ("top", "left", "bottom", "right", "insideH", "insideV")
    ) + "</w:tblBorders>"
    table_props = f'<w:tblPr><w:tblW w:w="0" w:type="auto"/>{borders}</w:tblPr>'

    body = ""
    if headers:
        body += table_row(headers, bold=True)
    for row in artifact.get("rows", []):
        cells = [str(c).replace("\n", " ") for c in row]
        if len(cells) < len(headers):  # 与 to_markdown 同款：列数不齐补空对齐
            cells += [""] * (len(headers) - len(cells))
        body += table_row(cells, bold=False)
    return f"<w:tbl>{table_props}{body}</w:tbl>"


def _cell(text: str, *, bold: bool) -> str:
    run_props = '<w:rFonts w:ascii="Times New Roman" w:hAnsi="Times New Roman" w:eastAsia="宋体"/><w:sz w:val="21"/>'
    if bold:
        run_props += "<w:b/>"
    return (
        "<w:tc><w:p><w:r>"
        f'<w:rPr>{run_props}</w:rPr><w:t xml:space="preserve">{escape(text)}</w:t>'
        "</w:r></w:p></w:tc>"
    )


def _chapter_number(section: Dict[str, Any], chapters: List[str]) -> int:
    """章节在正文章节序列中的序号（摘要等前置部分不占章号）。"""
    return chapters.index(section.get("section", "")) + 1


def _collect_numbering(doc: Dict[str, Any]) -> tuple[Dict[str, List[Dict[str, Any]]], Dict[str, str], Dict[str, str], List[Dict[str, str]]]:
    """按章分配图表编号；返回 (节点编号表, 表题, 图题, problems)。"""
    chapters = [s.get("section", "") for s in doc.get("sections", []) if s.get("section") != "abstract"]
    node_numbers: Dict[str, List[Dict[str, Any]]] = {}
    table_captions: Dict[str, str] = {}
    figure_captions: Dict[str, str] = {}
    problems: List[Dict[str, str]] = []
    seen_labels: set = set()
    chapter_counters: Dict[int, Dict[str, int]] = {}
    formula_numbers: Dict[int, str] = {}  # id(node) -> 式{章}-{序}
    for section in doc.get("sections", []):
        sid = section.get("section", "")
        if sid == "abstract":
            node_numbers[sid] = []
            continue
        chapter_no = _chapter_number(section, chapters)
        counters = chapter_counters.setdefault(chapter_no, {"table": 0, "figure": 0, "formula": 0})
        for node in section.get("nodes", []):
            kind = node.get("type")
            if kind == "formula":
                counters["formula"] += 1
                formula_numbers[id(node)] = f"式{chapter_no}-{counters['formula']}"
                continue
            if kind not in ("table", "figure"):
                continue
            label = node.get("label", "")
            key = f"{sid}:{label}:{id(node)}"
            if label and label in seen_labels:
                problems.append({"type": "duplicate_artifact_label", "section": sid, "message": f"产物标签重复：{label}"})
            if label:
                seen_labels.add(label)
            if kind == "table":
                counters["table"] += 1
                number = f"{chapter_no}-{counters['table']}"
                table_captions[key] = f"表{number} {_caption(node)}".strip()
                node_numbers.setdefault(sid, []).append({"node": node, "kind": kind, "key": key, "number": number})
            else:
                counters["figure"] += 1
                number = f"{chapter_no}-{counters['figure']}"
                figure_captions[key] = f"图{number} {_caption(node)}".strip()
                node_numbers.setdefault(sid, []).append({"node": node, "kind": kind, "key": key, "number": number})
    return node_numbers, table_captions, figure_captions, problems, formula_numbers


def _check_cross_references(doc: Dict[str, Any], node_numbers: Dict[str, List[Dict[str, Any]]],
                            problems: List[Dict[str, str]],
                            formula_numbers: Dict[int, str] | None = None) -> None:
    """正文交叉引用检查：每图每表必须被（见图x-y）/（见表x-y）明确提及。"""
    for section in doc.get("sections", []):
        sid = section.get("section", "")
        body_text = "\n".join(
            node.get("text", "") for node in section.get("nodes", []) if node.get("type") == "paragraph"
        )
        for entry in node_numbers.get(sid, []):
            number = entry["number"]
            kind_label = "表" if entry["kind"] == "table" else "图"
            pattern = _XREF_PATTERN_TEMPLATE.format(kind=kind_label, number=re.escape(number))
            if not re.search(pattern, body_text):
                problems.append(
                    {
                        "type": "missing_artifact_reference",
                        "section": sid,
                        "message": f"正文缺少对 {kind_label}{number} 的明确引用（如（见{kind_label}{number}））",
                    }
                )
        # 反向检查：正文引用了不存在的编号（含公式 式x-y）
        for match in re.finditer(r"[（(]?\s*(?:如|见)?\s*([表图式])\s*(\d{1,2}-\d{1,2})", body_text):
            kind_label, number = match.group(1), match.group(2)
            kind_key = {"表": "table", "图": "figure"}.get(kind_label)
            if kind_key is None:
                # 公式编号在 formula_numbers 中核对（存储值带「式」前缀）
                known = {
                    value[1:] if value.startswith("式") else value
                    for value in (formula_numbers or {}).values()
                }
            else:
                known = {
                    entry["number"]
                    for entry in node_numbers.get(sid, [])
                    if entry["kind"] == kind_key
                }
            if number not in known:
                problems.append(
                    {
                        "type": "undefined_artifact_reference",
                        "section": sid,
                        "message": f"正文引用了不存在的编号：{kind_label}{number}",
                    }
                )


def _formula_appendix(needs: List[Dict[str, Any]], environment: Dict[str, Any], formula_format="mathtype") -> List[str]:
    """公式待处理清单（审阅稿文末附录）。"""
    blocks = [_styled_paragraph("附录：公式交付清单（待处理）", "heading_2", outline=1)]
    blocks.append(_plain_paragraph(review_banner(len(needs)) if formula_format == "mathtype" else
                                  f"有 {len(needs)} 处公式尚未转换为 Word 可编辑公式，不能作为合规终稿。"))
    for index, item in enumerate(needs, start=1):
        label = item.get("label") or f"式{index}"
        blocks.append(_plain_paragraph(f"{index}. {label} 所在章节：{item.get('section', '')}"))
        blocks.append(_plain_paragraph(f"公式内容（仅待处理记录）：{item.get('formula', '')}。原因：{item.get('reason', '')}"))
    if formula_format == "mathtype":
        blocks.append(_plain_paragraph(f"环境结论：{environment.get('reason', '')}。所需环境：{environment.get('required', '')}"))
    return blocks


def _skill_export(doc: dict) -> dict:
    from app.services import digital_governance
    report = digital_governance.prepare(doc.get('title', ''), doc['writing_skill'])
    thesis = report['context']['format'] == 'thesis'
    pack = genre_pack.load_pack(doc['document_type'])
    blocks = [_skill_paragraph(doc.get('title') or pack.get('label', '文稿'), 'title')]
    for section in doc['sections']:
        name = section.get('section', '')
        label = pack.get('sections', {}).get(name, {}).get('label', name)
        blocks.append(_skill_paragraph(label, 'heading', thesis))
        for node in section.get('nodes', []):
            kind = node.get('type')
            if kind == 'paragraph':
                blocks.append(_skill_paragraph(node.get('text', '')))
            elif kind == 'table':
                blocks.append(_skill_paragraph(_caption(node), 'caption'))
                blocks.append(_skill_table(node))
            elif kind == 'figure':
                blocks.append(_skill_paragraph('图像请从图表工具另行导出并核对后插入。', 'reference'))
                blocks.append(_skill_paragraph(_caption(node), 'caption'))
            elif kind == 'formula':
                blocks.extend(_formula_blocks(node))
    references = [f"{item['authors']}. {item['title']}. {item['publication']}" + ('' if item['year'] in item['publication'] else ', ' + item['year']) for item in report['references']]
    references += [f"[{item['id']}] {item.get('title', '')}" for item in doc.get('citations', [])]
    if references:
        blocks.append(_skill_paragraph('参考文献', 'heading'))
        blocks.extend(_skill_paragraph(item, 'reference') for item in dict.fromkeys(references))
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('[Content_Types].xml', _CONTENT_TYPES)
        archive.writestr('_rels/.rels', _RELS)
        archive.writestr('word/document.xml', _DOCUMENT.format(body=''.join(blocks)))
    return {'docx': base64.b64encode(buffer.getvalue()).decode('ascii'), 'filename': 'digital-governance-document.docx'}


def _skill_paragraph(text: str, role: str = 'body', thesis: bool = False) -> str:
    """Port the user's 08 / md_to_docx typography to the existing OOXML writer."""
    font, size, line, before, after, align, bold, indent = '宋体', 24, 440, 0, 0, 'both', False, True
    if role == 'title' or (role == 'heading' and thesis):
        font, size, line, before, after, align, bold, indent = '黑体', 44, 600, 360, 240, 'center', True, False
    elif role == 'heading':
        font, size, line, before, after, align, bold, indent = '仿宋', 28, 480, 120, 120, 'left', True, False
    elif role in {'caption', 'reference', 'cell'}:
        size, line, indent = 21, 420, False
        if role == 'caption':
            align, before = 'center', 120
    pp = f'<w:jc w:val="{align}"/><w:spacing w:before="{before}" w:after="{after}" w:line="{line}" w:lineRule="exact"/>'
    if indent:
        pp += '<w:ind w:firstLineChars="200"/>'
    if role in {'title', 'heading'}:
        pp += '<w:keepNext/><w:outlineLvl w:val="' + ('0' if role == 'title' else '1') + '"/>'
    rp = f'<w:rFonts w:ascii="Times New Roman" w:hAnsi="Times New Roman" w:eastAsia="{font}"/><w:sz w:val="{size}"/>'
    if bold:
        rp += '<w:b/>'
    return f'<w:p><w:pPr>{pp}</w:pPr><w:r><w:rPr>{rp}</w:rPr><w:t xml:space="preserve">{escape(text)}</w:t></w:r></w:p>'


def _skill_table(node: dict) -> str:
    artifact = node.get('artifact', {})
    headers = artifact.get('headers', [])
    borders = '<w:tblBorders><w:top w:val="single" w:sz="12"/><w:bottom w:val="single" w:sz="12"/><w:left w:val="nil"/><w:right w:val="nil"/><w:insideH w:val="nil"/><w:insideV w:val="nil"/></w:tblBorders>'
    rows = []
    for index, cells in enumerate([headers, *artifact.get('rows', [])]):
        rendered = []
        for value in cells:
            props = '<w:tcPr><w:tcBorders><w:bottom w:val="single" w:sz="6"/></w:tcBorders></w:tcPr>' if index == 0 else ''
            paragraph = _skill_paragraph(str(value), 'cell')
            if index == 0:
                paragraph = paragraph.replace('<w:rPr>', '<w:rPr><w:b/>', 1)
            rendered.append('<w:tc>' + props + paragraph + '</w:tc>')
        rows.append('<w:tr>' + ''.join(rendered) + '</w:tr>')
    return '<w:tbl><w:tblPr>' + borders + '</w:tblPr>' + ''.join(rows) + '</w:tbl>'


def _formula_blocks(node: Dict[str, Any], *, pending: bool = False, formula_format="mathtype") -> List[str]:
    """公式段（未嵌入路径）：带【待处理】标记，绝不伪装成 MathType 对象。"""
    artifact = node.get("artifact", {})
    label = node.get("label", "")
    formula = artifact.get("formula", "")
    blocks: List[str] = []
    blocks.append(_styled_paragraph(
        f"【待处理：公式未能转换为{'Word 原生公式' if formula_format == 'word_native' else 'MathType 嵌入对象'}】{label} {formula}".strip(),
        "body",
    ))
    return blocks


def _formula_definitions_blocks(node: Dict[str, Any]) -> List[str]:
    """公式变量定义表（两条路径共用：嵌入对象与待处理占位）。"""
    definitions = (node.get("artifact", {}) or {}).get("definitions") or []
    joined = "。".join(
        f"{d.get('symbol')}：{d.get('meaning')}" for d in definitions if d.get("symbol")
    )
    return [_plain_paragraph(joined)] if joined else []


def _formula_object_paragraph(number: str, obj: Dict[str, Any], index: int) -> str:
    """已转换为 MathType 对象的公式段：居中段落 + OLE 嵌入标记。"""
    from xml.sax.saxutils import quoteattr

    width = max(60 * max(len(obj["preview_text"]), 5), 300)
    height = 400
    shape_id = f"oleShape{index}"
    return (
        '<w:p><w:pPr><w:jc w:val="center"/></w:pPr>'
        f'<w:r><w:rPr><w:b/><w:sz w:val="24"/></w:rPr>'
        f'<w:t xml:space="preserve">{escape(number)} </w:t></w:r>'
        f'<w:r><w:object w:dxaOrig="{width}" w:dyaOrig="{height}">'
        f'<v:shape id="{shape_id}" type="#_x0000_t75" o:ole=""'
        f' style="width:{width / 20:.1f}pt;height:{height / 20:.1f}pt">'
        f'<v:imagedata r:id="rIdEqImg{index}" o:title=""/></v:shape>'
        f'<o:OLEObject Type="Embed" ProgID={quoteattr(obj["prog_id"])}'
        f' ShapeID="{shape_id}" DrawAspect="Content" ObjectID="_eqObj{index}"'
        f' r:id="rIdEqObj{index}"/>'
        "</w:object></w:r></w:p>"
    )


def _build_document_rels(count: int) -> str:
    rels = []
    for index in range(1, count + 1):
        rels.append(
            f'<Relationship Id="rIdEqImg{index}" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" '
            f'Target="media/equation{index}.wmf"/>'
        )
        rels.append(
            f'<Relationship Id="rIdEqObj{index}" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/oleObject" '
            f'Target="embeddings/equation{index}.bin"/>'
        )
    return _DOCUMENT_RELS_TEMPLATE.format(rels="".join(rels))


def _native_inline_paragraph(text: str, style_id: str, outline, equations: dict) -> str:
    """Keep paragraph/run formatting, putting OMML beside w:r, never inside w:t."""
    empty = _styled_paragraph("", style_id, outline)
    opening, rest = empty.split("<w:r>", 1)
    run_props = rest.split("</w:rPr>", 1)[0] + "</w:rPr>"
    parts, cursor = [], 0
    def plain(value):
        return f'<w:r>{run_props}<w:t xml:space="preserve">{escape(value)}</w:t></w:r>'
    for match in word_math.INLINE.finditer(text):
        parts.append(plain(text[cursor:match.start()]))
        parts.append(equations.get(match.group()) or plain(match.group()))
        cursor = match.end()
    parts.append(plain(text[cursor:]))
    return opening + "".join(parts) + "</w:p>"


def export_docx(
    doc: Dict[str, Any],
    mode: str = "review",
    source_mapping: List[Dict[str, Any]] | None = None,
    title_text: str = "",
    validation_id: str = "",
    formula_format: str = "word_native",
) -> Dict[str, Any]:
    """把 Document AST 序列化为 DOCX（base64），返回 {docx, filename, compliance, problems}。

    - formula_format="word_native" 默认生成 Word OMML，包含已标记行内公式。
      显式 mathtype 保留历史 OLE 路径。转换失败保持待处理并附清单。
    - mode="review"（默认）：存在待处理公式时带【待处理】标记，
      compliance.is_compliant_final=False，不得作为合规终稿；
    - mode="final"：合规终稿。存在未完成公式时抛出 FormulaComplianceError，
      路由层转 409。
    - source_mapping：审阅稿逐句来源对照表（随稿交付，非后台记录）。
    """
    if not isinstance(doc, dict) or not isinstance(doc.get("sections"), list):
        raise ValueError("ast 缺少 sections，无法导出")
    if formula_format not in {"word_native", "mathtype"}:
        raise ValueError("未知公式交付格式")
    from app.core import request_context
    from app.services import source_validation

    uid = request_context.current_user_id()
    checked = (source_validation.for_export(uid, doc, title_text, validation_id, formula_format) if uid else
               {"complete": False, "gaps": ["缺少用户及服务端来源检查"], "source_mapping": []})
    # Client maps and AST pass flags cannot confer final eligibility.
    source_mapping = checked["source_mapping"]

    document_type = doc.get("document_type", "")
    section_labels: Dict[str, str] = {}
    title = document_type
    try:
        pack = genre_pack.load_pack(document_type)
    except (ValueError, FileNotFoundError):
        pack = None
    if pack:
        section_labels = {sid: m.get("label", sid) for sid, m in pack.get("sections", {}).items()}
        title = pack.get("label", document_type)

    node_numbers, table_captions, figure_captions, problems, formula_numbers = _collect_numbering(doc)
    _check_cross_references(doc, node_numbers, problems, formula_numbers)
    images = {}
    for section in doc["sections"]:
        for node in section.get("nodes", []):
            if node.get("type") != "figure":
                continue
            try:
                png, dimensions = document_images.render((node.get("artifact") or {}).get("svg", ""))
                images[id(node)] = {"index": len(images) + 1, "png": png, "dimensions": dimensions}
            except (ValueError, ImportError) as exc:
                problems.append({"type": "image_not_embedded", "message": f"图像未完成嵌入：{exc}"})
    checked["gaps"].extend(str(p) for p in problems)
    checked["complete"] = checked["complete"] and not problems
    if mode == "final" and not checked["complete"]:
        raise FormulaComplianceError("当前稿件未通过服务端完整性检查，只能导出审阅稿。",
                                     {"gaps": checked["gaps"], "is_compliant_final": False})

    needs = formula_needs(doc)
    environment = environment_status() if formula_format == "mathtype" else {}
    # 逐条转换：成功的作为真实 MathType OLE 对象嵌入；转换失败的保持待处理
    embedded_objects: List[Dict[str, Any]] = []
    native_objects, inline_objects = {}, {}
    native_count = 0
    pending_formulas: List[Dict[str, Any]] = [
        {**need, "reason": "行内公式尚未转换并逐个完成 MathType 应用编辑验收"}
        for need in needs if need.get("inline") and formula_format == "mathtype"]
    if formula_format == "word_native":
        for need in needs:
            if not need.get("inline"):
                continue
            try:
                inline_objects[need["formula"]] = word_math.equation(word_math.inline_expression(need["formula"]))
                native_count += 1
            except UnsupportedFormula as exc:
                pending_formulas.append({**need, "reason": str(exc)})
    for section in doc.get("sections", []):
        for node in section.get("nodes", []):
            if node.get("type") != "formula":
                continue
            formula_text = (node.get("artifact", {}) or {}).get("formula", "")
            try:
                if formula_format == "word_native":
                    native_objects[id(node)] = word_math.equation(formula_text)
                    native_count += 1
                    continue
                obj = mathtype_ole.build_object(formula_text)
                embedded_objects.append(
                    {"node_id": id(node), "number": formula_numbers.get(id(node), "式"), "obj": obj}
                )
            except UnsupportedFormula as exc:
                pending_formulas.append(
                    {"label": node.get("label", ""), "formula": formula_text, "reason": str(exc)}
                )
    if mode == "final" and pending_formulas:
        raise FormulaComplianceError(
            "文档存在尚未转换为所选可编辑格式的公式，不能导出合规终稿。",
            {
                "formula_count": len(needs),
                "embedded": len(embedded_objects),
                "pending": [item.get("label") or item.get("formula", "")[:40] for item in pending_formulas],
                "environment": environment,
            },
        )

    blocks: List[str] = [_styled_paragraph(title_text or title, "doc_title", outline=0)]
    if checked["gaps"]:
        blocks.append(_styled_paragraph("待处理审阅稿：未通过完整性检查", "heading_1"))
        blocks.extend(_styled_paragraph(gap, "body") for gap in checked["gaps"])
    for section in doc["sections"]:
        sid = section.get("section", "")
        heading = section.get("title") or section_labels.get(sid, sid)
        suffix = "" if section.get("known", True) else "（未知章节）"
        if mode != "final" or document_type in {"academic_paper", "policy_report"} or section.get("title"):
            blocks.append(_styled_paragraph(f"{heading}{suffix}", "heading_1", outline=0))
        numbered = {id(entry["node"]): entry for entry in node_numbers.get(sid, [])}
        for node in section.get("nodes", []):
            node_type = node.get("type")
            entry = numbered.get(id(node))
            if node_type == "paragraph":
                for line in (node.get("text") or "").splitlines():
                    text = line.strip()
                    if not text:
                        continue
                    style_id, outline = _paragraph_style_for_line(text)
                    blocks.append(_native_inline_paragraph(text, style_id, outline, inline_objects)
                                  if formula_format == "word_native" else
                                  _styled_paragraph(text, style_id, outline=outline))
            elif node_type == "table":
                caption_key = f"{sid}:{node.get('label', '')}:{id(node)}"
                caption = table_captions.get(caption_key) or _caption(node)
                if caption:  # 表题在表上方（五号宋体）
                    blocks.append(_styled_paragraph(caption, "table_caption"))
                blocks.append(_table(node))
            elif node_type == "figure":
                image = images.get(id(node))
                if image:
                    blocks.append(document_images.drawing(image["index"], image["dimensions"], _caption(node)))
                else:
                    blocks.append(_plain_paragraph("【图像待处理】未完成嵌入，详见审阅稿缺口。"))
                caption_key = f"{sid}:{node.get('label', '')}:{id(node)}"
                caption = figure_captions.get(caption_key) or _caption(node)
                if caption:  # 图题在图下方（五号宋体）
                    blocks.append(_styled_paragraph(caption, "figure_caption"))
            elif node_type == "formula":
                if id(node) in native_objects:
                    number = escape(formula_numbers.get(id(node), "式"))
                    blocks.append('<w:p><w:pPr><w:jc w:val="center"/></w:pPr>' +
                                  native_objects[id(node)] + f'<w:r><w:t>（{number}）</w:t></w:r></w:p>')
                    blocks.extend(_formula_definitions_blocks(node))
                    continue
                entry = next((e for e in embedded_objects if e["node_id"] == id(node)), None)
                if entry is not None:
                    blocks.append(_formula_object_paragraph(
                        entry["number"], entry["obj"], embedded_objects.index(entry) + 1))
                    blocks.extend(_formula_definitions_blocks(node))
                else:
                    blocks.extend(_formula_blocks(node, pending=True, formula_format=formula_format))
                    blocks.extend(_formula_definitions_blocks(node))

    citations = doc.get("citations") or []
    if citations:
        blocks.append(_styled_paragraph("参考文献", "heading_1", outline=0))
        for entry in citations:
            cite_title = (entry.get("title") or "").strip()
            blocks.append(_styled_paragraph(f"[{entry['id']}] {cite_title}".rstrip(), "body"))

    if source_mapping:
        blocks.append(_styled_paragraph("附录：句子来源对照表（审阅稿）", "heading_1", outline=0))
        for item in source_mapping:
            blocks.append(_styled_paragraph(
                f"第{item.get('sentence_id')}句：{item.get('sentence_text', '')}"
                f"｜模板：{item.get('original_template', '')}"
                f"｜知识库 {item.get('library_id', '')} v{item.get('library_version', '')}"
                f"｜来源：{item.get('source_document', '')} {item.get('source_location', '')}",
                "body",
            ))
            blocks.append(_styled_paragraph(
                f"固定表达来源：{item.get('fixed_expression_sources', [])}"
                f"｜词语来源：{item.get('vocabulary_source_map', {})}"
                f"｜事实槽及依据：{item.get('slot_values', {})} {item.get('slot_basis', {})}", "body"))
    if checked.get("formula_mapping"):
        blocks.append(_styled_paragraph("附录：公式来源", "heading_1", outline=0))
        for item in checked["formula_mapping"]:
            blocks.append(_styled_paragraph(
                f"公式 {item['formula']}。来源：{item['source_document']} {item.get('source_note', '')}。"
                f"原文字符位置 {item['start']}-{item['end']}。资料编号 {item['material_id']}。"
                f"内容哈希 {item['source_hash']}。变量定义位置 {item.get('definition_sources', [])}", "body"))
    for group, label in (("artifact_mapping", "图表来源"), ("citation_mapping", "引用内容核对")):
        if checked.get(group):
            blocks.append(_styled_paragraph(f"附录：{label}", "heading_1", outline=0))
            for item in checked[group]:
                blocks.append(_plain_paragraph(str(item)))
    if pending_formulas:
        blocks.extend(_formula_appendix(pending_formulas, environment, formula_format))

    document_xml = _DOCUMENT.format(body="".join(blocks))
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", _CONTENT_TYPES)
        archive.writestr("_rels/.rels", _RELS)
        archive.writestr("word/document.xml", document_xml)
        if embedded_objects or images:
            rels = _build_document_rels(len(embedded_objects))
            image_rels = ''.join(
                f'<Relationship Id="rIdFigure{image["index"]}" '
                'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" '
                f'Target="media/figure{image["index"]}.png"/>' for image in images.values())
            archive.writestr(
                "word/_rels/document.xml.rels", rels.replace("</Relationships>", image_rels + "</Relationships>")
            )
            for image in images.values():
                archive.writestr(f'word/media/figure{image["index"]}.png', image["png"])
            for index, item in enumerate(embedded_objects, start=1):
                archive.writestr(f"word/embeddings/equation{index}.bin", item["obj"]["ole"])
                archive.writestr(f"word/media/equation{index}.wmf", item["obj"]["wmf"])
    return {
        "docx": base64.b64encode(buffer.getvalue()).decode("ascii"),
        "filename": _FILENAME,
        "compliance": _compliance(doc, mode, embedded=len(embedded_objects),
                                  pending=len(pending_formulas), checked=checked,
                                  formula_format=formula_format, native_count=native_count),
        "problems": problems,
    }


def _compliance(doc: Dict[str, Any], mode: str, embedded: int = 0, pending: int = 0,
                checked: dict | None = None, formula_format="word_native", native_count=0) -> Dict[str, Any]:
    needs = formula_needs(doc)
    environment = environment_status() if formula_format == "mathtype" else {}
    if not needs:
        return {
            "styles": "required_word_format 0.3.0-draft",
            "formulas": {"required": 0, "status": "not_applicable"},
            "mode": mode,
            "sources": checked or {"complete": False},
            "is_compliant_final": mode == "final" and bool(checked and checked["complete"]),
        }
    if formula_format == "word_native":
        complete = pending == 0 and native_count == len(needs)
        return {"styles": "required_word_format 0.3.0-draft", "mode": mode,
                "formulas": {"required": len(needs), "format": "word_native", "native_word_objects": native_count,
                             "pending": pending, "status": "word_native_embedded" if complete else "incomplete",
                             "policy_version": word_math.POLICY_VERSION},
                "sources": checked or {"complete": False},
                "is_compliant_final": mode == "final" and complete and bool(checked and checked["complete"])}
    all_embedded = pending == 0 and embedded == len(needs)
    return {
        "styles": "required_word_format 0.3.0-draft",
        "formulas": {
            "required": len(needs),
            "mathtype_objects": embedded,
            "pending": pending,
            "status": "embedded_pending_application_review" if all_embedded else "incomplete",
            "prog_id": mathtype_ole.MATHTYPE_PROG_ID,
            "checks": {
                "mtef_roundtrip": "pass（写入前逐条回读比对）",
                "ole_structure": "word/embeddings/*.bin 含 Equation Native 流",
                "mathtype_application_open": (
                    "尚未逐个完成 MathType 打开、编辑、保存及重开核对；"
                    "OLE/MTEF 结构检查不能代替应用编辑验收"
                ),
            },
            "environment_note": environment.get("reason", ""),
        },
        "mode": mode,
        "sources": checked or {"complete": False},
        "is_compliant_final": False,  # application-level editing acceptance remains outstanding
    }
