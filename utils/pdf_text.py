"""Text of PDF files, read in a separate process with limits.

PDF files come from unknown websites. A crafted file can keep a parser busy for
hours or fill the memory, and a thread cannot be stopped from outside.
"""
from __future__ import annotations

import contextlib
import json
import subprocess
import sys
from threading import BoundedSemaphore

PDF_MIME = "application/pdf"
_MAX_PAGES = 2000
_TIMEOUT_SECONDS = 60
_MEMORY_LIMIT = 1536 * 1024 * 1024
# Each reader may use a whole core and the memory above.
_slots = BoundedSemaphore(2)


class PdfError(ValueError):
    """The file has no usable text. The message is written for the user."""


def is_pdf(data: bytes) -> bool:
    """Whether the content is a PDF, whatever the server calls it."""
    return b"%PDF-" in data[:1024]


def pdf_text(data: bytes, max_chars: int, timeout: float = _TIMEOUT_SECONDS) -> str:
    """Text of a PDF, each page under a ``[Page N]`` line. Reading stops after *max_chars*."""
    with _slots:
        try:
            # -I: neither the working directory nor PYTHON* variables decide what is imported
            done = subprocess.run(
                [sys.executable, "-I", __file__, str(max_chars)],
                input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=timeout, check=True,
            )
            reply = json.loads(done.stdout)
        except (subprocess.SubprocessError, OSError, ValueError):
            raise PdfError("This PDF could not be read") from None
    if error := reply.get("error"):
        raise PdfError(error)
    return reply["text"]


def _extract(data: bytes, max_chars: int) -> dict[str, str]:
    from io import BytesIO

    from pypdf import PdfReader

    reader = PdfReader(BytesIO(data))
    # Many files are encrypted with an empty password and open everywhere.
    if reader.is_encrypted and not reader.decrypt(""):
        return {"error": "This PDF is protected with a password"}
    parts: list[str] = []
    length = 0
    for number, page in enumerate(reader.pages, 1):
        if number > _MAX_PAGES or length >= max_chars:
            break
        try:
            text = (page.extract_text() or "").strip()
        except Exception:  # noqa: BLE001 - one damaged page must not discard the others
            continue
        if text:
            parts.append(f"[Page {number}]\n{text}")
            length += len(parts[-1]) + 2
    if not parts:
        return {"error": "This PDF has no text. Scanned pages need text recognition (OCR) first."}
    return {"text": "\n\n".join(parts)[:max_chars]}


def _main() -> None:
    with contextlib.suppress(ImportError, ValueError, OSError):  # no such limits on Windows
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (_MEMORY_LIMIT, _MEMORY_LIMIT))
    reply = _extract(sys.stdin.buffer.read(), int(sys.argv[1]))
    # ASCII: half a surrogate pair out of a broken font must not stop the output
    sys.stdout.write(json.dumps(reply))


if __name__ == "__main__":
    _main()
