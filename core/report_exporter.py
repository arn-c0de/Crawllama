"""Report exporter for saving generated OSINT/research reports to file."""
import os
import re
from datetime import datetime
from itertools import count
from pathlib import Path
from typing import Any

from rich.errors import StyleSyntaxError
from rich.style import Style

from utils.private_files import chmod_quietly
from utils.secure_config import SecureConfig

EXPORT_DIR = Path("data/exports")
REPORT_KEY_PATH = Path(".encryption_key")
SUPPORTED_FORMATS = ("md", "txt")


def _generate_filepath(fmt: str) -> Path:
    """Return a timestamped export path inside EXPORT_DIR."""
    EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    # Reports may contain private OSINT/PII data — keep the dir owner-only.
    chmod_quietly(EXPORT_DIR, 0o700)
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    return EXPORT_DIR / f"report-{ts}.{fmt}.enc"


def _strip_rich_markup(text: str) -> str:
    """Strip Rich styles while keeping named citations and Markdown links."""
    def replace_tag(match: re.Match[str]) -> str:
        tag = match.group(1)
        if tag in ("/", "/link") or tag.startswith("link="):
            return ""
        try:
            Style.parse(tag.removeprefix("/"))
        except StyleSyntaxError:
            return match.group()
        return ""

    return re.sub(r"\[(/?[a-z#][^\[\]\n]*|/)\](?!\()", replace_tag, text)


def _write_encrypted_report(path: Path, body: str) -> Path:
    """Encrypt a report and create its file with owner-only permissions."""
    config = SecureConfig(encryption_key_path=REPORT_KEY_PATH)
    encrypted_body = config.encrypt_value(body)
    # Reserve the name atomically. Two exports in the same second must
    # never truncate one another, even across concurrent CLI processes.
    for index in count():
        candidate = path if index == 0 else path.with_name(
            f"{path.name.split('.')[0]}-{index}{''.join(path.suffixes)}"
        )
        try:
            fd = os.open(candidate, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            continue
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as report_file:
                report_file.write(encrypted_body)
        except BaseException:
            candidate.unlink(missing_ok=True)
            raise
        chmod_quietly(candidate, 0o600)
        return candidate


def decrypt_report(path: str | Path) -> str:
    """Decrypt and return an exported report without writing plaintext to disk."""
    encrypted_body = Path(path).read_text(encoding="utf-8")
    config = SecureConfig(encryption_key_path=REPORT_KEY_PATH)
    return config.decrypt_value(encrypted_body)


def _build_markdown(query: str, content: str, timestamp: str) -> str:
    return (
        f"# Report: {query}\n\n"
        f"*Generated: {timestamp}*\n\n"
        "---\n\n"
        f"{content}\n\n"
        "---\n\n"
        "*This report is based on publicly available OSINT sources. "
        "All information was collected from open internet sources at the time of research.*\n"
    )


def _build_plaintext(query: str, content: str, timestamp: str) -> str:
    sep = "=" * 60
    clean = _strip_rich_markup(content)
    return (
        f"{sep}\n"
        f"REPORT: {query}\n"
        f"Generated: {timestamp}\n"
        f"{sep}\n\n"
        f"{clean}\n\n"
        f"{sep}\n"
        "DISCLAIMER: This report is based on publicly available OSINT sources.\n"
        "All information was collected from open internet sources at the time of research.\n"
        f"{sep}\n"
    )


def export_report(
    conversation_history: list[dict[str, Any]],
    fmt: str = "md",
    full_response: str | None = None,
) -> dict[str, Any]:
    """Export the latest report encrypted at rest with the local Fernet key.

    Args:
        conversation_history: List of {"query": ..., "response": ...} dicts
            (agent.session.conversation_history).
        fmt: Output format — "md" for Markdown, "txt" for plain text.

    Returns:
        On success: {"success": True, "path": str, "format": str}
        On failure: {"success": False, "error": str}
    """
    if not conversation_history:
        return {"success": False, "error": "No report available. Run a query first."}

    last = conversation_history[-1]
    query = last.get("query", "Untitled report")
    content = last.get("response", "")
    # The history holds a truncated excerpt (context limit); export the whole
    # answer when the caller still has it and it is the same answer.
    if full_response and content and full_response.startswith(content):
        content = full_response

    if not content:
        return {"success": False, "error": "Last response is empty — nothing to export."}

    if fmt not in SUPPORTED_FORMATS:
        return {"success": False, "error": f"Unknown format '{fmt}'. Use 'md' or 'txt'."}

    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    out_path = _generate_filepath(fmt)

    body = _build_markdown(query, content, timestamp) if fmt == "md" else _build_plaintext(query, content, timestamp)

    out_path = _write_encrypted_report(out_path, body)
    return {"success": True, "path": str(out_path), "format": fmt}
