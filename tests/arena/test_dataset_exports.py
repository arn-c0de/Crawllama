"""Exports validate the actual sanitized records before replacing the destination."""
import json
import os

import pytest

from arena import datasets
from arena.datasets import (
    DatasetExportError,
    DpoRecord,
    Eligibility,
    SftRecord,
    check_redaction,
    export_dpo,
    export_sft,
)
from arena.redact import redact


@pytest.fixture
def eligible():
    return Eligibility(**dict.fromkeys(Eligibility.model_fields, True))


def test_preferences_identical_after_redaction_are_not_training_pairs(eligible, tmp_path):
    pair = DpoRecord("q", "Contact a@example.org", "Contact b@example.org", is_eval=False)
    assert export_dpo([pair], eligible, tmp_path / "out.jsonl") == 0


def test_distinct_metadata_keys_survive_redaction(eligible, tmp_path):
    lineage = {"a@example.org": "a", "b@example.org": "b", "[REDACTED_EMAIL]": "original"}
    path = tmp_path / "out.jsonl"
    record = SftRecord("q", "a", lineage, is_eval=False)
    assert export_sft([record], eligible, path) == 1
    metadata = json.loads(path.read_text())["meta"]
    assert sorted(metadata.values()) == ["a", "b", "original"]
    assert metadata["[REDACTED_EMAIL]"] == "original"
    assert "@example.org" not in path.read_text()
    assert redact(metadata) == metadata
    assert "a@example.org" in record.lineage


@pytest.mark.parametrize("kind", ["dpo", "sft"])
def test_residual_metadata_is_refused_even_with_force(eligible, tmp_path, monkeypatch, kind):
    lineage = {"source": [{"email": "private@example.org"}]}
    record = SftRecord("q", "a", lineage) if kind == "sft" else DpoRecord("q", "yes", "no", lineage)
    export = export_sft if kind == "sft" else export_dpo
    monkeypatch.setattr(datasets, "redact", lambda value: value)
    assert not check_redaction([record])
    path = tmp_path / "out.jsonl"
    path.write_text("before")
    with pytest.raises(DatasetExportError) as error:
        export([record], eligible, path, force=True)
    assert "private@example.org" not in str(error.value)
    assert path.read_text() == "before"


def test_invalid_last_record_rolls_back_whole_dataset(eligible, tmp_path):
    path = tmp_path / "out.jsonl"
    path.write_text("before")
    records = [SftRecord("q", "a"), SftRecord("p", "b", {"score": float("nan")})]
    with pytest.raises(DatasetExportError):
        export_sft(records, eligible, path, force=True)
    assert path.read_text() == "before"
    assert list(tmp_path.iterdir()) == [path]


def test_export_consumes_and_sanitizes_one_record_at_a_time(eligible, tmp_path):
    path = tmp_path / "out.jsonl"
    path.write_text("before")
    path.chmod(0o644)

    def rows():
        row = SftRecord("first", "a", is_eval=False)
        yield row
        assert path.read_text() == "before"
        row.prompt = "second"
        yield row

    assert export_sft(rows(), eligible, path) == 2
    assert [json.loads(line)["messages"][0]["content"] for line in path.read_text().splitlines()] == [
        "first", "second",
    ]
    if os.name == "posix":
        assert path.stat().st_mode & 0o777 == 0o600


def test_mutable_eligibility_cannot_change_mid_export(eligible, tmp_path):
    path = tmp_path / "out.jsonl"

    def rows():
        yield SftRecord("q", "yes", is_eval=False)
        eligible.approved = False
        yield SftRecord("q", "no", is_eval=False)

    with pytest.raises(DatasetExportError):
        export_sft(rows(), eligible, path)
    assert not path.exists()
