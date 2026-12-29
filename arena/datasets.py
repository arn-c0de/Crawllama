"""Fine-tuning dataset export with eligibility gating (plan §10, §23).

High score is *not* sufficient to export. Eligibility requires: a training-
permitting licence, recorded target consent/provenance, a passing recursive
PII/secret redaction, no prompt secrets or raw private tool responses,
deduplication, train/eval separation, judge/human approval, and traceable
lineage. **An ineligible run cannot be exported even with ``force``** — ``force``
only overrides the default exclusion of arena evaluation cases (contamination),
never the eligibility gate.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from arena.redact import contains_pii, redact
from arena.store import atomic_writer


class DatasetExportError(RuntimeError):
    """Raised when a dataset cannot be exported (eligibility failure)."""


class Eligibility(BaseModel):
    """The training-eligibility contract (plan §23). All must hold to export."""

    model_config = ConfigDict(extra="forbid", strict=True, validate_assignment=True)

    license_ok: bool = False
    consent_recorded: bool = False
    redaction_passed: bool = False
    no_prompt_secrets: bool = False
    deduplicated: bool = False
    train_eval_separated: bool = False
    approved: bool = False
    lineage_present: bool = False

    def failing(self) -> list[str]:
        return [k for k, v in self.model_dump().items() if not v]

    @property
    def eligible(self) -> bool:
        return not self.failing()


@dataclass
class SftRecord:
    prompt: str
    response: str
    lineage: dict = field(default_factory=dict)
    is_eval: bool = True  # arena scenarios are evaluation cases by default


@dataclass
class DpoRecord:
    prompt: str
    chosen: str
    rejected: str
    lineage: dict = field(default_factory=dict)
    is_eval: bool = True


def _guard(eligibility: Eligibility) -> None:
    if not eligibility.eligible:
        raise DatasetExportError(
            "run is not eligible for training export; failing: " + ", ".join(eligibility.failing())
        )


def _sanitized_row(record: SftRecord | DpoRecord) -> dict:
    """Apply the same recursive check to content, metadata keys and metadata values."""
    if isinstance(record, SftRecord):
        row = {
            "messages": [
                {"role": "user", "content": record.prompt},
                {"role": "assistant", "content": record.response},
            ],
            "meta": record.lineage,
        }
    else:
        row = {
            "prompt": record.prompt,
            "chosen": record.chosen,
            "rejected": record.rejected,
            "meta": record.lineage,
        }
    sanitized = redact(row)
    if contains_pii(sanitized):
        raise DatasetExportError("Residual personal data or secrets detected after redaction")
    return sanitized


def _export(
    records: Iterable[SftRecord | DpoRecord],
    eligibility: Eligibility,
    path: Path,
    record_type: type[SftRecord] | type[DpoRecord],
    force: bool,
) -> int:
    _guard(eligibility)
    count = 0
    path.parent.mkdir(parents=True, exist_ok=True)
    with atomic_writer(path) as output:
        for index, record in enumerate(records, 1):
            if not isinstance(record, record_type):
                raise DatasetExportError(f"Unexpected record type at row {index}")
            if force is not True and record.is_eval is not False:
                continue
            try:
                row = _sanitized_row(record)
                if isinstance(record, DpoRecord) and row["chosen"] == row["rejected"]:
                    continue
                line = json.dumps(row, allow_nan=False)
            except (TypeError, ValueError, RecursionError):
                raise DatasetExportError(f"Invalid dataset record at row {index}") from None
            output.write(line + "\n")
            count += 1
        # A streaming source may have revoked approval while yielding rows.
        _guard(eligibility)
    return count


def export_sft(
    records: Iterable[SftRecord],
    eligibility: Eligibility,
    out_path: str | os.PathLike[str],
    *,
    force: bool = False,
) -> int:
    """Export SFT rows. Refuses ineligible data regardless of force."""
    return _export(records, eligibility, Path(out_path), SftRecord, force)


def export_dpo(
    records: Iterable[DpoRecord],
    eligibility: Eligibility,
    out_path: str | os.PathLike[str],
    *,
    force: bool = False,
) -> int:
    """Export preference pairs whose sanitized alternatives are distinct."""
    return _export(records, eligibility, Path(out_path), DpoRecord, force)


def check_redaction(records: Iterable[SftRecord | DpoRecord]) -> bool:
    """Audit the same fields that would be written, including all lineage data."""
    try:
        for record in records:
            _sanitized_row(record)
    except (DatasetExportError, RecursionError):
        return False
    return True
