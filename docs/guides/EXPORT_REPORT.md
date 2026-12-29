# Export Report Guide

> **Status:** Current | **Version:** v1.4.12 | **Last Updated:** 2026-12-29 | **Last Reviewed:** 2026-12-04

Save any generated OSINT or research report to an encrypted local file for archiving or downstream use.

> Introduced in v1.4.9 (Issue #39); encrypted at rest with Fernet since v1.4.12.

---

## Overview

An in-process CLI restart keeps the full latest answer when the saved session
file, revision and conversation still match. Export before exiting CrawlLama
or loading a different session. The session file stores only the history excerpt.
The `/export-report` command writes the **latest generated report** to an encrypted file under `data/exports/`. The plaintext content is formatted as either **Markdown** or **plain text**, then protected with the local Fernet key in `.encryption_key` before it reaches disk.

---

## Commands

| Command | Output format | File extension |
|---|---|---|
| `/export-report md` | Markdown (headings, lists, links) | `.md.enc` |
| `/export-report txt` | Plain text (section separators) | `.txt.enc` |

Both commands default to Markdown when no format argument is given.

---

## Usage

### 1. Run a research query

```
> analyse company acme corp
```

CrawlLama returns the full report in the terminal.

### 2. Export the report

```
> /export-report md
[OK] Report exported (MD):
  • Saved: data/exports/report-20260305-143021.md.enc
```

```
> /export-report txt
[OK] Report exported (TXT):
  • Saved: data/exports/report-20260305-143025.txt.enc
```

---

## Output Path

Files are always written to:

```
data/exports/report-YYYYMMDD-HHMMSS.{md,txt}.enc
```

CrawlLama creates the directory when needed. If a filename is already in use, the next export gets a numeric suffix such as `report-20260305-143021-1.md.enc`.

The separate `/export` command saves a **plaintext memory snapshot** as matching JSON and text files. Both files share the same suffix and reflect the same saved state. Treat both as private data.

---

## Decrypting an Export

Exports remain encrypted on disk. Use the public helper to decrypt a report in memory:

```python
from core.report_exporter import decrypt_report

report = decrypt_report("data/exports/report-20260305-143021.md.enc")
print(report)
```

Keep `.encryption_key` private and backed up. If the key is missing, decryption raises `FileNotFoundError`. Restore the original key from your backup to read the report.

## Plaintext Format

### Markdown (`.md`)

```markdown
# Report: analyse company acme corp

*Generated: 2026-03-05 14:30:21*

---

## Company Intelligence

- **Company:** ACME Corp
- **Source Count:** 7
...

---

*This report is based on publicly available OSINT sources.
All information was collected from open internet sources at the time of research.*
```

### Plain Text (`.txt`)

```
============================================================
REPORT: analyse company acme corp
Generated: 2026-03-05 14:30:25
============================================================

Company Intelligence

Company: ACME Corp
Source Count: 7
...

============================================================
DISCLAIMER: This report is based on publicly available OSINT sources.
All information was collected from open internet sources at the time of research.
============================================================
```

> **Note:** The plain text exporter automatically strips Rich console markup tags (e.g. `[bold]`, `[cyan]`) from the output so the file is clean readable text.

---

## Error Handling

| Situation | Message |
|---|---|
| No query has been run yet | `Export failed: No report available. Run a query first.` |
| Last response was empty | `Export failed: Last response is empty — nothing to export.` |
| Unknown format passed | `Export failed: Unknown format 'xyz'. Use 'md' or 'txt'.` |

---

## Security

- Only content already generated in the current session is exported — no internal config, prompts, or API keys are included.
- Reports are encrypted at rest with Fernet and files are created with owner-only permissions (`0600`) where supported.
- The encryption key is stored separately in `.encryption_key`, which is excluded from version control.
- Source URLs from OSINT research are preserved as-is for traceability.
- The disclaimer that output is based on public OSINT sources is appended to every export.

---

## Implementation

| Component | Location |
|---|---|
| Export logic | `core/report_exporter.py` |
| CLI command handler | `cli/commands.py` — `_cmd_export_report()` |
| Unit tests | `tests/unit/test_report_exporter.py` |

### Public API (`core/report_exporter.py`)

```python
from core.report_exporter import export_report

result = export_report(
    conversation_history,  # agent.session.conversation_history
    fmt="md",              # "md" or "txt"
)

if result["success"]:
    print(result["path"])   # e.g. "data/exports/report-20260305-143021.md.enc"
    print(result["format"]) # "md"
else:
    print(result["error"])
```

---

## Related

- [OSINT Usage](../osint/OSINT_USAGE.md) — how OSINT reports are generated and `/export` memory exports
- [Company Intelligence](../osint/COMPANY_INTELLIGENCE.md) — company OSINT report structure
