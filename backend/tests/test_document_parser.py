"""Real file fixtures cover local extraction and the multipart API contract."""

import io
import zipfile

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from app.main import app
from app.services import document_parser as parser

client = TestClient(app)


def _docx(xml=None):
    if xml is None:
        xml = '''<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>
        <w:p><w:pPr><w:pStyle w:val="Title"/></w:pPr><w:r><w:t>研究文稿</w:t></w:r></w:p>
        <w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>研究方法</w:t></w:r></w:p>
        <w:p><w:r><w:t>样本为3264条</w:t></w:r><w:r><w:t>办件记录。</w:t></w:r></w:p>
        <w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>实验结果</w:t></w:r></w:p>
        <w:p><w:r><w:t>模型A的F1值为0.872。</w:t></w:r></w:p>
        <w:tbl><w:tr><w:tc><w:p><w:r><w:t>模型A</w:t></w:r></w:p></w:tc>
        <w:tc><w:p><w:r><w:t>0.872</w:t></w:r></w:p></w:tc></w:tr></w:tbl>
        </w:body></w:document>'''
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("word/document.xml", xml)
    return output.getvalue()


def _pdf(text=True, empty_page=False, password=None):
    writer = PdfWriter()
    page = writer.add_blank_page(width=300, height=300)
    if text:
        font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                                 NameObject("/Subtype"): NameObject("/Type1"),
                                 NameObject("/BaseFont"): NameObject("/Helvetica")})
        page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject({
            NameObject("/F1"): writer._add_object(font)})})
        stream = DecodedStreamObject()
        stream.set_data(b"BT /F1 12 Tf 20 240 Td (Sample result 0.872) Tj ET")
        page[NameObject("/Contents")] = writer._add_object(stream)
    if empty_page:
        writer.add_blank_page(width=300, height=300)
    if password:
        writer.encrypt(password)
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


@pytest.mark.parametrize("filename,content", [
    ("材料.txt", "中文材料\n\n样本共3264条。".encode()),
    ("材料.TXT", "中文材料".encode("utf-8-sig")),
    ("材料.txt", "中文材料".encode("utf-16")),
    ("材料.txt", "中文材料".encode("gb18030")),
])
def test_text_encodings_preserve_chinese(filename, content):
    data = parser.parse_document(filename, content)
    assert "中文材料" in data["text"]
    assert "�" not in data["text"]
    assert data["character_count"] == len(data["text"])


def test_markdown_title_and_sections():
    data = parser.parse_document("paper.md", "# 数字治理研究\n\n## 研究方法\n样本为3264条。\n\n## 实验结果\nF1为0.872。".encode())
    assert data["title"] == "数字治理研究"
    assert data["sections"] == [{"heading": "研究方法", "text": "样本为3264条。"},
                                {"heading": "实验结果", "text": "F1为0.872。"}]


def test_docx_paragraphs_headings_tables_and_title():
    data = parser.parse_document("paper.docx", _docx())
    assert data["title"] == "研究文稿"
    assert "样本为3264条办件记录。" in data["text"]
    assert "模型A\t0.872" in data["text"]
    assert [section["heading"] for section in data["sections"]] == ["研究方法", "实验结果"]
    assert data["page_count"] is None
    assert data["warnings"]


def test_pdf_extracts_text_and_reports_unreadable_pages():
    data = parser.parse_document("paper.pdf", _pdf(empty_page=True))
    assert "Sample result 0.872" in data["text"]
    assert data["page_count"] == 2
    assert any("第 2 页" in warning for warning in data["warnings"])


@pytest.mark.parametrize("filename,content,code", [
    ("old.doc", b"doc", "unsupported_document"),
    ("script.html", b"<html>test</html>", "unsupported_document"),
    ("empty.txt", b"", "empty_document"),
    ("spaces.txt", b"  \n ", "empty_document"),
    ("fake.txt", b"hello\x00world", "invalid_text"),
    ("fake.docx", b"not a zip", "invalid_docx"),
    ("fake.pdf", b"not a pdf", "invalid_pdf"),
    ("broken.pdf", b"%PDF-1.4\ncorrupted", "invalid_pdf"),
    ("bad.docx", _docx("<broken>"), "invalid_docx"),
    ("entity.docx", _docx('<!DOCTYPE a [<!ENTITY a "text">]><a/>'), "invalid_docx"),
])
def test_invalid_inputs_have_actionable_errors(filename, content, code):
    with pytest.raises(parser.DocumentParseError) as caught:
        parser.parse_document(filename, content)
    assert caught.value.code == code


def test_scanned_or_blank_pdf_requests_ocr():
    with pytest.raises(parser.DocumentParseError, match="OCR") as caught:
        parser.parse_document("scan.pdf", _pdf(text=False))
    assert caught.value.code == "ocr_required"


def test_password_protected_pdf_is_rejected():
    with pytest.raises(parser.DocumentParseError) as caught:
        parser.parse_document("locked.pdf", _pdf(password="private"))
    assert caught.value.code == "encrypted_pdf"


def test_limits_reject_without_silent_truncation(monkeypatch):
    monkeypatch.setattr(parser, "MAX_DOCUMENT_CHARS", 5)
    with pytest.raises(parser.DocumentParseError) as caught:
        parser.parse_document("long.txt", b"too long")
    assert caught.value.status_code == 413
    monkeypatch.setattr(parser, "MAX_PDF_PAGES", 1)
    with pytest.raises(parser.DocumentParseError) as caught:
        parser.parse_document("pages.pdf", _pdf(empty_page=True))
    assert caught.value.code == "too_many_pages"


def test_docx_expanded_xml_size_is_bounded(monkeypatch):
    monkeypatch.setattr(parser, "MAX_DOCX_XML_BYTES", 10)
    with pytest.raises(parser.DocumentParseError):
        parser.parse_document("long.docx", _docx())


def test_multipart_endpoint_returns_typed_contract():
    response = client.post("/api/v1/documents/parse", files={"file": ("../paper.docx", _docx(), "application/octet-stream")})
    assert response.status_code == 200
    data = response.json()
    assert data["filename"] == "paper.docx"
    assert set(data) == {"filename", "format", "title", "text", "character_count", "page_count", "sections", "warnings", "passages", "source_id"}
    assert "0.872" in data["text"]


def test_multipart_error_and_missing_file_contract():
    response = client.post("/api/v1/documents/parse", files={"file": ("old.doc", b"data")})
    assert response.status_code == 415
    assert response.json()["error"]["code"] == "unsupported_document"
    response = client.post("/api/v1/documents/parse")
    assert response.status_code == 422
    assert "error" in response.json()


def test_uploaded_size_is_bounded_before_parsing(monkeypatch):
    monkeypatch.setattr(parser, "MAX_UPLOAD_BYTES", 100)
    response = client.post("/api/v1/documents/parse", files={"file": ("large.txt", b"x" * 101)})
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "document_too_large"
