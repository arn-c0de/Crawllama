# Hallucination Detection & Quality Control

> **Status:** Current | **Version:** v1.4.12 | **Last Updated:** 2027-01-01 | **Last Reviewed:** 2027-01-01

---

**Navigation:** [Home](../../README.md) | [Docs](../README.md) | [Config Reference](CONFIG_REFERENCE.md) | [LangGraph](LANGGRAPH_GUIDE.md)

---

## Overview

`core/hallu/` scores LLM answers with pattern checks, context comparison and an optional Wikipedia lookup. It uses no ML model. `core/hallu_detect.py` re-exports the same names for older imports.

> Set `hallucination_detection.enabled` to `true` in `config.json` or through `/settings` to check the answers of the CLI and the API. This works with **Ollama** only; cloud clients ignore the section and log a warning. In Python, pass `hallu_config` to `OllamaClient`.

| Module | Content |
|--------|---------|
| `detector.py` | `HallucinationDetector`, `create_detector`, `get_detector`, `detect_hallucination` |
| `fact_checker.py` | Wikipedia claim check |
| `context_analyzer.py` | Context overlap and negation conflicts |
| `result.py`, `cache.py`, `constants.py` | `HallucinationResult`, `LRUCache`, patterns and score weights |

---

## Usage

### Check a text

```python
from core.hallu import create_detector

detector = create_detector({
    "hallucination_threshold": 0.5,                # more sensitive than the default 0.7
    "fact_checker": {"wikipedia_check": False},    # no network access
})
result = detector.detect(
    response="Studies show a 73% increase in sales.",
    context="The report describes an increase in sales.",
)

print(result.is_hallucination, result.confidence_score, result.risk_level)
for violation in result.violations:
    print(violation["type"], violation["severity"])
```

`detect_hallucination(response, context, config=None)` is a shortcut. `get_detector()` returns a shared detector with default settings; with a config it creates a separate one. `detector.get_statistics()` returns `total_checks`, `hallucinations_detected`, `avg_processing_time` and `fact_checks_performed`.

### Check every answer of an Ollama client

```python
from core.llm_client import OllamaClient

client = OllamaClient(hallu_config={"enabled": True})
response = client.generate("Tell me about quantum computing")
```

The client checks non-streaming answers and appends a quality warning when the result is a hallucination with `high` risk. It does not check internal decision calls. `enable_hallucination_detection(config)`, `disable_hallucination_detection()` and `get_hallucination_stats()` control it at runtime.

---

## Detection

| Check | Finding | Severity |
|-------|---------|----------|
| Citation wording such as "according to", "studies show", `Source:` (years and numbered `[1]` markers are fine) | `potential_fabricated_citation` | low |
| Clock times with AM/PM, dollar prices or percentages that are missing from the context | `unsupported_specific_info` | high |
| "always" and "never" in the same answer | `internal_contradiction` | high |
| Context alignment below the threshold | `low_context_alignment` | low |
| Claims that Wikipedia does not support | `unverified_facts` | low |

- **Context alignment** is the share of the answer's concepts that occur in the context, reduced by 0.2 for each negation conflict. It is skipped without a context.
- **Fact check:** up to 5 sentences with at least 20 characters and a year, quantity, name or relationship are compared with the introduction of a Wikipedia article, in German for German sentences and otherwise in English. The article must be about a name in the sentence. It supports the sentence if it contains at least half of its words and numbers, and at least one number if there are any. Claims that could not be compared do not count as wrong.
- **Score:** findings add 0.1 (low), 0.3 (medium) or 0.6 (high); each type counts once. Poor context alignment, repetition and vague wording add more; the sum is capped at 1.0.
- **Risk:** `high` from a score of 0.8 or two high findings, `medium` from 0.5 or one high finding, otherwise `low`.

The detector recognizes suspicious wording, not wrong facts: "Paris is the capital of Germany" passes the local checks even with the correct statement in the context. The text patterns are English, so other languages are covered only partly.

---

## Result Object

| Field | Content |
|-------|---------|
| `is_hallucination` | Score reached `hallucination_threshold` |
| `confidence_score` | Hallucination score, 0.0-1.0 (higher is worse) |
| `risk_level` | `low`, `medium`, `high`, `disabled`, or `unknown` after an internal error |
| `violations` | Findings with `type`, `severity` and details |
| `context_alignment` | 0.0-1.0; 1.0 without a context |
| `fact_check_results` | Per claim: `claim`, `verified`, `checked`, `confidence`, `sources` |
| `quality_metrics` | `response_length`, `length_score`, `repetition_score` (share of unique words per 100 words, low = repetitive), `sentence_count`, `vague_language_score`, `context_alignment` |
| `processing_time` | Seconds |

---

## Configuration

Keys of the config dictionary (and of the `hallucination_detection` section):

| Parameter | Default | Effect |
|-----------|---------|--------|
| `enabled` | `true` for `create_detector()`, `false` for `OllamaClient` and in `config.json.example` | Turns detection on |
| `hallucination_threshold` | `0.7` | Score from which an answer counts as a hallucination |
| `context_alignment_threshold` | `0.4` | Lower alignment becomes a finding |
| `warning_mode` | `"flag_response"` | What happens to a high-risk answer: `flag_response` appends a warning, `log` only logs it, `silent` does nothing, `block` withholds the answer |
| `fact_checking_enabled` | `true` | Run the fact check |
| `context_analysis_enabled` | `true` | Run the context check |
| `fact_checker.wikipedia_check` | `true` | Query Wikipedia |
| `fact_checker.wikipedia_timeout` | `5.0` | Seconds for the Wikipedia lookups of an answer |
| `fact_checker.max_cache_size` | `100` | Cached Wikipedia entries |

These keys are accepted but **currently have no effect**: `fact_checker.web_search_check` (placeholder) and `fact_checker.min_claim_length`. Keys of earlier versions that never had an effect (`detection_level`, `fact_confidence_threshold`, `max_processing_time`, `cache_enabled`, `batch_size`, `context_analyzer.*`) may stay in an existing `config.json`; they are ignored.

---

## Privacy

The fact check sends names and single words from the **answer** to Wikipedia (up to two per claim). If an answer contains personal or confidential terms, these can be among them. Set `fact_checking_enabled` or `wikipedia_check` to `false` to keep the check local.

## Troubleshooting

| Problem | Solution |
|---------|----------|
| Too many false positives | Raise `hallucination_threshold` to 0.8 or more |
| Slow checks | Set `fact_checking_enabled` to `false` or reduce `wikipedia_timeout` |
| Wikipedia errors | Lookups are spaced by at least 0.1 s and skipped after a failure; the local checks still run |

Set the `crawllama` logger to `DEBUG` for details. Tests:

```bash
uv run pytest tests/quality/test_hallucination_detection.py -v
```
