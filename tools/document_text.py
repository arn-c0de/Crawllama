"""Plain text of PDF and Word files.

These formats come from elsewhere and their parsers are complex, so
:func:`extract_text` runs them in a process of their own that can be stopped:
``python -m tools.document_text pdf < file``.
"""
import io
import re
import subprocess
import sys
import zipfile
from pathlib import Path
from xml.etree import ElementTree

MAX_TEXT_CHARS = 3_000_000
_MAX_XML_BYTES = 60 * 1024 * 1024
_MAX_MEMORY_BYTES = 2 * 1024 * 1024 * 1024
_TIMEOUT_SECONDS = 90
_WORD = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_EXIT_ENCRYPTED, _EXIT_TOO_LONG = 3, 4


class UnreadableDocument(ValueError):
    """The file cannot be turned into text. The message is meant for the user."""


def document_kind(data: bytes) -> str | None:
    """"pdf" or "docx", judged by the content and not by the file name."""
    if data[:1024].lstrip().startswith(b"%PDF-"):
        return "pdf"
    if data.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                return "docx" if "word/document.xml" in archive.namelist() else None
        except (zipfile.BadZipFile, ValueError):
            return None
    return None


def extract_text(data: bytes) -> str:
    """Text of a PDF or Word file, or :class:`UnreadableDocument`."""
    kind = document_kind(data)
    if kind is None:
        raise UnreadableDocument("Only PDF and Word files (.docx) can be converted")
    try:
        result = subprocess.run(  # noqa: S603 - fixed command, the file arrives on stdin
            [sys.executable, "-m", "tools.document_text", kind], input=data, capture_output=True,
            timeout=_TIMEOUT_SECONDS, cwd=Path(__file__).resolve().parent.parent, check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise UnreadableDocument("Reading the file took too long") from exc
    if result.returncode == _EXIT_ENCRYPTED:
        raise UnreadableDocument("The file is protected with a password")
    if result.returncode == _EXIT_TOO_LONG:
        raise UnreadableDocument("The file is too long. Split it into smaller files.")
    if result.returncode:
        raise UnreadableDocument("The file is damaged or cannot be read")
    text = result.stdout.decode("utf-8", errors="replace")
    if not text.strip():
        raise UnreadableDocument("The file contains no text. Scanned pages need text recognition (OCR) first.")
    return text


class _TooLong(Exception):
    pass


def _joined(blocks) -> str:
    parts, length = [], 0
    for block in blocks:
        length += len(block) + 2
        if length > MAX_TEXT_CHARS:
            raise _TooLong
        parts.append(block)
    return "\n\n".join(parts)


def _pdf_text(data: bytes) -> str:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    if reader.is_encrypted and not reader.decrypt(""):
        sys.exit(_EXIT_ENCRYPTED)
    return _joined(text for page in reader.pages if (text := (page.extract_text() or "").strip()))


def _paragraph(node: ElementTree.Element) -> str:
    pieces = []
    for part in node.iter():
        if part.tag == f"{_WORD}t":
            pieces.append(part.text or "")
        elif part.tag == f"{_WORD}tab":
            pieces.append("\t")
        elif part.tag in (f"{_WORD}br", f"{_WORD}cr"):
            pieces.append("\n")
    text = "".join(pieces).strip()
    style = node.find(f"{_WORD}pPr/{_WORD}pStyle")
    heading = re.fullmatch(r"(?:Heading|berschrift|Überschrift)(\d)", style.get(f"{_WORD}val", "")) if style is not None else None
    return f"{'#' * min(int(heading[1]), 6)} {text}" if heading and text and int(heading[1]) else text


def _table(node: ElementTree.Element) -> str:
    rows = [
        " | ".join(
            " ".join(filter(None, (_paragraph(paragraph) for paragraph in cell.iter(f"{_WORD}p")))).replace("\n", " ")
            for cell in row.iterfind(f"{_WORD}tc")
        )
        for row in node.iterfind(f"{_WORD}tr")
    ]
    return "\n".join(f"| {row} |" for row in rows if row.strip(" |"))


def _blocks(body: ElementTree.Element):
    for node in body:
        if node.tag == f"{_WORD}p":
            text = _paragraph(node)
        elif node.tag == f"{_WORD}tbl":
            text = _table(node)
        elif node.tag == f"{_WORD}sdt":  # content control, for example a table of contents
            content = node.find(f"{_WORD}sdtContent")
            text = "\n\n".join(_blocks(content)) if content is not None else ""
        else:
            continue
        if text:
            yield text


def _docx_text(data: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as archive, archive.open("word/document.xml") as stream:
        xml = stream.read(_MAX_XML_BYTES + 1)
    if len(xml) > _MAX_XML_BYTES:
        raise _TooLong
    # Word writes no document type. Refusing it rules out entity expansion.
    if b"<!DOCTYPE" in xml or b"<!ENTITY" in xml:
        raise ValueError("Unexpected document type")
    body = ElementTree.fromstring(xml).find(f"{_WORD}body")  # noqa: S314 - see above
    return _joined(_blocks(body)) if body is not None else ""


def main() -> None:
    try:
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (_MAX_MEMORY_BYTES, _MAX_MEMORY_BYTES))
    except (ImportError, ValueError, OSError):
        pass  # not available on Windows
    try:
        text = {"pdf": _pdf_text, "docx": _docx_text}[sys.argv[1]](sys.stdin.buffer.read())
    except _TooLong:
        sys.exit(_EXIT_TOO_LONG)
    sys.stdout.buffer.write(text.encode("utf-8", errors="replace"))


if __name__ == "__main__":
    main()
