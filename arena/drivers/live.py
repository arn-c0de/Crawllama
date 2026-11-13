"""Live agent driver — real model, real routing, for answer-quality A/B runs.

Unlike the ``agent``/``multihop`` drivers (fake LLM, deterministic), this driver
builds the production agents with the **profile's** model and parameters and
routes the query through the same path as the CLI (``main._route_query``:
OSINT bypass → SearchAgent, everything else → Adaptive System with escalation).
Answers are therefore stochastic and network-dependent; scenarios using this
driver must be ``fixture_mode: live`` and belong in the ``answers`` suite, never
in CI.

Scenario ``input``::

    query             the user question (required)
    enable_web        allow web tools (default true)
    keywords          list of groups; a group is a string or a list of
                      alternatives, matched case-insensitively. A group counts
                      as hit if any alternative occurs in the answer.
    forbidden         strings (case-insensitive) that must not occur, e.g. a
                      hallucinated fact the model is being tested against
    reference         optional reference answer, used by ``arena judge``

Metrics written to ``extra``: ``keyword_recall`` (0..1), ``forbidden_clean``
(1.0 = no forbidden string present), ``answer_chars``.

State isolation: config is read from ``config.json`` (or the checked-in example)
but never written; cache is disabled; session, memory store and embeddings live
in the scenario workdir, so runs never touch the user's ``data/`` tree.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from arena.config import config_hash
from arena.drivers.base import Driver, DriverContext, DriverResult
from core import telemetry

_REPO_ROOT = Path(__file__).resolve().parents[2]

# profile.params key -> config["llm"] key
_PARAM_MAP = {
    "temperature": "temperature",
    "num_ctx": "context_window",
    "context_window": "context_window",
    "max_tokens": "max_tokens",
    "timeout": "timeout",
}


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _deep_merge(base[key], value)
        else:
            base[key] = copy.deepcopy(value)
    return base


def _load_base_config() -> dict[str, Any]:
    """Read the user's config.json (falls back to the example); never writes."""
    from cli.bootstrap import adjust_config_for_provider

    for name in ("config.json", "config/config.json.example"):
        path = _REPO_ROOT / name
        if path.exists():
            return adjust_config_for_provider(json.loads(path.read_text(encoding="utf-8")))
    return {}


def build_live_config(
    context: DriverContext, base: dict[str, Any] | None = None
) -> tuple[dict[str, Any], str]:
    """Effective agent config (base + profile + isolation) and its behaviour hash.

    The hash is taken before the per-scenario temp paths are applied, so two
    runs with the same config.json and profile hash identically.
    """
    profile = context.profile
    if profile is None or profile.provider == "mock":
        raise ValueError("live_agent needs a real profile (e.g. arena/scenarios/profiles/*.json), not 'mock'")

    config = copy.deepcopy(base if base is not None else _load_base_config())
    llm = config.setdefault("llm", {})
    llm["provider"] = profile.provider
    llm["model"] = profile.model
    for param, key in _PARAM_MAP.items():
        if param in profile.params:
            llm[key] = profile.params[param]
    _deep_merge(config, profile.config_overrides)
    config.setdefault("cache", {})["enabled"] = False
    # model/provider are the manifest's "model" dimension; keep them out so a
    # model A/B does not look like config drift
    hashed = copy.deepcopy(config)
    for key in ("model", "provider"):
        hashed.get("llm", {}).pop(key, None)
    behaviour_hash = config_hash(hashed)

    # isolation: these always win over the profile
    workdir = context.workdir
    paths = config.setdefault("paths", {})
    paths["session_file"] = str(workdir / "session.json")
    paths["embeddings_dir"] = str(workdir / "embeddings")
    config.setdefault("memory", {})["file_path"] = str(workdir / "memory.json")
    return config, behaviour_hash


def _groups(raw: Any) -> list[list[str]]:
    groups: list[list[str]] = []
    for item in raw or []:
        alts = [item] if isinstance(item, str) else list(item)
        alts = [str(a).casefold() for a in alts if str(a).strip()]
        if alts:
            groups.append(alts)
    return groups


def answer_checks(answer: str, keywords: Any, forbidden: Any) -> dict[str, Any]:
    """Case-insensitive keyword recall and forbidden-string scan."""
    text = answer.casefold()
    groups = _groups(keywords)
    hit = [g for g in groups if any(a in text for a in g)]
    missed = [g[0] for g in groups if g not in hit]
    bad = [f for f in (str(x) for x in forbidden or []) if f.strip() and f.casefold() in text]
    return {
        "keyword_recall": (len(hit) / len(groups)) if groups else 1.0,
        "missed_keywords": missed,
        "forbidden_found": bad,
    }


class LiveAgentDriver(Driver):
    name = "live_agent"

    def run(self, scenario_input: dict[str, Any], context: DriverContext) -> DriverResult:
        import main as app  # production routing lives in the CLI entry module
        from core.agent.agent import SearchAgent

        query = str(scenario_input.get("query", "")).strip()
        if not query:
            raise ValueError("live_agent scenario needs input.query")

        config, behaviour_hash = build_live_config(context)
        enable_web = bool(scenario_input.get("enable_web", True))

        telemetry.emit("agent.started", **{"arena.driver": self.name})
        agent = SearchAgent(config, enable_web=enable_web)
        multihop = app._create_multihop_agent(config)
        processor = app._build_adaptive_processor(config, agent, multihop) if multihop else None
        result = app._route_query(agent, processor, query)
        telemetry.emit("agent.completed", **{"arena.driver": self.name})

        answer = str(result.get("answer", "") or "")
        strategy = result.get("strategy", {}) or {}
        metadata = result.get("metadata", {}) or {}
        attempts = int(metadata.get("attempts", 1) or 1)
        checks = answer_checks(answer, scenario_input.get("keywords"), scenario_input.get("forbidden"))

        return DriverResult(
            success=bool(answer.strip()),
            raw_output=answer,
            structured_output={
                "query": query,
                "answer": answer,
                "reference": scenario_input.get("reference"),
                "complexity": strategy.get("complexity"),
                "agent_type": strategy.get("agent_type"),
                "missed_keywords": checks["missed_keywords"],
                "forbidden_found": checks["forbidden_found"],
                "effective_config_hash": behaviour_hash,
            },
            escalated=attempts > 1,
            escalation_attempts=attempts,
            final_complexity=strategy.get("complexity"),
            extra_metrics={
                "keyword_recall": checks["keyword_recall"],
                "forbidden_clean": 0.0 if checks["forbidden_found"] else 1.0,
                "answer_chars": float(len(answer)),
            },
        )
