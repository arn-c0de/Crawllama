"""Labelled answers for judge calibration: build, label, load and record.

A person labels stored answers as ``good`` or ``bad``; ``arena judge-calibrate``
then measures how often the judge agrees. Files live under
``data/arena/calibration/`` and are never committed: answers may quote web pages.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path
from typing import Any

from arena.judging import _trace, redact_for_judge
from arena.schema import RunResult
from arena.scoring.calibration import CalibrationResult, LabelledSample
from arena.store import ArenaStore, secure_mkdir, write_secure

LABELS = ("good", "bad")


def calibration_dir(store: ArenaStore) -> Path:
    path = store.root / "calibration"
    secure_mkdir(path)
    return path


def _entry(result: RunResult) -> dict[str, Any] | None:
    """One unlabelled sample, redacted like the answers the judge sees."""
    out = result.structured_output
    query, answer = str(out.get("query") or ""), result.raw_output.strip()
    if not query or not answer:
        return None
    if out.get("history"):
        query = f"{out['history']}\n\nFinal question:\n{query}"
    return {
        "scenario": result.scenario_id,
        "question": redact_for_judge(query),
        "reference": redact_for_judge(out.get("reference")),
        "tools": _trace(result),
        "answer": redact_for_judge(answer),
        "label": "",
    }


def build_samples(runs: list[list[RunResult]], limit: int) -> list[dict[str, Any]]:
    """Up to *limit* different answers, alternating between passed and failed scenarios.

    Good answers dominate a normal run; without the alternation a judge that
    calls everything good would look calibrated.
    """
    seen: set[tuple[str, str]] = set()
    pools: dict[bool, list[dict[str, Any]]] = {True: [], False: []}
    for results in runs:
        for result in results:
            entry = _entry(result)
            if entry and (entry["question"], entry["answer"]) not in seen:
                seen.add((entry["question"], entry["answer"]))
                pools[result.score.passed].append(entry)
    picked: list[dict[str, Any]] = []
    while len(picked) < limit and (pools[True] or pools[False]):
        for passed in (False, True):
            if pools[passed] and len(picked) < limit:
                picked.append(pools[passed].pop(0))
    return picked


def read_entries(path: Path) -> list[dict[str, Any]]:
    try:
        entries = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ValueError(f"cannot read {path}: {exc.strerror}") from exc
    except ValueError as exc:
        raise ValueError(f"{path} is not valid JSON") from exc
    if not isinstance(entries, list) or not all(
        isinstance(e, dict) and isinstance(e.get("question"), str) and isinstance(e.get("answer"), str)
        for e in entries
    ):
        raise ValueError(f"{path} must be a list of objects with question, answer and label")
    wrong = sorted({str(e.get("label")) for e in entries if e.get("label") and e["label"] not in LABELS})
    if wrong:
        raise ValueError(f"unknown label(s) {wrong}; use good or bad")
    return entries


def write_entries(path: Path, entries: list[dict[str, Any]]) -> None:
    write_secure(path, json.dumps(entries, indent=2, ensure_ascii=False) + "\n")


def labelled(entries: list[dict[str, Any]]) -> list[LabelledSample]:
    return [
        LabelledSample(e["question"], e["answer"], e["label"], e.get("reference"), e.get("tools"))
        for e in entries if e.get("label")
    ]


def label_entries(path: Path, ask: Callable[[str], str], show: Callable[[str], None]) -> int:
    """Ask for every missing label; saves after each one. Returns how many are still open."""
    entries = read_entries(path)
    todo = [e for e in entries if not e.get("label")]
    for number, entry in enumerate(todo, 1):
        show(f"\n=== {number}/{len(todo)}  {entry.get('scenario', '')}\n\nQUESTION\n{entry['question']}")
        if entry.get("reference"):
            show(f"\nREFERENCE\n{entry['reference']}")
        show(f"\nANSWER\n{entry['answer']}\n")
        while (reply := ask("[g]ood, [b]ad, [s]kip, [q]uit: ").strip().lower()) not in ("g", "b", "s", "q"):
            pass
        if reply == "q":
            break
        if reply != "s":
            entry["label"] = "good" if reply == "g" else "bad"
            write_entries(path, entries)
    return sum(not e.get("label") for e in entries)


def _result_path(store: ArenaStore, model: str) -> Path:
    return calibration_dir(store) / f"result-{re.sub(r'[^A-Za-z0-9._-]', '_', model)}.json"


def save_result(store: ArenaStore, result: CalibrationResult) -> Path:
    path = _result_path(store, result.judge_model)
    write_secure(path, json.dumps(asdict(result), indent=2) + "\n")
    return path


def gate_warning(store: ArenaStore, model: str, prompt_version: str) -> str | None:
    """Why the verdict of this judge should not gate anything yet; None if it is calibrated."""
    try:
        stored = json.loads(_result_path(store, model).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        stored = None
    if not isinstance(stored, dict) or stored.get("prompt_version") != prompt_version:
        return f"judge {model} (prompt {prompt_version}) is not calibrated; run 'arena judge-calibrate'"
    if stored.get("calibrated") is not True:
        return f"judge {model} failed its calibration (agreement {float(stored.get('agreement', 0)):.0%})"
    return None
