# LangGraph Multi-Hop Reasoning Guide

> **Status:** Current | **Version:** v1.4.12 | **Last Updated:** 2027-01-01 | **Last Reviewed:** 2027-01-01

---

**Navigation:** [Home](../../README.md) | [Docs](../README.md) | [Adaptive Hops](ADAPTIVE_HOPS.md) | [API](API_USAGE.md) | [Plugins](PLUGIN_TUTORIAL.md)

---

## Overview

`MultiHopReasoningAgent` (`core/langgraph_agent.py`) answers complex questions with several searches. It suits comparisons, pros and cons, and research with several aspects. Simple facts, definitions and yes/no questions are faster with the standard agent.

## Reasoning Graph

```
Router -> Initial Search -> Analyze -> Synthesize -> Critique -> END

Analyze   -> Follow-Up    information is missing and hops are left
Follow-Up -> Analyze      new evidence found
Follow-Up -> Synthesize   no new evidence, no answer yet
Follow-Up -> END          no new evidence, keep the existing answer
Critique  -> Follow-Up    answer needs improvement and hops are left
```

| Node | Function |
|------|----------|
| Router | Resets the step counter. It makes no LLM call and always continues with the search |
| Initial Search | Searches the web with the original question and, if plugin tools are loaded, asks the LLM once whether one of them fits |
| Analyze | The LLM judges whether the information is complete and returns a confidence score |
| Follow-Up | The LLM writes a search query for the missing information. If it brings no new evidence, searching stops |
| Synthesize | Writes the answer from all collected sources |
| Critique (optional) | Scores the answer. The graph searches again only if the answer is incomplete, its score is below `confidence_threshold` and hops are left |

The run counts the initial search and every successful follow-up as a step. Without any initial search result or plugin output the agent reports a failure instead of answering from nothing. Scores are accepted in common formats (`85`, `85%`, `85/100`, `8.5/10`).

## Usage

### CLI

There is no multi-hop flag. In interactive and direct mode the [Adaptive System](ADAPTIVE_HOPS.md) routes high-complexity queries to this agent. `--no-web` disables multi-hop routing.

### API

```bash
curl -X POST http://localhost:8000/query \
  -H "X-API-Key: your-key" \
  -H "Origin: http://localhost:8000" \
  -H "Content-Type: application/json" \
  -d '{"query": "Compare Python and JavaScript", "use_multihop": true, "max_hops": 3}'
```

`POST /query-adaptive` (optionally with `"force_complexity": "high"`) leaves routing and escalation to the Adaptive System.

### Python

```python
import json

from core.langgraph_agent import MultiHopReasoningAgent

with open("config.json", encoding="utf-8") as f:
    config = json.load(f)

agent = MultiHopReasoningAgent(
    config=config,
    max_hops=3,
    confidence_threshold=0.7,
    enable_critique=True,
)

result = agent.query("Compare Python and JavaScript for web development")
print(result["answer"])
print(result["confidence"], result["steps"], result["search_queries"])
for entry in result["reasoning_path"]:
    print(entry)
```

`query()` also accepts `max_hops` for a single call. A failed run returns `"error": True`, a refused query `"refused": True`.

## Configuration

The agent uses the shared `llm`, `search` and `rag` sections of `config.json`. There is no separate multi-hop section.

| Parameter | Default | Effect |
|-----------|---------|--------|
| `max_hops` | `3` | Maximum steps: 1-5 in the API, up to 10 in Python. More hops are more thorough and slower |
| `confidence_threshold` | `0.7` | Minimum critique score. Higher values cause more follow-up searches; no effect without critique |
| `enable_critique` | `True` | Adds one LLM call per answer and allows improvement rounds |

The CLI and API create the agent with these defaults (`create_multihop_agent`).

## Troubleshooting

| Problem | Solution |
|---------|----------|
| Too many hops or long response times | Reduce `max_hops`, lower `confidence_threshold` or set `enable_critique=False` |
| Poor answers | Increase `max_hops`, raise `confidence_threshold`, keep the critique enabled or use a larger model |
| Hop limit reached (`steps` equals `max_hops`) | The answer may be incomplete; raise `max_hops` or ask a more specific question |

## Extending the Graph

Add a method that takes and returns `ReasoningState`, register it in `_build_graph()` with `workflow.add_node()` and connect it with `workflow.add_edge()`. New state fields belong in `ReasoningState` and in the initial state in `query()`. Nodes append to the state lists in place and return the full state; do not add reducers such as `operator.add`, which would duplicate entries.

See the [LangGraph documentation](https://langchain-ai.github.io/langgraph/).
