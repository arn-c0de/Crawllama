# Export Report Guide

> **Status:** Current | **Version:** v1.4.12 | **Last Updated:** 2027-01-01 | **Last Reviewed:** 2027-01-01

`/export-report` saves the latest answer or OSINT report of the interactive CLI to an encrypted file under `data/exports/`.

---

## Usage

| Command | Plaintext format | File |
|---|---|---|
| `/export-report` or `/export-report md` | Markdown | `report-YYYYMMDD-HHMMSS.md.enc` |
| `/export-report txt` | Plain text | `report-YYYYMMDD-HHMMSS.txt.enc` |

```
> analyse company acme corp
...
> /export-report md
[OK] Report exported (MD):
  • Saved: data/exports/report-20260305-143021.md.enc
```

Any other format argument exports Markdown. CrawlLama creates the directory when needed. If a file name is already in use, the next export gets a numeric suffix such as `report-20260305-143021-1.md.enc`.

**Export before you exit** or load another session: the session file stores only a shortened excerpt of each answer. An in-process CLI restart (`/restart`) keeps the full latest answer when the saved session file, revision and conversation still match.

The separate `/export` command saves a **plaintext memory snapshot** as matching JSON and text files. Both files share the same suffix and reflect the same saved state. Treat both as private data.

---

## Decrypting an Export

Run this in the installation directory; it decrypts in memory and writes no plaintext file:

```python
from core.report_exporter import decrypt_report

print(decrypt_report("data/exports/report-20260305-143021.md.enc"))
```

Exports are protected with the local Fernet key in `.encryption_key`. Keep this file private and backed up. If it is missing, decryption raises `FileNotFoundError`; restore the original key from your backup to read the report.

---

## Content

Both formats contain the query as title, the generation time, the full answer with its source URLs, and a disclaimer that the report is based on publicly available OSINT sources. The plain text format uses separator lines and removes Rich console markup such as `[bold]`.

---

## Errors

| Situation | Message |
|---|---|
| No query has been run yet | `Export failed: No report available. Run a query first.` |
| Last response was empty | `Export failed: Last response is empty — nothing to export.` |
| Directory or key not usable | `Export failed: Could not save report. Check the export directory and encryption key.` |

---

## Security

- Only the latest query and answer are exported, no configuration, prompts or API keys.
- Files and directory are readable by the owner only (`0600` / `0700`) where the system supports it.
- `.encryption_key` is excluded from version control.

---

## Implementation

Export logic: `core/report_exporter.py`; command: `_cmd_export_report()` in `cli/commands.py`; tests: `tests/unit/test_report_exporter.py`.

```python
from core.report_exporter import export_report

result = export_report(
    agent.session.conversation_history,
    fmt="md",                                          # "md" or "txt"
    full_response=agent.session.last_full_response,    # otherwise the shortened excerpt is exported
)
print(result["path"] if result["success"] else result["error"])
```

Here an unsupported `fmt` returns the error `Unknown format 'xyz'. Use 'md' or 'txt'.`

## Related

- [OSINT Usage](../osint/OSINT_USAGE.md) - how OSINT reports are generated
- [Company Intelligence](../osint/COMPANY_INTELLIGENCE.md) - structure of company reports
