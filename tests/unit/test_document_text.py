"""PDF and Word files become text, hostile ones an understandable error."""
import io
import zipfile

import pytest

from api.routers import documents as routes
from tools import document_text
from tools.document_text import UnreadableDocument, document_kind, extract_text

W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def docx(body, *, head=""):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("word/document.xml", f'<?xml version="1.0"?>{head}<w:document {W}><w:body>{body}</w:body></w:document>')
    return buffer.getvalue()


def pdf(text, *, password=None):
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    writer = PdfWriter()
    page = writer.add_blank_page(300, 300)
    if text:
        stream = DecodedStreamObject()
        stream.set_data(f"BT /F1 12 Tf 20 200 Td ({text}) Tj ET".encode("latin-1"))
        font = DictionaryObject({NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
                                 NameObject("/BaseFont"): NameObject("/Helvetica")})
        page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
        page[NameObject("/Contents")] = writer._add_object(stream)
    if password:
        writer.encrypt(password, algorithm="RC4-128")
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def test_word_headings_paragraphs_and_tables():
    body = (
        '<w:p><w:pPr><w:pStyle w:val="Heading2"/></w:pPr><w:r><w:t>Plan</w:t></w:r></w:p>'
        "<w:p><w:r><w:t>Grüße </w:t></w:r><w:r><w:t>an alle</w:t><w:br/><w:t>Ende</w:t></w:r></w:p><w:p/>"
        "<w:tbl><w:tr><w:tc><w:p><w:r><w:t>a</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>b</w:t></w:r></w:p></w:tc></w:tr></w:tbl>"
    )
    assert extract_text(docx(body)) == "## Plan\n\nGrüße an alle\nEnde\n\n| a | b |"


def test_pdf_text():
    assert "Hello report" in extract_text(pdf("Hello report"))


@pytest.mark.parametrize(("data", "message"), [
    (lambda: b"plain text", "Only PDF and Word"),
    (lambda: b"PK\x03\x04broken", "Only PDF and Word"),
    (lambda: b"%PDF-1.7 nothing", "damaged"),
    (lambda: pdf(""), "contains no text"),
    (lambda: pdf("secret", password="pw"), "password"),
    (lambda: docx("<w:p/>", head='<!DOCTYPE a [<!ENTITY x "y">]>'), "damaged"),
])
def test_unusable_files_are_explained(data, message):
    with pytest.raises(UnreadableDocument, match=message):
        extract_text(data())


def test_a_slow_file_is_stopped(monkeypatch):
    monkeypatch.setattr(document_text, "_TIMEOUT_SECONDS", 0.001)
    with pytest.raises(UnreadableDocument, match="too long"):
        extract_text(docx("<w:p/>"))


def test_kind_comes_from_the_content():
    assert document_kind(docx("")) == "docx"
    assert document_kind(b"\n%PDF-1.4") == "pdf"
    assert routes.extract_text is extract_text
