"""Retention / deletion and index rebuild (plan §8, §23).

Arena outputs may contain OSINT/PII, so deletion must actually remove the
run directory (all artifacts) and the index must be rebuildable from the
surviving run summaries — never left pointing at deleted, PII-bearing data.
"""

from __future__ import annotations

import json

from arena.store import ArenaStore, plain_run_id, rmtree, write_jsonl, write_secure


def delete_run(store: ArenaStore, run_id: str) -> bool:
    """Remove a run directory and all its artifacts. Returns True if deleted.

    ``run_id`` must name a single directory inside ``runs_dir``: an empty id,
    "." / ".." or a path would otherwise delete ``runs_dir`` or its parent.
    """
    if not plain_run_id(run_id):
        raise ValueError(f"Invalid run id: {run_id!r}")
    with store.mutation():
        run_dir = store.runs_dir / run_id
        if run_dir.is_symlink() or not run_dir.is_dir():
            return False
        rmtree(run_dir)
        _drop_derived(store, run_id)
        rebuild_index(store)
        return True


def _drop_derived(store: ArenaStore, run_id: str) -> None:
    """Remove judge reports and baseline pointers that still carry the run's data.

    Reports quote the run's queries and answer excerpts, so leaving them behind
    would defeat the deletion.
    """
    judgements = store.root / "judgements"
    if judgements.is_dir() and not judgements.is_symlink():
        for path in judgements.iterdir():
            # report stems are "<before>__<after>"
            if path.is_file() and run_id in path.stem.split("__"):
                path.unlink(missing_ok=True)
    latest = store.root / "latest-eval.md"
    try:
        if latest.is_file() and run_id in latest.read_text(encoding="utf-8", errors="replace"):
            latest.unlink(missing_ok=True)
    except OSError:
        pass
    baselines = store.root / "baselines.json"
    try:
        data = json.loads(baselines.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if not isinstance(data, dict):
        return
    changed = False
    for suite_id in list(data):
        profiles = data[suite_id]
        if not isinstance(profiles, dict):
            continue
        for profile_id in [p for p, rid in profiles.items() if rid == run_id]:
            del profiles[profile_id]
            changed = True
        if not profiles:
            del data[suite_id]
    if changed:
        write_secure(baselines, json.dumps(data, indent=2, sort_keys=True))


def rebuild_index(store: ArenaStore) -> int:
    """Rewrite index.jsonl from the surviving completed run summaries.

    Returns the number of runs indexed. Any index rows pointing at deleted runs
    are dropped.
    """
    with store.mutation():
        summaries = []
        for run_id in store.list_runs():
            try:
                summary = store.read_summary(run_id)
            except (OSError, ValueError):
                continue
            if summary.run_id == run_id:
                summaries.append(summary)
        write_jsonl(store.index_path, summaries)
        return len(summaries)


def purge_all(store: ArenaStore) -> int:
    """Delete every run and clear the index. Returns number of runs removed."""
    with store.mutation():
        removed = len(store.list_runs())
        # every directory goes, including incomplete/partial ones
        if store.runs_dir.exists():
            for p in list(store.runs_dir.iterdir()):
                if p.is_dir():
                    rmtree(p)
        store.index_path.unlink(missing_ok=True)
        # reports, cached judge replies and calibration samples quote the deleted answers
        for name in ("judgements", "judge_cache", "calibration"):
            derived = store.root / name
            if derived.is_dir():
                rmtree(derived)
        for name in ("latest-eval.md", "baselines.json"):
            (store.root / name).unlink(missing_ok=True)
        return removed
