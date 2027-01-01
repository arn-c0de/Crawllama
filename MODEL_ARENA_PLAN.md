# CrawlLama Model Arena & Regression Testing Harness — Design Plan

> **Status:** Implemented in part (open items in §24) | **Version:** v1.4.12 | **Last Updated:** 2027-01-01 | **Last Reviewed:** 2027-01-01

Design decisions behind the `arena/` package, written on 2026-07-23 before the
code existed and condensed on 2027-01-01. For usage see
[docs/guides/ARENA.md](docs/guides/ARENA.md); the answer-evaluation loop
(`arena eval`) has its own
[plan](docs/development/1.4.12-autonomous-eval-loop-plan.md).

Code comments cite the section numbers below ("plan §21"), so keep them stable.
§17–§25 came from a later codebase audit and override §1–§16 where they conflict.

---

## 1. Motivation & Goals

Output quality depends on code, model and the live web, which change independently.
`pytest` checks deterministic units and the health dashboard checks liveness;
neither measures answer quality or supports A/B comparison.

| Goal | State |
|---|---|
| G1 Before/after regression detection between code states | Implemented: `compare`, `compare-sha` |
| G2 Model and config arena | Implemented: `tournament`, `tune`, `judge` |
| G3 Every major capability has a scenario | Implemented: `coverage --gate`; `breach` is skipped with a reason |
| G4 Longitudinal tracking and drift | Partial: storage and attribution code, no command writes snapshots |
| G5 Fine-tuning data export | Partial: library functions, no command |
| G6 Reproducible runs through an immutable manifest | Implemented |

Non-goals: replacing `pytest` or the health dashboard; production scraping.

## 2. Where this fits in the existing codebase

The arena drives production entry points and never duplicates business logic. New
code lives in `arena/`, fixtures in `arena/scenarios/`, results in `data/arena/`.

## 3. High-level architecture

Suite + profile → runner (isolated state) → driver → events and metrics → rules
scoring → atomic run directory → compare, judge, tournament or coverage. The
package map is in [ARENA.md §9](docs/guides/ARENA.md#9-where-things-live-package-map).

## 4. Core data model

Strict Pydantic models in `arena/schema.py` replaced the dataclasses first planned
here. Every stored object carries `schema_version`.

## 5. Metrics — what we measure

Latency, tokens (marked `provider` or `estimated`), hallucination risk, final
confidence, escalation, coverage and tool calls, plus driver-specific values.
Live drivers fill `context_utilisation`; `cost_usd` needs prices in the profile.
Confidence calibration and a variance metric across repeats were not built.

## 6. Functional coverage matrix (G3)

`arena/coverage.py` declares the capabilities; each needs at least one scenario or
a machine-readable skip reason. Phone, domain, social and company OSINT, web search,
page reading, wiki and RAG are covered only by live scenarios. `breach` is skipped.

## 7. Determinism, isolation & fairness

- Fresh cache, memory and session per scenario.
- `pure` and `replay` block the network; an unexpected call is a hard failure.
- Each code state runs from its own git worktree; a dirty working tree is recorded.
- In a model comparison only the profile changes: same scenarios and scorer.

## 8. Storage & indexing

Results are immutable, owner-only and git-ignored, because they can contain personal
data. Deletion rebuilds the index. The layout is in §21.

## 9. Longitudinal / historical mode (G4)

One immutable snapshot per target and date, shown as a timeline by `arena history`.
Drift is attributed by the rules in §20. Not built: a command that writes snapshots,
`domain_history` scenarios, and the "greedy coverage" mode that forces escalation
and all OSINT modules to find missing fields.

## 10. Fine-tuning loop (G5)

Evaluate → export → fine-tune → register as a profile → re-evaluate. The SFT and DPO
exporters exist with redaction and the eligibility contract of §23. Collecting
records from stored runs and registering fine-tunes stay manual.

## 11. Comparison & reporting (G1, G2)

Before/after report with regressions, improvements and unchanged scenarios; model
A/B; tournament with the hard-gate pass rate in its own column. Output is Markdown
or JSON.

## 12. Interfaces

The CLI is the only interface. The planned `/arena/*` REST routes, `arena export`,
`arena report` and a CI workflow were not built.

## 13. Implementation phases

Replaced by the milestones in §24.

## 14. Testing the tester

`tests/arena/` runs without network or model; the `mock` profile makes `arena run`
testable in CI.

## 15. Risks & mitigations

| Risk | Mitigation |
|---|---|
| Model output varies | Temperature 0, paired comparison, `--min-margin`, bootstrap interval |
| Judge bias or drift | Pinned judge model and prompt version; both answer orders; rules gate stays independent |
| Flaky live web | Only deterministic suites gate CI |
| Personal data in results | Owner-only directories, `.gitignore`, redaction before cloud judging and export |
| Cloud cost | Judge cache. `arena/budget.py` implements caps, but no command uses it. |
| Incomparable runs | The comparator refuses mismatched manifests (§21) |

## 16. Resolved design decisions

1. Never gate on one opaque composite score; hard gates and per-metric changes stay
   visible. The planned named score views (`accuracy`, `latency`, `osint_coverage`)
   were not built.
2. The judge is explicit and versioned. Changed in v1.4.12: `arena judge` and
   `arena eval` default to a cloud judge (`claude-cli`); a local judge needs
   `--judge openai-compat`.
3. No Elo: paired differences and win/tie/loss counts are easier to audit.
4. Scheduling is external (cron, systemd, GitHub Actions).

---

## 17. Codebase audit: corrections and missing integration seams

Production capabilities return different shapes, so scenarios declare a **driver**
instead of sending everything through `agent.query()`. Parsing human-formatted
answers back into structure was rejected as unreliable. Consequences:

- `SearchAgent.query()` returns only text; cache, tool and model details come from events.
- `MultiHopReasoningAgent` and `AdaptiveQueryProcessor` already return structured
  metadata, which the drivers use directly.
- Latency is measured per run; the process-wide `PerformanceTracker` is not a source.
- `HallucinationResult.confidence_score` means risk (higher is worse), so the metric
  is named `hallucination_risk`.
- `SanitizationMixin` only masks for logging; exports use `arena/redact.py`.
- PyYAML is only a transitive dependency, so fixtures are JSON.

## 18. Revised package and dependency boundaries

- `core/` never imports `arena/`. Production code only calls `core/telemetry.py`,
  which does nothing outside an arena run.
- Two git SHAs are never imported into one process. The coordinator runs
  `python -m arena run` in a worktree per SHA with the current interpreter and its
  installed dependencies.
- `arena/worker.py` implements a versioned JSON Lines protocol for the same purpose;
  the coordinator does not use it yet.
- Scenarios stay JSON until PyYAML becomes a direct dependency.

## 19. Trace and telemetry contract

Events go to an optional sink held in a `ContextVar`. Each has an id, scenario id,
parent, sequence number, name, start, duration, status, attributes and error type.
Names follow the OpenTelemetry GenAI conventions where practical. Raw prompts, tool
arguments, retrieved text and outputs are never event attributes, because they may
contain personal data. Instrumentation stays narrow: LLM clients, tool registry,
cache, adaptive integration, and the agent's tool and OSINT flows.

## 20. Evidence-first replay and correct drift attribution

"Same model and SHA means every difference is world drift" is wrong: nondeterminism,
provider revisions and transient failures also change output. Acquisition (collect
an evidence snapshot) is therefore separate from reasoning (work on that snapshot).

| Comparison | Conclusion |
|---|---|
| Same evidence, different SHA or model | Behaviour difference |
| Different evidence, same profile | Likely world or acquisition drift, uncertain |
| Both differ | Confounded; never attributed automatically |

Implemented: the snapshot model, its matching key and set hash, the network block and
`arena/drift.py`. **Not implemented:** recording and replay. The rules for it:

- Recording is an explicit command and never happens in pull-request CI.
- Remove authorization headers, cookies, API keys, query secrets and sensitive
  response fields before writing.
- Match on method, canonical URL, safe query parameters and a body digest.
- Store licence, provenance and `recorded_at`.
- Prefer local fakes and fixtures over recorded personal or changing OSINT data.

## 21. Storage, identity and reproducibility contract

One directory per run: `manifest.json`, `results.jsonl`, `events.jsonl`,
`summary.json`, `COMPLETE`.

- Write to a `.partial` directory, sync, add `COMPLETE`, then rename once. Readers
  ignore incomplete directories; `arena doctor` lists them.
- The index is appended under a file lock and can be rebuilt from the runs.
- `run_id` is sortable and is not the comparison identity. That identity has five
  dimensions: code, model, scenarios, scorer, evidence. Exactly one may vary; others
  need `--allow-mismatch`.
- `config_hash` covers behaviour-relevant values. Secrets become a presence marker
  and are neither stored nor hashed.
- Host metadata contains no user names, home paths, environment dumps or GPU serials.
- Directories are `0700`, files `0600`.

Not in the manifest, although planned: hashes of the lockfile and of the tool set.

## 22. Scoring, judge calibration and regression gates

Order of metrics: hard gates, deterministic task metrics, model-based metrics,
operational metrics. A hard failure is never hidden in a mean. Missing and failed
results count as failures.

Judge rules:

- Comparisons use pairwise grading, blind, in both orders; disagreement is reported
  and ties are allowed. Pointwise grading returns structured JSON.
- Invalid judge output is retried once, then marked failed.
- The judge must not verify facts it was not given.
- An uncalibrated judge must not be a CI gate. `arena judge-calibrate` measures the
  agreement with labelled answers; `--gate` warns without a passed calibration.

The unit of comparison is the paired scenario, not a global mean. Planned but not
enforced: at least three repeats in scheduled runs, latency gates on controlled
runners, and thresholds versioned beside the suite.

## 23. Security, privacy and fine-tuning eligibility

Arena inputs are untrusted and outputs may be sensitive.

- Checked-in cases use synthetic identities, reserved domains, public test addresses
  and local fixtures.
- Plugin scenarios use a temporary directory with known plugins only.
- A future HTML or spreadsheet report must escape HTML and formula prefixes.

Not implemented: target allowlist and operator confirmation for live runs, a minimal
worker environment and a read-only worktree. `timeout_s` limits each scenario, and
`compare-sha` limits a run to 600 s.

A record may be exported for training only if all of these hold, even with
`force=True`: licence permits it; consent is recorded; redaction passed; no prompt
secrets; deduplicated; train and evaluation targets separated; approved; lineage
present. Evaluation cases are excluded by default to avoid benchmark contamination.
Preference pairs should be reviewed by a person before release.

## 24. Revised delivery plan and acceptance tests

| Milestone | State | Still open |
|---|---|---|
| A Deterministic slice | Done | — |
| B Instrumentation and profiles | Done | — |
| C Replayable before/after gate | Partial | Evidence recording and replay (§20) |
| D Capability coverage | Done | `breach` scenario |
| E Calibrated model arena | Partial | Labelled calibration set; budgets in the CLI |
| F History and dataset export | Partial | Command that writes snapshots; `domain_history` scenarios; export command |

Also open: a pull-request workflow that runs the arena suites
and the worker isolation of §23.

Deferred without a date: REST API, dashboard tab, HTML charts, Elo, automatic
registration of fine-tunes. If an API is added, `POST /arena/jobs` must start a
bounded background job and return `202` with a job id, `GET /arena/jobs/{id}` reports
progress, and only admins can cancel. A tournament must never block a FastAPI worker.

## 25. Initial file-by-file change map

Done; the current map is in
[ARENA.md §9](docs/guides/ARENA.md#9-where-things-live-package-map).

## 26. Research basis

References used in 2026-07:

- LangSmith: [evaluation](https://docs.langchain.com/langsmith/evaluation),
  [repetitions](https://docs.langchain.com/langsmith/repetition),
  [experiment comparison](https://docs.langchain.com/langsmith/compare-experiment-results)
- [OpenTelemetry GenAI attributes](https://opentelemetry.io/docs/specs/semconv/registry/attributes/gen-ai/)
- [pytest monkeypatch](https://docs.pytest.org/en/stable/how-to/monkeypatch.html) and
  [VCR.py](https://vcrpy.readthedocs.io/en/latest/) for isolation and replay
- OpenAI: [model evaluation](https://developers.openai.com/api/docs/guides/latest-model),
  [GDPval grading](https://evals.openai.com/gdpval/grading) (expert pairwise preference
  is the reference standard; automated judging is an approximation)
