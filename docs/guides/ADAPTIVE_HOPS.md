# Adaptive Agent Hopping System

> **Status:** Current | **Version:** v1.4.12 | **Last Updated:** 2027-01-01 | **Last Reviewed:** 2027-01-01

**Navigation:**
[Home](../../README.md) | [Docs](../README.md) | [Adaptive Hops Quickstart](../getting-started/ADAPTIVE_HOPS_QUICKSTART.md) | [API Usage](API_USAGE.md)

---

## Overview

The Adaptive Agent Hopping System chooses the agent for each query based on query complexity and system load. It is always active in the interactive CLI (`main.py`, unless started with `--no-web`) and available in the REST API as `POST /query-adaptive`.

| Complexity | Typical query | Agent | Tools | `max_hops` |
|------------|---------------|-------|-------|------------|
| **LOW** | "What is the capital of France?" | `SearchAgent` | No | 0 |
| **MID** | "Latest news about AI" | `SearchAgent` | Yes | 1 |
| **HIGH** | "Compare X and Y, then analyze trends" | `MultiHopReasoningAgent` | Yes | 5 |

---

## Complexity Detection

1. **LLM classification:** The configured model answers LOW, MID or HIGH (temperature 0). An answer without a recognizable level counts as MID.
2. **Heuristic fallback** if the LLM call fails:
   - HIGH for more than 150 characters, a multi-part word (`and`, `also`, `additionally`, `compare`, `versus`, `vs`) or a sequence word (`after`, `before`, `then`, `first`, `next`, `finally`, `steps`)
   - MID for more than 50 characters, otherwise LOW
3. **Search-intent floor:** Queries that ask for a lookup, current information or sources (English and German, for example `search`, `latest`, `suche`, `aktuell`) are raised from LOW to MID so that the web search is not skipped.
4. **Local-documents cap:** Questions about your own documents ("my documents", "meine Dokumente") are lowered from HIGH to MID and never escalate to multi-hop, because that agent searches the web instead of the local index.

Keywords match whole words only, so `and` does not match inside "Finland".

### Queries That Skip Classification

| Query | Handling |
|-------|----------|
| Result references (`source 2`), local documents | `SearchAgent` with tools, no escalation |
| `<` follow-ups, memory requests | `SearchAgent` without tools, no escalation |
| OSINT operators and company lookups | `SearchAgent` with tools |
| Detected prompt injection or private-person lookup, or `use_tools: false` | LOW, no escalation |

`POST /query-adaptive` follows the same rules, except for memory commands, which are CLI only.

---

## Confidence Escalation

If the `SearchAgent` answer scores below `confidence_low` (0.5), the query is retried one level higher: LOW → MID, or MID → HIGH. A query gets **at most two attempts**, so there is one escalation step per query.

The score is estimated from the wording and length of the answer: failed generations, very short answers and answers that open with error words score below 0.5. `confidence_medium` and `confidence_high` exist in `AdaptiveConfig` but do not influence routing.

There is no escalation when:

- `enable_escalation` is `false` or the query already runs on `MultiHopReasoningAgent`
- the answer failed or was refused
- resource limits would result in the same strategy again

If multi-hop produces no usable answer, `metadata.fallback` shows what happened:

- `multihop_empty`: the `SearchAgent` generated a new answer
- `multihop_reused`: the earlier `SearchAgent` answer was restored

---

## Resource-Based Degradation

When CPU usage exceeds 80 % or memory usage exceeds 85 %, HIGH is downgraded to MID (`SearchAgent` with tools). If `fallback_on_resource_constraint` is `False`, the query stays HIGH but is limited to `degraded_mode_max_hops` (2). Without a system monitor, this check is skipped.

---

## Architecture

```
CLI (main.py) / API (api/routers/query.py)
  └─ AdaptiveQueryProcessor   core/adaptive_integration.py   runs agents, escalates
       ├─ AdaptiveHopManager  core/adaptive_hops.py          classifies, picks the strategy
       │    └─ SystemMonitor                                 CPU and memory (optional)
       ├─ SearchAgent
       └─ MultiHopReasoningAgent
```

`core.bootstrap.build_adaptive_system()` builds the system for both the CLI and the API. In the API, calls are serialized around the shared agent and use the caller's own session.

### `AdaptiveHopManager`

```python
AdaptiveHopManager(llm, config=None, system_monitor=None, performance_tracker=None)

analyze_query_complexity(query) -> tuple[ComplexityLevel, dict]
check_resource_constraints() -> dict
decide_agent_strategy(query, force_complexity=None) -> dict
should_escalate(current_strategy, confidence=None, attempt_count=1) -> tuple[bool, dict | None]
get_stats() -> dict
```

`decide_agent_strategy` returns `complexity`, `complexity_metadata`, `resource_status`, `agent_type`, `use_multihop`, `use_tools`, `max_hops`, `confidence_threshold`, `reasoning` and, after a downgrade, `degraded: true`.

### `AdaptiveQueryProcessor`

```python
AdaptiveQueryProcessor(agent, multihop_agent, adaptive_manager, max_escalation_attempts=2)

process_query(query, force_complexity=None, enable_escalation=True, *, use_tools=True) -> dict
get_stats() -> dict
```

Here `force_complexity` is a string (`"low"`, `"mid"`, `"high"`), while `AdaptiveHopManager` expects a `ComplexityLevel`.

---

## REST API

`POST /query-adaptive` accepts:

| Field | Default | Description |
|-------|---------|-------------|
| `query` | required | Up to 5000 characters |
| `force_complexity` | `null` | `"low"`, `"mid"` or `"high"`; replaces the classification |
| `enable_escalation` | `true` | Retry one level higher on low confidence |
| `use_tools` | `true` | `false` disables tools and multi-hop |

```bash
curl -X POST "http://localhost:8000/query-adaptive" \
  -H "X-API-Key: $CRAWLLAMA_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"query": "Compare AI in healthcare vs manufacturing, then analyze growth"}'
```

Example response:

```json
{
  "answer": "...",
  "confidence": 0.85,
  "strategy": {
    "complexity": "high",
    "agent_type": "MultiHopReasoningAgent",
    "use_multihop": true,
    "use_tools": true,
    "max_hops": 5,
    "reasoning": ["High complexity: MultiHop with 5 hops"]
  },
  "metadata": {
    "complexity_analysis": {
      "query_length": 62,
      "factors": ["length: medium", "multi_part: yes", "temporal: yes"],
      "llm_classification": "HIGH"
    },
    "resource_status": {"constrained": false, "cpu_percent": 25.3, "memory_percent": 45.2},
    "attempts": 1,
    "escalation_history": [],
    "elapsed_time": 15.3
  },
  "steps": 4,
  "search_queries": ["..."],
  "reasoning_path": ["..."]
}
```

`steps`, `search_queries` and `reasoning_path` are `null` unless multi-hop answered. Each `escalation_history` entry contains `attempt`, `from_agent`, `to_agent`, `reason` and `confidence`.

`force_complexity` sets only the starting level. Add `"enable_escalation": false` to prevent a retry on a higher level.

---

## Configuration

The thresholds are Python settings in `AdaptiveConfig` and have no keys in `config.json`:

| Field | Default |
|-------|---------|
| `enable_resource_monitoring` | `True` |
| `enable_confidence_escalation` | `True` |
| `cpu_threshold_high` / `memory_threshold_high` | `80.0` / `85.0` (percent) |
| `confidence_low` / `confidence_medium` / `confidence_high` | `0.5` / `0.7` / `0.85` |
| `max_hops_low` / `max_hops_mid` / `max_hops_high` | `0` / `1` / `5` |
| `fallback_on_resource_constraint` | `True` |
| `degraded_mode_max_hops` | `2` |

`initialize_adaptive_system()` always uses these defaults (and turns resource monitoring off when no monitor is passed). For other values, build the objects yourself:

```python
from core.adaptive_hops import AdaptiveConfig, AdaptiveHopManager
from core.adaptive_integration import AdaptiveQueryProcessor

manager = AdaptiveHopManager(
    llm=agent.llm,
    config=AdaptiveConfig(max_hops_high=3, cpu_threshold_high=70.0, confidence_low=0.6),
    system_monitor=system_monitor,
)
processor = AdaptiveQueryProcessor(agent, multihop_agent, manager)
```

Set `ui.show_adaptive_report` in `config.json` to show or hide the Adaptive Intelligence Report in the CLI.

---

## Monitoring and Testing

- `AdaptiveQueryProcessor.get_stats()` returns the active configuration, current CPU/memory usage and agent availability. `GET /stats` does not include these values.
- Complexity, strategy, escalations and timing are written to the application log at `INFO` level.
- Unit and integration tests: `uv run pytest tests/unit/test_adaptive_hops.py tests/integration/test_adaptive_integration.py`
- A/B evaluation and regression gates for routing: [Model Arena](ARENA.md)

---

## Troubleshooting

| Problem | What to check |
|---------|---------------|
| `503 Service Unavailable` from `/query-adaptive` | The adaptive system failed to initialize. Check the startup log and whether the LLM is available |
| Too many queries are HIGH | `metadata.complexity_analysis` shows the LLM decision, or `"fallback": "heuristic"` if the LLM call failed. Use `force_complexity` for testing |
| No escalation | Check `enable_escalation`, the confidence value and the exceptions under [Confidence Escalation](#confidence-escalation) |
| HIGH queries run as MID | Check `metadata.resource_status` and the local-documents cap |

Ideas that are not implemented: ML-based complexity detection, latency-based agent selection and user-specific routing.
