# External scheduling for longitudinal arena runs (plan §16)

> **Status:** Current | **Version:** v1.4.12 | **Last Updated:** 2027-01-01 | **Last Reviewed:** 2027-01-01

The arena has no scheduler of its own. Run it from cron, systemd or GitHub Actions;
each run is stored under `data/arena/runs/`. Scheduled runs do not write
`arena history` snapshots: no command does so yet, only `HistoryStore.write_snapshot`
in `arena/history.py`.

For answer quality over time, schedule
`arena eval --gate --profile <profile.json>` instead and read `arena evals`. It needs
Ollama and a [judge](../../docs/guides/ARENA.md#live-answer-ab--llm-judge).

## cron

A cron entry must be on one line:

```cron
# Live tool suite every day at 03:00
0 3 * * * cd /path/to/crawllama && .venv/bin/python -m arena run --suite live --profile mock >> logs/arena-live.log 2>&1
```

## systemd timer

```ini
# /etc/systemd/system/arena-live.timer
[Timer]
OnCalendar=daily
Persistent=true
[Install]
WantedBy=timers.target
```

```ini
# /etc/systemd/system/arena-live.service
[Service]
Type=oneshot
WorkingDirectory=/path/to/crawllama
ExecStart=/path/to/crawllama/.venv/bin/python -m arena run --suite live --profile mock
```

Enable it with `systemctl enable --now arena-live.timer`.

## GitHub Actions (deterministic gate only)

```yaml
name: arena-gate
on: [pull_request]
jobs:
  smoke:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: astral-sh/setup-uv@v5
      - run: uv sync --locked --all-extras
      - run: uv run python -m arena run --suite smoke --profile mock   # exits non-zero on failure
      - run: uv run python -m arena coverage --gate                    # exits non-zero on coverage gaps
```

This workflow is an example; the repository does not ship it. Only deterministic
suites belong in CI. Live runs need the network and a host you control.
