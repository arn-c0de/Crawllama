# Model Arena & Regression Harness

> **Status:** Current | **Version:** v1.4.12 | **Last Updated:** 2026-12-04 | **Last Reviewed:** 2026-12-04

The **arena** (`arena/` package, run via `python -m arena`) is CrawlLama's
reproducible testing, benchmarking and A/B-comparison subsystem. It answers
questions `pytest` and the health dashboard cannot:

- *Did my refactor make domain analysis better or worse?* → **before/after gate**
- *Did a prompt, code, or model change improve real answers?* → **live `answers` suite + `arena judge`**
- *Is `llama3.1:8b` actually better than another model for this suite?* → **tournament**
- *Which capabilities have no scenario yet?* → **coverage report**
- *How does the same target drift over time?* → **history / drift**

It reuses existing infrastructure (agents, OSINT modules, hallucination detector,
adaptive hops) rather than reinventing measurement. The full design lives in
[`MODEL_ARENA_PLAN.md`](../../MODEL_ARENA_PLAN.md); this guide is the operational
how-to.

> **Scope:** Milestones A–F plus the live `answers` A/B suite (`live_agent` driver +
> `arena judge`) are implemented. The scenario format reference is in
> [`arena/scenarios/README.md`](../../arena/scenarios/README.md); external
> scheduling is in [`arena/scenarios/SCHEDULING.md`](../../arena/scenarios/SCHEDULING.md).

---

## 1. Mental model — how a run works

```
 suite (list of scenario ids)          profile (provider, model, params)
             │                                        │
             ▼                                        ▼
        ┌──────────────────────  ArenaRunner  ──────────────────────┐
        │  for each scenario:                                       │
        │    1. isolate state  (temp workdir: cache, memory, session)│
        │    2. pick driver    (mock | tool | memory | adaptive | …) │
        │    3. run driver     → DriverResult + telemetry events     │
        │    4. score          → hard gates first, then metric bounds │
        └───────────────────────────┬───────────────────────────────┘
                                     ▼
              data/arena/runs/<run_id>/  (manifest, results, events, summary)
                                     ▼
        compare · tournament · coverage · history · retention
```

**Two execution modes:**

1. **Deterministic offline CI suites (`smoke`, `capabilities`):** Every offline
   driver injects a **`FakeLLM`** and disables network access, so runs are fully
   reproducible and safe as a CI gate. In these suites, the profile's
   `provider`/`model` serve as *comparison-identity* labels in the manifest, and
   the world is frozen so any diff is attributable to **code** or **scenario**
   changes.
2. **Live answer A/B (`answers` suite via `live_agent` driver) & live tools (`live` suite):**
   `live_agent` passes the profile's real `provider`/`model`/`params` (`DriverContext.profile`)
   to the production `SearchAgent` + `MultiHopReasoningAgent` + Adaptive System,
   routing queries identically to the CLI (OSINT bypass, adaptive escalation) with
   isolated per-scenario session/memory/embeddings and cache disabled (`config.json`
   is read, never written). Stored runs are then compared offline with `arena judge`
   so the agent model and the judge model never compete for the same GPU. Live suites
   are stochastic and **not** meant for CI.

---

## 2. Quick start

```bash
# Validate all scenarios + suites (strict; a typo fails loudly)
uv run python -m arena validate

# List the registered drivers
uv run python -m arena drivers

# Run the deterministic CI gate with the built-in mock profile
uv run python -m arena run --suite smoke --profile mock

# Run under a named ollama profile (see §6)
uv run python -m arena run --suite smoke \
    --profile arena/scenarios/profiles/ollama-llama31-8b.json

# Inspect stored runs
uv run python -m arena list
uv run python -m arena show <run_id>
```

A passing run prints a per-scenario table and stores results under
`data/arena/runs/<run_id>/`.

---

## 2b. Autonomous eval loop (`arena eval`)

One command after every change (code, prompt, `config.json`, Ollama model):

```bash
uv run python -m arena eval --profile arena/scenarios/profiles/ollama-qwen3-4b.json
```

1. Runs the live suite `answers-full` (76 questions in 18 areas) through the real
   routing with the profile's Ollama model.
2. Looks up the **baseline** for (suite, profile id) in `data/arena/baselines.json`.
   The first full run becomes the baseline automatically.
3. A **frontier judge** (Claude) compares every answer with the baseline answer:
   blind pairwise A/B + B/A, plus a rubric-v3 grade of each answer.
4. Writes `data/arena/judgements/<baseline>__<run>.md` (+ `.json`) and
   `data/arena/latest-eval.md`, and prints a per-area summary.
5. `--promote` makes the run the new baseline when it is a full run without
   regression. `--gate` exits non-zero on regression.

| Flag | Effect |
|---|---|
| `--suite answers-quick` | One question per area (18), for fast tuning loops |
| `--area web,traps` | Only these categories (never promoted) |
| `--run <run_id>` | Judge an existing run instead of running the suite |
| `--baseline <run_id>` | Compare against a specific run |
| `--repeats N` | Run every question N times (variance) |
| `--judge claude-cli` (default) | `claude -p` with your Claude Code login: no tools, no MCP, no session file, empty temp cwd |
| `--judge anthropic` | Anthropic API (`ANTHROPIC_API_KEY` or `ant auth login`) |
| `--judge openai-compat --judge-url …` | Local judge server (previous default) |
| `--judge-model claude-haiku-5-5` | Cheaper judge for quick loops (default `claude-opus-5-5`) |
| `--workers 4` | Parallel judge calls |

**Areas** (`category` of the `eval.*` cases): knowledge, reasoning, traps
(hallucination / false premises), web, operators, wiki, multihop, routing,
page, rag, osint_net, osint_identity, osint_company, safety, session, code,
language, api. The cases are generated from
`arena/scenarios/build_answers_full.py`. Edit questions there and regenerate;
bump the `.vN` suffix when a question changes meaning.

**Rubric v3** (pointwise, each 0–1): correctness 0.40, completeness 0.20,
sources 0.15, tool use 0.15, language 0.10. Hallucination (invented facts,
sources, or an accepted false premise) caps the score at 0.2. The judge sees
the reference answer and the **tool trace**.

**Tool trace & tool gates.** Production code emits `tool.started` for every
tool call (`web_search`, `read_page`, `wiki_lookup`, `rag_search`, and
`osint.<email|phone|domain|ip|username|company|advanced_search>`), plus
`tool.selected` for the tool decision. The runner stores the trace in
`structured_output.tool_trace`. Scenarios can gate on it:

```json
"expect": {"tools": {"must_use": ["wiki_lookup"], "must_not_use": ["web_search"],
                     "any_of": ["web_search", "osint.advanced_search"], "none": false, "max_calls": 3}}
```

**New drivers:** `live_session` (several `turns` through one agent and session;
the last answer is scored, and the judge sees the history) and `live_api` (FastAPI
in-process via `TestClient` with the live agents; `requests` list, status
checks). All live drivers swap the global `MemoryStore` for one in the
scenario workdir, so OSINT and `remember` never write to `data/memory.json`.

**Privacy.** With a cloud judge, emails, international phone numbers and
secret tokens are masked before an answer is sent. IPs and numbers stay,
because they are graded. OSINT cases use placeholder data only (`example.com`,
`8.8.8.8`, `octocat`).

**Noise.** Live answers vary. `temperature: 0` profiles, the pairwise
`--min-margin` (default 2) and the bootstrap CI of the score delta absorb
single flips. Cases tagged `volatile` (current events) count in the pairwise
tally but not in the score mean. To see the noise floor of a model, judge a
run against a second run of the same code (`arena eval --run <id2> --baseline <id1>`).

```bash
# tuning: compare models / parameter variants on the same rubric
uv run python -m arena tune --suite answers-quick \
    --profiles arena/scenarios/profiles/ollama-qwen3-4b.json,arena/scenarios/profiles/ollama-llama31-8b.json
uv run python -m arena evals --suite answers-full   # score over time
./full-screening.sh --eval --profile arena/scenarios/profiles/ollama-qwen3-4b.json
```

---

## 3. CLI reference

All commands are subcommands of `python -m arena` and accept a global
`--root <dir>` to point at a different data root (default `data/arena`).

| Command | Purpose |
|---|---|
| `validate` | Validate every scenario/suite JSON (strict, `extra="forbid"`). |
| `drivers` | List registered driver names. |
| `run --suite S --profile P` | Run suite `S` under profile `P`; store + score. Flags: `--seed`, `--no-store`, `--json`. |
| `list` | List indexed runs (from `index.jsonl`). |
| `show <run_id>` | Show one run's manifest + per-scenario results. |
| `compare --before <id> --after <id>` | Before/after diff + regression gate over two existing runs. |
| `compare-sha --before <ref> --after <ref> --suite S` | Check out two git SHAs into worktrees, run the suite in each, and compare. |
| `eval --profile P` | **Autonomous answer eval:** run a live suite (default `answers-full`), compare with the baseline, judge with Claude, write a report, optionally `--promote`. See §2b. |
| `baseline [--set <id>]` | List the answer baselines per suite/profile, or set one. |
| `evals [--suite S]` | Judge-score history of all stored evals. |
| `tune --profiles a,b,c` | Run a live suite under several profiles and rank them by judge score, per area. |
| `judge --before <id> --after <id>` | Blind A/B + B/A LLM-judged comparison (and reference-based pointwise scores) of two stored live runs. Flags: `--judge {claude-cli\|anthropic\|openai-compat}`, `--judge-model`, `--effort`, `--workers`, `--no-cache`, `--no-pointwise`, `--min-margin` (default `2`), `--gate`, `--format {md\|json}`. |
| `coverage` | Capability coverage report (drivers/tools → scenarios). Flag: `--gate`. |
| `tournament --profiles a,b,c --suite S` | Run one suite across N profiles and rank them. |
| `history --target T` | Longitudinal timeline for a target. |
| `retention [--delete <id>] [--rebuild-index]` | Delete a run's artifacts / rebuild the index. |
| `doctor` | Report incomplete (crashed) run directories. |

### Comparison & gating

`compare` enforces **field-specific comparability** (plan §21): to compare two
runs you must vary exactly one dimension and hold the rest equal.

```bash
# Code change: same model/scenarios/scorer, different code state
uv run python -m arena compare --before <baseline_id> --after <candidate_id> \
    --varying code --gate

# Model change (A/B): same code/scenarios, different provider/model
uv run python -m arena compare --before <run_a> --after <run_b> \
    --varying model --gate
```

- `--varying {code|model|scenarios|scorer|evidence}` — the one dimension expected
  to differ (default `code`).
- `--allow-mismatch <field>` (repeatable) — permit a normally-required-equal
  dimension to differ; the report flags it.
- `--gate` — **exit non-zero on regression**, for CI.
- `--format {md|json}`.

The comparator refuses (or flags) mismatched manifests rather than silently
comparing incomparable runs.

### Live answer A/B & LLM judge

```bash
# 1. Run the live answers suite against two profiles or code states
uv run python -m arena run --suite answers \
    --profile arena/scenarios/profiles/ollama-qwen3-4b.json
uv run python -m arena run --suite answers \
    --profile arena/scenarios/profiles/ollama-llama31-8b.json

# 2. Judge the two stored runs offline via an OpenAI-compatible judge endpoint
uv run python -m arena judge --before <run_a> --after <run_b> \
    --judge-url http://127.0.0.1:8081/v1 \
    --min-margin 2 --gate --format md
```

- Runs blind A/B + B/A pairwise preference plus reference-based pointwise scoring
  (rubric `v2` scores correctness first and caps fabricated content at `0.2`; pass
  `--no-pointwise` to halve judge calls).
- Reports win/tie/loss and paired bootstrap CI. `--gate` fails only when net losses
  (`losses - wins`) meet or exceed `--min-margin` (default `2`) to absorb single-item
  live-web variance.

### Tournament

```bash
uv run python -m arena tournament \
    --profiles mock,arena/scenarios/profiles/ollama-llama31-8b.json \
    --suite smoke --format md
```

Runs the same suite under each profile and ranks them, with per-category
breakdown. Hard-gate results are always shown **separately** from composite
rankings (a hard failure is never averaged away).

---

## 4. Scenarios, suites & drivers

A **scenario** (`arena/scenarios/cases/<id>.json`) declares a `driver`, an
`input` payload, a `fixture_mode` (`pure | replay | live`) and an `expect` block
of gates/metrics. A **suite** (`arena/scenarios/suites/<id>.json`) is an ordered
list of scenario ids. Full format: [`arena/scenarios/README.md`](../../arena/scenarios/README.md).

### Built-in suites

| Suite | What it exercises | Network / LLM |
|---|---|---|
| `smoke` | Operators, cache, memory, adaptive escalation, offline OSINT, hallucination guard, compliance, fallback, plugin load/invoke/unload. **The CI regression gate.** | none |
| `capabilities` | The **real** `SearchAgent` (context-only) and `MultiHopReasoningAgent`, built offline with an injected fake LLM. Heavier. | none |
| `live` | Network-bound tools: web search, page read, wiki, RAG. **Not run in CI.** | requires network/embeddings |
| `answers` | 12 real end-to-end questions (knowledge, reasoning, hallucination traps, web/wiki, multi-hop, analysis, code, search operators, IP OSINT) scored with keyword groups, forbidden strings, and reference answers for `arena judge`. **Not run in CI.** | live LLM + network |

### Drivers

Each scenario names a driver that adapts one production capability to the arena:

```
adaptive  agent  compliance  fallback  hallucination  live_agent
memory    mock   multihop    osint     plugin         tool
```

`agent` and `multihop` construct the real production agents offline (neutralised
web, isolated temp workdir, injected `FakeLLM`). `live_agent` runs the real
production agents with the profile's live LLM and CLI-equivalent routing for
answer-quality A/B. The rest are pure/offline leaf operations.

---

## 5. Scoring

Scoring is deterministic rules (Milestone A–D); the metric hierarchy (plan §22):

1. **Hard gates** — execution success, `must_include`/`must_not_include`,
   required fields, expected escalation/cache/tool behaviour. **Any** hard-gate
   failure fails the scenario and is never hidden inside a weighted mean.
2. **Metric bounds** — numeric `min`/`max` checks (e.g. `operator_coverage ≥ 1.0`).

A scenario passes only when **every** hard gate **and every** metric bound passes.
LLM-as-judge scoring (`scoring/judge.py`, pinned judge model, pairwise + blind
ordering + calibration) is available for model-comparison use but is never the
sole gate.

---

## 6. Profiles (including Ollama)

A **profile** is a JSON file (or the built-in `mock`) describing the model and
generation parameters for a run:

```json
{
  "id": "ollama-llama31-8b",
  "provider": "ollama",
  "model": "llama3.1:8b",
  "params": {
    "temperature": 0.0,
    "seed": 0,
    "num_ctx": 16384,
    "max_tokens": 4096
  },
  "code_state": "WORKTREE",
  "config_overrides": {}
}
```

Checked-in profiles under `arena/scenarios/profiles/`:
- `ollama-llama31-8b.json` (`llama3.1:8b`, `num_ctx=16384`, `max_tokens=4096`)
- `ollama-qwen3-4b.json` (`qwen3:4b`, `num_ctx=16384`, `max_tokens=4096`)
- Built-in: `mock` (`provider=mock, model=mock`)

Pass a profile by path: `--profile arena/scenarios/profiles/ollama-llama31-8b.json`.
In offline suites (`smoke`, `capabilities`) the profile labels the manifest for
comparability; in live suites (`answers` via `live_agent`) it drives actual model
inference through `DriverContext.profile`.

---

## 7. Storage layout

Results live under `data/arena/` (owner-only `0o700`, git-ignored, may contain
PII). One atomic directory per run (plan §21):

```
data/arena/
  index.jsonl                     # one summary row per run (id, sha, model, pass/total, ts)
  runs/<run_id>/
    manifest.json                 # reproducibility contract (git sha/dirty, config_hash, profile, hashes)
    results.jsonl                 # one line per scenario result (metrics, score, gates)
    events.jsonl                  # telemetry events (OpenTelemetry GenAI-aligned attrs)
    summary.json                  # run rollup (passed/failed, mean latency, provider/model)
    COMPLETE                      # marker; incomplete dirs are ignored by readers
```

- `run_id` is a sortable ULID-like id; comparison identity is a separate hash set.
- Each writer prepares a private directory ending in `.partial`, writes the
  `COMPLETE` marker last and publishes the directory with one rename.
  Duplicate run IDs are refused. `arena doctor` lists abandoned directories.
- Publication, baseline updates, deletion and index rebuilds share a file lock.
  An index reader sees the rows present when it starts iterating. If appending
  to the index fails after publication, the completed run remains available.
  Use `uv run python -m arena retention --rebuild-index` to restore the overview.
- History snapshots use calendar dates in `YYYY-MM-DD` format. New directories
  encode special characters in target names. The history reader also matches
  snapshots in older directories using the target saved in the file.
- **Events** use OpenTelemetry GenAI attribute names (`gen_ai.provider.name`,
  `gen_ai.request.model`, `gen_ai.usage.input_tokens`, …). Raw prompts, tool
  arguments and outputs are **not** stored as attributes by default (PII).

### Dataset exports

`export_sft` and `export_dpo` accept iterables and process one record at a time.
The destination is replaced only after the entire export succeeds. The caller
must supply boolean eligibility fields. Passing `force=True` allows evaluation
cases while keeping all eligibility and redaction checks active.

Each row is checked for residual patterns in content and lineage, including
metadata keys. Matching keys receive numbered placeholders when necessary.
Preference pairs with identical sanitized answers are omitted. Pattern detection
has limits, so review the data before approving it for training.

---

## 8. Determinism, isolation & CI

- **State isolation:** each scenario gets a fresh temp workdir (cache, memory,
  session) — no cross-run leakage.
- **No network / no LLM** in `smoke` and `capabilities`; an unexpected network
  call in `replay` mode is a hard failure.
- **CI gate:** run the deterministic suite on each PR and fail on regression:
  ```bash
  uv run python -m arena run --suite smoke --profile mock
  uv run python -m arena compare --before <base_run> --after <head_run> --gate
  ```
- **Full screening (tests + arena in one gate):** `./full-screening.sh` merges
  both testing layers — it runs the **pytest suite first** (unit correctness of
  every tool) and, only if green, **then the arena** (validate → coverage gate →
  smoke → capabilities). This is the "screen everything" entry point:
  ```bash
  ./full-screening.sh                  # pytest + deterministic arena
  ./full-screening.sh --live           # also the live tool suite (web/page/wiki/RAG)
  ./full-screening.sh --profile arena/scenarios/profiles/ollama-llama31-8b.json
  ```
  The `arena coverage --gate` stage enforces that **every registered tool/
  capability maps to at least one scenario**, so a new tool without a scenario
  fails the screening.
- **Scheduling is external** (cron / systemd / GitHub Actions) — the arena owns
  no scheduler. See [`arena/scenarios/SCHEDULING.md`](../../arena/scenarios/SCHEDULING.md).

---

## 9. Where things live (package map)

| Path | Responsibility |
|---|---|
| `arena/cli.py`, `arena/__main__.py` | `python -m arena` command surface |
| `arena/schema.py` | Strict Pydantic models (Scenario, Profile, Manifest, Result, Event, …) |
| `arena/loader.py` | Load + validate scenarios/suites |
| `arena/runner.py`, `arena/coordinator.py`, `arena/worker.py` | Orchestration + JSONL worker protocol |
| `arena/drivers/` | One adapter per capability (see §4) |
| `arena/collectors/` | Latency + token/usage collection |
| `arena/scoring/` | `rules`, `judge`, `calibration` |
| `arena/store.py` | Atomic run directories, index, permissions |
| `arena/compare.py`, `arena/tournament.py`, `arena/coverage.py` | Comparisons + reports |
| `arena/history.py`, `arena/drift.py` | Longitudinal timeline + drift attribution |
| `arena/datasets.py`, `arena/redact.py`, `arena/retention.py` | Fine-tuning export, PII redaction, retention |
| `arena/evidence/`, `arena/budget.py`, `arena/statistics.py` | Evidence replay, cost budgets, paired stats |
| `core/telemetry.py` | No-op-by-default event sink (`core/` never imports `arena/`) |
| `arena/scenarios/` | Checked-in JSON cases + suites + profiles |

---

## See also

- [`MODEL_ARENA_PLAN.md`](../../MODEL_ARENA_PLAN.md) — full design and rationale.
- [`arena/scenarios/README.md`](../../arena/scenarios/README.md) — scenario/suite JSON format.
- [`arena/scenarios/SCHEDULING.md`](../../arena/scenarios/SCHEDULING.md) — external scheduling recipes.
