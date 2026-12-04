# Adaptive Hops – Quick Start Guide

> **Status:** Current | **Version:** v1.4.12 | **Last Updated:** 2026-12-04 | **Last Reviewed:** 2026-12-04

---

**Navigation:**
[Home](../../README.md) | [Docs](../README.md) | [Adaptive Hops Guide](../guides/ADAPTIVE_HOPS.md) | [API Usage](../guides/API_USAGE.md)

---

## What is Adaptive Hops?

An **intelligent routing system** that **automatically selects the optimal agent** for every query:

- **LOW Complexity** → `SearchAgent` (no tools, fast; explicit search-intent queries are floored to at least `MID`)
- **MID Complexity** → `SearchAgent` with web tools (`max_hops_mid = 1`)
- **HIGH Complexity** → `MultiHopReasoningAgent` (`max_hops_high = 5`, reduced to `2` under high resource load)

Adaptive Hops is **built in and enabled by default** in both the CLI (`main.py`) and the REST API (`POST /query-adaptive`).

---

## Project Files

```
core/
├── adaptive_hops.py             # Complexity analysis & strategy selection (AdaptiveConfig, AdaptiveHopManager)
└── adaptive_integration.py      # Execution & escalation layer (AdaptiveQueryProcessor, initialize_adaptive_system)
api/
├── startup.py                   # Initializes adaptive system on API startup
├── models.py                    # AdaptiveQueryRequest / AdaptiveQueryResponse schemas
└── routers/query.py             # POST /query-adaptive endpoint
tests/
├── unit/test_adaptive_hops.py               # Unit tests
└── integration/test_adaptive_integration.py # Integration tests
docs/guides/ADAPTIVE_HOPS.md                 # Full documentation
```

---

## Quick Start

### Option 1: Interactive CLI (Always On)

Start CrawlLama — every non-OSINT query is routed through the Adaptive System automatically:

```bash
./run.sh          # Windows: run.bat
```

To toggle the Adaptive Intelligence Report in the CLI output, set `ui.show_adaptive_report` in `config.json`.

### Option 2: REST API (`/query-adaptive`)

1. Start the FastAPI server:
   ```bash
   ./run_api.sh   # Windows: run_api.bat
   ```
2. Send an adaptive query:
   ```bash
   curl -X POST "http://localhost:8000/query-adaptive" \
     -H "X-API-Key: your-api-key" \
     -H "Content-Type: application/json" \
     -d '{
       "query": "Compare AI in healthcare vs manufacturing",
       "enable_escalation": true
     }'
   ```
3. Example response (`AdaptiveQueryResponse`):
   ```json
   {
     "answer": "...",
     "confidence": 0.85,
     "strategy": {
       "complexity": "high",
       "agent_type": "MultiHopReasoningAgent",
       "max_hops": 5,
       "reasoning": ["High complexity: MultiHop with 5 hops"]
     },
     "metadata": {
       "attempts": 1,
       "elapsed_time": 12.5,
       "escalation_history": []
     },
     "steps": 3,
     "search_queries": ["..."],
     "reasoning_path": ["..."]
   }
   ```

### Option 3: Run the Adaptive Tests

```bash
uv run pytest tests/unit/test_adaptive_hops.py tests/integration/test_adaptive_integration.py
```

---

## Usage Examples

### Simple Query (LOW)
```bash
curl -X POST "http://localhost:8000/query-adaptive" \
  -H "X-API-Key: your-api-key" \
  -H "Content-Type: application/json" \
  -d '{"query": "What is Python?"}'
# → SearchAgent, no tools
```

### Web Search Query (MID)
```bash
curl -X POST "http://localhost:8000/query-adaptive" \
  -H "X-API-Key: your-api-key" \
  -H "Content-Type: application/json" \
  -d '{"query": "Latest AI news 2026"}'
# → SearchAgent + web tools
```

### Complex Query (HIGH)
```bash
curl -X POST "http://localhost:8000/query-adaptive" \
  -H "X-API-Key: your-api-key" \
  -H "Content-Type: application/json" \
  -d '{"query": "Compare X and Y, analyze trends, recommend best option"}'
# → MultiHopReasoningAgent, up to 5 hops
```

### Force Complexity
```bash
curl -X POST "http://localhost:8000/query-adaptive" \
  -H "X-API-Key: your-api-key" \
  -H "Content-Type: application/json" \
  -d '{"query": "Simple question", "force_complexity": "high"}'
# → Forces MultiHopReasoningAgent (valid values: "low", "mid", "high")
```

---

## How It Works

```
Query → Complexity Analysis → Strategy Decision → Agent Execution
         │                     │
         ├─ LLM Classification ├─ Resource Check (CPU / Memory)
         ├─ Length Heuristic   ├─ Agent Selection
         ├─ Keyword Detection  └─ Hop / Tool Configuration
         └─ Search-Intent Floor
               ↓ (if confidence < 0.5)
         Escalation Loop: LOW → MID → HIGH (max 2 escalations)
```

---

## Features

- **Automatic Complexity Detection:** Deterministic LLM classification (`temperature=0`) combined with length heuristics, whole-word keyword detection, and an explicit search-intent floor (EN + DE)
- **Confidence-Based Escalation:** Auto-upgrades `LOW → MID → HIGH` when answer confidence falls below `confidence_low` (`0.5`), up to 2 escalation attempts
- **Resource-Based Degradation:** Reduces hops (`degraded_mode_max_hops = 2`) or downgrades complexity when CPU (`> 80%`) or memory (`> 85%`) is constrained
- **Flexible Configuration:** All thresholds customizable via `AdaptiveConfig`
- **Detailed Metrics:** Returns `strategy` and `metadata` (attempts, elapsed time, escalation history)

---

## Customize Configuration (Python API)

```python
from core.adaptive_hops import AdaptiveConfig
from core.adaptive_integration import initialize_adaptive_system

custom_config = AdaptiveConfig(
    max_hops_high=3,                  # Reduce high-complexity hops
    cpu_threshold_high=70.0,          # Stricter CPU limit (%)
    confidence_low=0.6,               # Higher escalation threshold
    enable_resource_monitoring=False, # Disable resource monitoring
)

adaptive_manager, adaptive_processor = initialize_adaptive_system(
    llm=agent.llm,
    agent=agent,
    multihop_agent=multihop_agent,
    config=custom_config,
)
```

---

## Benefits

| Feature | Before | With Adaptive Hops |
|---------|--------|--------------------|
| Agent Selection | Manual (`use_multihop=true/false`) | **Automatic** based on complexity |
| Performance | Fixed strategy | **Optimized per query** |
| Resources | No adaptation | **Dynamic degradation** |
| Confidence | Not monitored | **Auto-escalation** |
| Transparency | Black box | **Full strategy + metadata** |

---

## Next Steps

- **Full Documentation:** [`docs/guides/ADAPTIVE_HOPS.md`](../guides/ADAPTIVE_HOPS.md)
- **API Reference:** [`docs/guides/API_USAGE.md`](../guides/API_USAGE.md)
- **Tests:** `tests/unit/test_adaptive_hops.py`, `tests/integration/test_adaptive_integration.py`
