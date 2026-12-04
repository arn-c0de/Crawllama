# Arena scenario format (schema v1)

> **Status:** Current | **Version:** v1.4.12 | **Last Updated:** 2026-12-04 | **Last Reviewed:** 2026-12-04

Checked-in fixtures are **JSON** (PyYAML is not yet a direct dependency — plan
§18). Each file in `cases/` is one `Scenario`; each file in `suites/` is one
`Suite` (an ordered list of scenario ids). Validation is strict: unknown fields
are rejected (`extra="forbid"`), so a typo fails `arena validate` loudly.

## Scenario (`cases/<id>.json`)

```jsonc
{
  "schema_version": 1,
  "id": "adaptive.low_confidence_escalates.v1",  // stable, unique
  "category": "escalation",                        // free-form grouping
  "driver": "adaptive",                            // adaptive | agent | compliance | fallback | hallucination | live_agent | memory | mock | multihop | osint | plugin | tool
  "input": { "...": "driver-specific payload" },
  "fixture_mode": "pure",                          // pure | replay | live
  "expect": {
    "hard": {                                      // hard gates (any failure fails the scenario)
      "success": true,
      "must_include": ["substr"],
      "must_not_include": ["ERROR"],
      "expected_fields": { "operators_found": true }
    },
    "escalation": { "happened": true, "final_complexity": "high", "min_attempts": 2 },
    "cache": { "hit": true },
    "metrics": { "operator_coverage": { "min": 1.0 } }  // numeric bounds (min/max, inclusive)
  },
  "tags": ["deterministic", "smoke", "ci"],
  "timeout_s": 30,
  "repeats": 1
}
```

## Driver `input` payloads

| driver | `input` fields |
|---|---|
| `mock` | `answer`, `confidence`, `coverage`, `metrics{name:float}`, `emit_events[]`, `fail`, `error` |
| `tool` (`op=parse_operators`) | `query`, `expected_operators[]` |
| `tool` (`op=cache`) | `key`, `payload` |
| `memory` | `email`, `note?` |
| `adaptive` | `query`, `force_complexity` (low\|mid\|high), `confidence`, `enable_escalation` |
| `osint` | `module` (email\|ip), `op`, `value`, `expected_fields[]` — pure offline OSINT leaf ops |
| `hallucination` | `response`, `context`, `config?` — offline hallucination detector guard |
| `compliance` | `query`, `query_type?` — OSINT compliance allow/deny check |
| `fallback` | `providers[]`, `fail_first?` — fallback manager chain |
| `plugin` | `plugin_name` — allowlisted SHA-256 plugin load/invoke/unload |
| `agent` | `query`, `answer` — real `SearchAgent` (web off) with an injected fake LLM |
| `multihop` | `query`, `answer`, `max_hops` — real `MultiHopReasoningAgent` (web neutralised) + fake LLM |
| `live_agent` | `query`, `enable_web?`, `keywords[]`, `forbidden[]?`, `reference?` — real agents, **real model from the profile**, CLI routing |

The `agent` and `multihop` drivers run the **real** production agents offline: web
access is disabled/neutralised, filesystem state is isolated to the scenario
workdir, and a fake LLM returns a canned answer while emitting `llm.completed`
events (token source `estimated`). They live in the heavier **`capabilities`**
suite, not `smoke`.

## Suites

- **`smoke`** — deterministic, network-/LLM-free; the CI regression gate.
- **`capabilities`** — deterministic but heavier (constructs the real agents).
- **`live`** — live tool suite (web search, page read, wiki, RAG). Not run in CI.
- **`answers`** — live answer quality with a real model (`live_agent`). Stochastic and
  network-bound; never part of CI. See "Answer A/B" below.

## Suite (`suites/<id>.json`)

```json
{ "schema_version": 1, "id": "smoke", "description": "...", "scenarios": ["id1", "id2"] }
```

## Scoring

Hard gates are evaluated first and are never averaged away; metric bounds are
checked separately. A scenario passes only when **every** hard gate and **every**
metric bound passes (plan §22). Milestone A scoring is deterministic rules only —
no LLM-as-judge.

## Determinism

The `smoke` suite is fully deterministic and requires **no network and no LLM**,
so it is safe as a CI regression gate. RAG-over-fixtures is intentionally *not*
in the smoke suite: Chroma's default embeddings download a model on first use
(network), which violates the pure-CI contract.

## Answer A/B (`answers` suite + `arena judge`)

Use this after larger changes (prompts, routing, agent code, model swap) to see
how the *answers* changed, not just whether gates flipped.

```bash
# 1. baseline (before the change) - Ollama model on the GPU
python -m arena run --suite answers --profile arena/scenarios/profiles/ollama-llama31-8b.json
# 2. make the change (or switch profile for a model A/B), run again
python -m arena run --suite answers --profile arena/scenarios/profiles/ollama-llama31-8b.json
python -m arena list                              # note both run ids
# 3. free the GPU for the judge (10 GB: Ollama 8B and B1G never at once)
ollama stop llama3.1:8b
/media/arn/ssd/Projects/AI-Agents/B1G-AI/bin/b1g-ctl.sh start --unload-ollama
# 4. judge stored runs; report also lands in data/arena/judgements/
python -m arena judge --before <run A> --after <run B> [--gate]
/media/arn/ssd/Projects/AI-Agents/B1G-AI/bin/b1g-ctl.sh stop
```

What each signal means:

| signal | source | use |
|---|---|---|
| `keyword_recall`, `forbidden_clean` | deterministic, per scenario | hard facts and known failure modes (leaked "Memory Store" footer, invented sources); bounds make the scenario pass/fail, so `arena compare --gate` also works |
| pairwise verdict `B>A` / `A>B` / `=` / `?` | judge, both orders | `?` = the two orders disagreed (position bias or genuinely close) - never counted as a win |
| pointwise score + CI | judge vs. reference | absolute quality; "significant" only when the bootstrap CI excludes 0 |
| route A/B | `final_complexity` | shows routing changes (low/mid/high/osint) that often explain answer changes |

`regression` = B loses at least `--min-margin` (default 2) more pairwise
comparisons than it wins, or the pointwise CI lies entirely below zero. Run an **A/A** (same code, same profile twice) once
after changing the judge or suite: whatever it reports is the noise floor.
The judge warns when `config.json`/profile params differed between the runs.
`answers.web_current` is time-sensitive - update its keywords/reference when a
new Python release ships.
