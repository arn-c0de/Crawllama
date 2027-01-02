"""PDF text is read in a limited subprocess."""
import subprocess
from types import SimpleNamespace

import pytest

from tools import page_reader
from utils import pdf_text as pdf


def make_pdf(*pages: str) -> bytes:
    """A minimal PDF with one line of text per page."""
    count = len(pages)
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>",
               f"<< /Type /Pages /Count {count} /Kids [{' '.join(f'{4 + 2 * i} 0 R' for i in range(count))}] >>".encode(),
               b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    for i, text in enumerate(pages):
        stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode() if text else b""
        objects.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {5 + 2 * i} 0 R "
                       "/Resources << /Font << /F1 3 0 R >> >> >>".encode())
        objects.append(b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream))
    body, offsets = b"%PDF-1.4\n", []
    for number, content in enumerate(objects, 1):
        offsets.append(len(body))
        body += b"%d 0 obj\n%s\nendobj\n" % (number, content)
    table = b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    return body + b"xref\n0 %d\n0000000000 65535 f \n%strailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % (
        len(objects) + 1, table, len(objects) + 1, len(body))


def test_pages_are_numbered_and_reading_stops_at_the_limit():
    data = make_pdf("First page", "", "Third page")
    assert pdf.pdf_text(data, 1000) == "[Page 1]\nFirst page\n\n[Page 3]\nThird page"
    assert pdf.pdf_text(data, max_chars=12) == "[Page 1]\nFir"


@pytest.mark.parametrize("data,message", [(make_pdf(""), "no text"), (b"%PDF-1.4 broken", "could not be read")])
def test_unusable_files_are_explained(data, message):
    with pytest.raises(pdf.PdfError, match=message):
        pdf.pdf_text(data, 1000)


def test_a_file_that_takes_too_long_is_given_up(monkeypatch):
    def run(*args, timeout, **kwargs):
        raise subprocess.TimeoutExpired(args[0], timeout)

    monkeypatch.setattr(pdf.subprocess, "run", run)
    with pytest.raises(pdf.PdfError):
        pdf.pdf_text(make_pdf("x"), 1000)


@pytest.mark.parametrize("content_type", ["application/pdf", "application/octet-stream"])
def test_read_page_reads_pdf_files_as_untrusted_content(monkeypatch, content_type):
    response = SimpleNamespace(
        headers={"Content-Type": content_type}, content=make_pdf("Annual report"), url="https://example.com/a.pdf")
    monkeypatch.setattr(page_reader, "is_url_not_blacklisted", lambda _: True)
    monkeypatch.setattr(page_reader, "safe_get", lambda *_, **__: response)
    text = page_reader.read_page("https://example.com/a.pdf")
    assert "Annual report" in text
    assert text != "[Page 1]\nAnnual report"  # wrapped in the trust-boundary markers
    response.content = b"\x00\x01 some other download"
    assert page_reader.read_page("https://example.com/a.pdf") is None

