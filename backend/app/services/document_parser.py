"""Parse uploaded bytes locally; never execute documents or save originals.

DOCX is read directly as OOXML. PDF text extraction uses pypdf. Scanned pages
are reported rather than presented as a successfully imported full document.
"""

import io
import re
import zipfile
from xml.etree import ElementTree as ET

from pypdf import PdfReader

MAX_UPLOAD_BYTES = 10 * 1024 * 1024
MAX_DOCUMENT_CHARS = 100_000
MAX_PDF_PAGES = 200
MAX_DOCX_XML_BYTES = 30 * 1024 * 1024
SUPPORTED_EXTENSIONS = {"pdf", "docx", "txt", "md"}
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_KNOWN_HEADINGS = {
    "摘要", "引言", "研究问题", "文献综述", "研究方法", "方法", "数据与方法", "实验结果",
    "实证结果", "研究结果", "结果", "讨论", "局限性", "研究局限", "结论", "参考文献",
    "政策背景", "政策措施", "执行情况", "成效评估", "对策建议",
}


class DocumentParseError(ValueError):
    def __init__(self, code: str, message: str, status_code: int = 400):
        super().__init__(message)
        self.code = code
        self.status_code = status_code


def _clean(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\ufeff", "")
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _is_heading(line: str) -> bool:
    if re.match(r"^#{1,6}\s+\S", line):
        return True
    plain = re.sub(r"^(?:第[一二三四五六七八九十百\d]+[章节]\s*|[一二三四五六七八九十]+[、.．]\s*|\d+(?:\.\d+)*[、.．]?\s*)", "", line)
    return plain.rstrip("：:") in _KNOWN_HEADINGS


def _split_sections(blocks: list[tuple[str, bool]]) -> list[dict]:
    sections = []
    heading = ""
    paragraphs: list[str] = []
    for text, is_heading in blocks:
        if is_heading:
            if heading and paragraphs:
                sections.append({"heading": heading, "text": "\n\n".join(paragraphs)})
            heading = re.sub(r"^#{1,6}\s+", "", text).strip()
            paragraphs = []
        elif text:
            paragraphs.append(text)
    if heading and paragraphs:
        sections.append({"heading": heading, "text": "\n\n".join(paragraphs)})
    return sections


def _text_blocks(text: str) -> list[tuple[str, bool]]:
    return [(line.strip(), _is_heading(line.strip())) for line in text.splitlines() if line.strip()]


def _parse_text(content: bytes) -> tuple[str, list[tuple[str, bool]], list[str]]:
    if content.startswith((b"\xff\xfe", b"\xfe\xff")):
        encodings = ["utf-16"]
    else:
        if b"\x00" in content:
            raise DocumentParseError("invalid_text", "文件含二进制内容，请上传真实的 TXT 或 Markdown 文档。")
        encodings = ["utf-8-sig", "gb18030"]
    for encoding in encodings:
        try:
            text = _clean(content.decode(encoding))
            return text, _text_blocks(text), []
        except UnicodeError:
            continue
    raise DocumentParseError("unsupported_encoding", "无法识别文本编码，请将文件另存为 UTF-8 后再上传。")


def _paragraph(element: ET.Element) -> str:
    parts = []
    for node in element.iter():
        if node.tag == _W + "t":
            parts.append(node.text or "")
        elif node.tag == _W + "tab":
            parts.append("\t")
        elif node.tag in {_W + "br", _W + "cr"}:
            parts.append("\n")
    return "".join(parts).strip()


def _parse_docx(content: bytes) -> tuple[str, list[tuple[str, bool]], list[str], str]:
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            members = archive.infolist()
            if len(members) > 2000 or sum(item.file_size for item in members) > 100 * 1024 * 1024:
                raise DocumentParseError("document_too_large", "Word 文档展开后过大，请拆分后上传。", 413)
            info = archive.getinfo("word/document.xml")
            if info.file_size > MAX_DOCX_XML_BYTES or info.flag_bits & 1:
                raise DocumentParseError("invalid_docx", "Word 文档过大或已加密，请拆分或取消密码保护。")
            xml = archive.read(info)
    except DocumentParseError:
        raise
    except (zipfile.BadZipFile, KeyError, RuntimeError, NotImplementedError, OSError) as exc:
        raise DocumentParseError("invalid_docx", "无法读取 Word 文档，请确认文件是未损坏的 .docx。") from exc
    if b"<!DOCTYPE" in xml.upper() or b"<!ENTITY" in xml.upper():
        raise DocumentParseError("invalid_docx", "Word 文档包含不支持的 XML 声明，请另存为标准 .docx。")
    try:
        body = ET.fromstring(xml).find(_W + "body")
    except ET.ParseError as exc:
        raise DocumentParseError("invalid_docx", "Word 文档结构损坏，请重新另存为 .docx。") from exc
    if body is None:
        raise DocumentParseError("invalid_docx", "Word 文档中没有可读取的正文。")
    blocks = []
    title = ""
    for node in body:
        if node.tag == _W + "p":
            text = _paragraph(node)
            style = node.find(f"{_W}pPr/{_W}pStyle")
            name = style.get(_W + "val", "") if style is not None else ""
            heading = bool(re.match(r"^(?:heading|标题)[1-9]$", name, re.IGNORECASE)) or _is_heading(text)
            if name.lower() == "title" and not title:
                title = text
            if text:
                blocks.append((text, heading))
        elif node.tag == _W + "tbl":
            rows = []
            for row in node.findall(_W + "tr"):
                cells = [" ".join(_paragraph(p) for p in cell.findall(_W + "p")) for cell in row.findall(_W + "tc")]
                rows.append("\t".join(cells))
            if rows:
                blocks.append(("\n".join(rows), False))
    text = _clean("\n\n".join(text for text, _ in blocks))
    warnings = ["已提取正文、标题和表格文字。图片内文字、批注和页眉页脚不在解析范围内。"]
    return text, blocks, warnings, title


def _parse_pdf(content: bytes) -> tuple[str, list[tuple[str, bool]], list[str], int, list[dict]]:
    if b"%PDF-" not in content[:1024]:
        raise DocumentParseError("invalid_pdf", "文件内容不是有效的 PDF，请检查后重新上传。")
    try:
        reader = PdfReader(io.BytesIO(content))
        if reader.is_encrypted and not reader.decrypt(""):
            raise DocumentParseError("encrypted_pdf", "PDF 需要密码，请取消密码保护后重新上传。")
        count = len(reader.pages)
        if count > MAX_PDF_PAGES:
            raise DocumentParseError("too_many_pages", f"PDF 超过 {MAX_PDF_PAGES} 页，请拆分后上传。", 413)
        pages = []
        passages = []
        empty_pages = []
        length = 0
        for index, page in enumerate(reader.pages, 1):
            text = _clean(page.extract_text() or "")
            length += len(text)
            if length > MAX_DOCUMENT_CHARS:
                raise DocumentParseError("text_too_long", "解析文字超过 10 万字，请拆分文档后上传。", 413)
            if not text:
                empty_pages.append(index)
            pages.append(text)
            for paragraph in re.split(r"\n+", text):
                if paragraph.strip():
                    passages.append({"page": index, "paragraph": len(passages) + 1, "text": paragraph.strip()})
    except DocumentParseError:
        raise
    except Exception as exc:
        raise DocumentParseError("invalid_pdf", "无法解析 PDF，请确认文件未损坏且已取消密码保护。") from exc
    if not any(pages):
        raise DocumentParseError("ocr_required", "未提取到可复制的文字。这可能是扫描版 PDF，请先做 OCR 识别再上传。")
    warnings = []
    if empty_pages:
        numbers = "、".join(str(page) for page in empty_pages[:10])
        warnings.append(f"第 {numbers} 页未提取到文字，可能为空白页或扫描页，请核对原文，必要时先做 OCR。")
    warnings.append("PDF 按阅读顺序提取文字，分栏、复杂表格和公式请在预览中核对。")
    text = _clean("\n\n".join(pages))
    return text, _text_blocks(text), warnings, count, passages


def parse_document(filename: str, content: bytes) -> dict:
    filename = (filename or "未命名文档").replace("\\", "/").split("/")[-1][:240]
    extension = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if extension not in SUPPORTED_EXTENSIONS:
        raise DocumentParseError("unsupported_document", "支持 PDF、Word（.docx）、TXT 和 Markdown。旧版 .doc 请另存为 .docx。", 415)
    if not content:
        raise DocumentParseError("empty_document", "上传文件为空，请选择有内容的文档。")
    if len(content) > MAX_UPLOAD_BYTES:
        raise DocumentParseError("document_too_large", "文档超过 10 MB，请拆分或压缩后上传。", 413)
    title = filename.rsplit(".", 1)[0]
    page_count = None
    passages = []
    if extension == "docx":
        text, blocks, warnings, parsed_title = _parse_docx(content)
        title = parsed_title or title
    elif extension == "pdf":
        text, blocks, warnings, page_count, passages = _parse_pdf(content)
    else:
        text, blocks, warnings = _parse_text(content)
        if extension == "md" and re.match(r"^#\s+", text):
            title = re.sub(r"^#\s+", "", text.splitlines()[0]).strip()
    if not text:
        raise DocumentParseError("empty_document", "文档中没有可导入的文字。")
    if len(text) > MAX_DOCUMENT_CHARS:
        raise DocumentParseError("text_too_long", "解析文字超过 10 万字，请拆分文档后上传。", 413)
    return {"filename": filename, "format": extension, "title": title[:200], "text": text,
            "character_count": len(text), "page_count": page_count,
            "sections": _split_sections(blocks), "warnings": warnings,
            "passages": passages or [{"page": None, "paragraph": index, "text": block[0]}
                                     for index, block in enumerate(blocks, 1)]}
