# LangGraph Multi-Hop Reasoning Guide

> **Status:** Current | **Version:** v1.4.12 | **Last Updated:** 2026-12-04 | **Last Reviewed:** 2026-12-04

---

**Navigation:** [Home](../../README.md) | [Docs](../README.md) | [Quickstart](../getting-started/QUICKSTART.md) | [Plugins](PLUGIN_TUTORIAL.md) | [OSINT](../osint/OSINT_USAGE.md)

---

## Overview

CrawlLama uses LangGraph for complex, multi-stage reasoning processes. This guide explains how the multi-hop reasoning system works and how to use it.

## Architecture

### Reasoning Graph

The multi-hop agent uses a StateGraph with the following nodes:

```
┌─────────┐
│ Router │──┐
└─────────┘ │
 ▼
 ┌──────────────┐
 │Initial Search│
 └──────────────┘
 │
 ▼
 ┌─────────┐
 │ Analyze │◄──┐
 └─────────┘ │
 │ │
 ┌────┴────┐ │
 │ │ │
 Needs Ready │
 more? │ │
 │ │ │
 ▼ ▼ │
 ┌────────┐ ┌──────────┐
 │Follow-Up│ │Synthesize│
 └────────┘ └──────────┘
 │ │
 └──────────────┘
 │
 ▼
 ┌─────────┐
 │Critique │
 └─────────┘
 │
 ┌───┴───┐
 │ │
 Good Improve
 │ │
 ▼ │
 END └──► (back to Follow-Up)
```

## Node Descriptions

### 1. Router Node
**Purpose:** Classifies query complexity

**Logic:**
- Analyzes the input query
- Classifies as SIMPLE or COMPLEX
- SIMPLE → direct answer possible
- COMPLEX → requires multiple steps

**Examples:**
- SIMPLE: "What is Python?"
- COMPLEX: "Compare Python and JavaScript for web development"

### 2. Initial Search Node
**Purpose:** First information search

**Process:**
1. Performs web search with original query
2. Collects initial information
3. Stores results in context

### 3. Analyze Node
**Purpose:** Evaluation of collected information

**Checks:**
1. Is information complete?
2. What information is missing?
3. Confidence score (0-100%)

**Decision:**
```python
if complete and confidence >= threshold:
 → Synthesize
else if steps < max_hops:
 → Follow-Up
else:
 → Synthesize (with available info)
```

### 4. Follow-Up Node
**Purpose:** Targeted follow-up searches

**Process:**
1. LLM generates specific follow-up query
2. Performs additional search
3. Enriches context
4. Back to Analyze

**Example:**
- Original: "Compare Python and JavaScript"
- Follow-Up 1: "Python performance benchmarks"
- Follow-Up 2: "JavaScript modern features"

### 5. Synthesize Node
**Purpose:** Final answer generation

**Process:**
1. Combines all context information
2. Structures comprehensive answer
3. Cites sources
4. Generates coherent output

### 6. Critique Node (Optional)
**Purpose:** Self-critique of generated answer

**Evaluation:**
- Completeness
- Correctness
- Quality score

**Decision:**
```python
if quality >= threshold:
 → END
else if steps < max_hops:
 → Follow-Up (for improvement)
else:
 → END
```

## Usage

### Basic Usage

```python
from core.langgraph_agent import MultiHopReasoningAgent
import json

# Load config
config = json.load(open("config.json"))

# Initialize agent
agent = MultiHopReasoningAgent(
 config=config,
 max_hops=3, # Max reasoning steps
 confidence_threshold=0.7, # Min confidence to stop
 enable_critique=True # Enable self-critique
)

# Query
result = agent.query("Compare Python and JavaScript for web development")

# Result structure
print(result["answer"]) # Final answer
print(result["confidence"]) # Confidence score
print(result["steps"]) # Number of hops taken
print(result["search_queries"]) # Queries performed
print(result["reasoning_path"]) # Step-by-step reasoning
```

### Via CLI

```bash
# There is no dedicated multi-hop CLI flag. In interactive and direct CLI modes
# (`./run.sh` or `uv run python main.py`), the Adaptive System automatically
# routes HIGH-complexity queries through MultiHopReasoningAgent.
./run.sh
```

### Via API

```bash
curl -X POST http://localhost:8000/query \
  -H "X-API-Key: your-key" \
  -H "Content-Type: application/json" \
  -d '{
    "query": "Compare Python and JavaScript",
    "use_multihop": true,
    "max_hops": 3
  }'
```
You can also call `POST /query-adaptive` (optionally with `"force_complexity": "high"`) to let the Adaptive Hopping System manage routing and escalation automatically.

## Configuration

The LLM used for multi-hop reasoning is configured in the shared `llm` section of `config.json`:

```json
{
  "llm": {
    "provider": "ollama",
    "model": "qwen3:8b",
    "temperature": 0.7,
    "max_tokens": 2048
  }
}
```

Multi-hop reasoning itself is controlled **per request** (or automatically by the Adaptive Hopping System), not via a `config.json` section.
Enable it and bound the number of reasoning steps with the `use_multihop` and `max_hops`
fields on the `/query` request body (see the example above). Confidence and quality scores returned by the LLM are parsed across common formats (`85`, `85/100`, `8.5/10`).

### Parameter Tuning

**max_hops** (API request body: validated 1-5, default 3; the Python constructor accepts up to 10):
- Low (1-2): Faster, less thorough
- Medium (3-4): Balanced
- High (5+): Very thorough, slower

## Best Practices

### 1. When to Use Multi-Hop?

 **Suitable for:**
- Comparison questions
- Multi-aspect analyses
- Research-intensive questions
- "Pros and cons" questions

 **Not suitable for:**
- Simple fact questions
- Definitions
- Yes/no questions

### 2. Performance Optimization

```python
# For fast answers
agent = MultiHopReasoningAgent(
 config=config,
 max_hops=2,
 confidence_threshold=0.6,
 enable_critique=False
)

# For maximum quality
agent = MultiHopReasoningAgent(
 config=config,
 max_hops=5,
 confidence_threshold=0.8,
 enable_critique=True
)
```

### 3. Monitoring

```python
result = agent.query("Your question")

# Log reasoning path
for i, step in enumerate(result["reasoning_path"], 1):
 print(f"Step {i}: {step}")

# Check if enough information was gathered
if result["steps"] == max_hops:
 print("Warning: Reached max hops, might need more information")
```

## Examples

### Example 1: Technology Comparison

```python
query = "Compare React and Vue.js for building SPAs"

result = agent.query(query)

# Reasoning path:
# 1. Router: Complex query detected
# 2. Initial search: "React vs Vue.js SPA"
# 3. Analyze: Need more details on performance
# 4. Follow-up: "React performance benchmarks"
# 5. Follow-up: "Vue.js modern features"
# 6. Synthesize: Comprehensive comparison
# 7. Critique: Quality check passed
```

### Example 2: Pros/Cons Analysis

```python
query = "What are the pros and cons of electric vehicles?"

result = agent.query(query)

# Expected hops: 2-3
# - Initial: General EV info
# - Follow-up 1: EV advantages
# - Follow-up 2: EV disadvantages
# - Synthesize: Balanced overview
```

## Troubleshooting

### Problem: Too Many Hops

**Solution:**
- Increase `confidence_threshold`
- Reduce `max_hops`
- Improve initial query formulation

### Problem: Poor Answer Quality

**Solution:**
- Enable `enable_critique`
- Increase `max_hops`
- Lower `confidence_threshold`
- Use larger LLM model

### Problem: Long Response Times

**Solution:**
- Reduce `max_hops`
- Disable `enable_critique`
- Use caching
- Enable parallel searches

## Advanced Features

### Adding Custom Nodes

```python
# In langgraph_agent.py

def _custom_node(self, state: ReasoningState) -> ReasoningState:
 """Custom processing node."""
 # Your logic here
 return state

# Add to graph
workflow.add_node("custom", self._custom_node)
workflow.add_edge("analyze", "custom")
```

### Extending State

```python
class CustomReasoningState(ReasoningState):
 """Extended state with custom fields."""
 custom_data: List[str]
 extra_metadata: Dict[str, Any]
```

## Further Resources

- [LangGraph Documentation](https://langchain-ai.github.io/langgraph/)
- [CrawlLama API Docs](API_USAGE.md)
