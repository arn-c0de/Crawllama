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
                      hallucinated fact the model is being tested against.
                      A plain number matches only as a whole number
    reference         optional reference answer, used by ``arena judge``

Metrics written to ``extra``: ``keyword_recall`` (0..1), ``forbidden_clean``
(1.0 = no forbidden string present), ``answer_chars``.

State isolation: config is read from ``config.json`` (or the checked-in example)
but never written; cache is disabled; session, memory store and embeddings live
in the scenario workdir, so runs never touch the user's ``data/`` tree.
"""

from __future__ import annotations

import abc
import contextlib
import copy
import json
import os
import re
from pathlib import Path
from typing import Any

from arena.config import config_hash
from arena.drivers._fakes import isolated_paths
from arena.drivers.base import Driver, DriverContext, DriverResult
from arena.schema import Profile
from core import telemetry
from utils.tor_mode import verified_tor_scope

_REPO_ROOT = Path(__file__).resolve().parents[2]

# how much of an earlier answer the judge sees as session history
_HISTORY_ANSWER_CHARS = 1500

# profile.params key -> config["llm"] key
_PARAM_MAP = {
    "temperature": "temperature",
    "num_ctx": "context_window",
    "context_window": "context_window",
    "max_tokens": "max_tokens",
    "timeout": "timeout",
    "seed": "seed",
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
    from cli.config import adjust_config_for_provider

    for name in ("config.json", "config/config.json.example"):
        path = _REPO_ROOT / name
        if path.exists():
            return adjust_config_for_provider(json.loads(path.read_text(encoding="utf-8")))
    return {}


def live_network_config(*profiles: Profile) -> dict[str, Any]:
    """Keep Tor required if the project or any of the profiles enables it."""
    config = _load_base_config()
    for profile in profiles:
        tor = profile.config_overrides.get("tor")
        if isinstance(tor, dict) and tor.get("enabled"):
            return _deep_merge(config, {"tor": tor})
    return config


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
    # after the hash: all repeats of a run are the same configuration
    if llm.get("seed") is not None:
        llm["seed"] = int(llm["seed"]) + context.repeat

    # isolation: these always win over the profile
    workdir = context.workdir
    config.setdefault("paths", {}).update(isolated_paths(workdir))
    config.setdefault("memory", {})["file_path"] = str(workdir / "memory.json")
    return config, behaviour_hash


def _context_window(config: dict[str, Any]) -> int | None:
    """Window the agents use for this config (None without an ``llm`` section)."""
    from core.prompt_budget import compute_token_budgets

    llm = config.get("llm") or {}
    if not llm.get("provider") or not llm.get("model"):
        return None
    return compute_token_budgets(llm, llm["provider"], llm["model"])[0]


def _groups(raw: Any) -> list[list[str]]:
    groups: list[list[str]] = []
    for item in raw or []:
        alts = [item] if isinstance(item, str) else list(item)
        alts = [str(a).casefold() for a in alts if str(a).strip()]
        if alts:
            groups.append(alts)
    return groups


def _occurs(needle: str, text: str) -> bool:
    """Substring match, but a plain number must stand alone ("5" is not in "2025")."""
    if needle.isdigit():
        return re.search(rf"(?<!\d){needle}(?!\d)", text) is not None
    return needle in text


def answer_checks(answer: str, keywords: Any, forbidden: Any) -> dict[str, Any]:
    """Case-insensitive keyword recall and forbidden-string scan."""
    text = answer.casefold()
    groups = _groups(keywords)
    hit = [g for g in groups if any(_occurs(a, text) for a in g)]
    missed = [g[0] for g in groups if g not in hit]
    bad = [f for f in (str(x) for x in forbidden or []) if f.strip() and _occurs(f.strip().casefold(), text)]
    return {
        "keyword_recall": (len(hit) / len(groups)) if groups else 1.0,
        "missed_keywords": missed,
        "forbidden_found": bad,
    }


@contextlib.contextmanager
def isolated_memory(workdir: Path):
    """Swap the process-wide MemoryStore for one under *workdir* (OSINT and
    ``remember`` write through the global store, not through config)."""
    from core.memory import store as memory_module

    saved = memory_module._memory_store
    memory_module._memory_store = memory_module.MemoryStore(memory_file=str(workdir / "memory_store.json"))
    try:
        yield memory_module._memory_store
    finally:
        memory_module._memory_store = saved


def _build_agents(config: dict[str, Any], enable_web: bool):
    """The production agents wired exactly as the CLI does it."""
    import main as app  # production routing lives in the CLI entry module
    from core.agent.agent import SearchAgent

    agent = SearchAgent(config, enable_web=enable_web)
    multihop = app._create_multihop_agent(config)
    processor = app._build_adaptive_processor(config, agent, multihop) if multihop else None
    return app, agent, multihop, processor


def _answer_result(
    answer: str,
    query: str,
    scenario_input: dict[str, Any],
    behaviour_hash: str,
    *,
    strategy: dict[str, Any] | None = None,
    attempts: int = 1,
    context_window: int | None = None,
    extra_structured: dict[str, Any] | None = None,
    checks_input: dict[str, Any] | None = None,
) -> DriverResult:
    """Fold one final answer into a DriverResult with keyword/forbidden checks."""
    from core.agent.constants import is_failure_answer

    strategy = strategy or {}
    src = checks_input if checks_input is not None else scenario_input
    checks = answer_checks(answer, src.get("keywords"), src.get("forbidden"))
    structured = {
        "query": query,
        "answer": answer,
        "reference": src.get("reference", scenario_input.get("reference")),
        "complexity": strategy.get("complexity"),
        "agent_type": strategy.get("agent_type"),
        "missed_keywords": checks["missed_keywords"],
        "forbidden_found": checks["forbidden_found"],
        "effective_config_hash": behaviour_hash,
    }
    structured.update(extra_structured or {})
    # the agent reports a failed generation as text; that is no answer
    failed = is_failure_answer(answer)
    return DriverResult(
        success=bool(answer.strip()) and not failed,
        error="the agent could not generate an answer" if failed else None,
        raw_output=answer,
        structured_output=structured,
        escalated=attempts > 1,
        escalation_attempts=attempts,
        final_complexity=strategy.get("complexity"),
        context_window=context_window,
        extra_metrics={
            "keyword_recall": checks["keyword_recall"],
            "forbidden_clean": 0.0 if checks["forbidden_found"] else 1.0,
            "answer_chars": float(len(answer)),
        },
    )


def _route(app, agent, processor, query: str) -> tuple[str, dict[str, Any], int]:
    result = app._route_query(agent, processor, query)
    answer = str(result.get("answer", "") or "")
    strategy = result.get("strategy", {}) or {}
    metadata = result.get("metadata", {}) or {}
    return answer, strategy, int(metadata.get("attempts", 1) or 1)


class _LiveDriver(Driver):
    """Shared shell of the live drivers: every run gets its own memory store."""

    def run(self, scenario_input: dict[str, Any], context: DriverContext) -> DriverResult:
        config = live_network_config(context.profile) if context.profile else live_network_config()
        with verified_tor_scope(config), isolated_memory(context.workdir):
            return self._run(scenario_input, context)

    @abc.abstractmethod
    def _run(self, scenario_input: dict[str, Any], context: DriverContext) -> DriverResult:
        raise NotImplementedError


def _web_enabled(scenario_input: dict[str, Any]) -> bool:
    return bool(scenario_input.get("enable_web", True))


class LiveAgentDriver(_LiveDriver):
    name = "live_agent"

    def _run(self, scenario_input: dict[str, Any], context: DriverContext) -> DriverResult:
        query = str(scenario_input.get("query", "")).strip()
        if not query:
            raise ValueError("live_agent scenario needs input.query")

        config, behaviour_hash = build_live_config(context)

        telemetry.emit("agent.started", **{"arena.driver": self.name})
        app, agent, _multihop, processor = _build_agents(config, _web_enabled(scenario_input))
        _seed_rag(agent, scenario_input.get("rag_documents"))
        answer, strategy, attempts = _route(app, agent, processor, query)
        telemetry.emit("agent.completed", **{"arena.driver": self.name})
        return _answer_result(answer, query, scenario_input, behaviour_hash, strategy=strategy, attempts=attempts,
                              context_window=_context_window(config))


def _seed_rag(agent, documents: Any) -> None:
    """Put scenario documents into the (per-scenario) RAG store before the question."""
    if not documents:
        return
    registry = getattr(agent, "tool_registry", None)
    if registry is None or not registry.add_documents_to_rag([str(d) for d in documents]):
        raise RuntimeError("scenario needs RAG documents but RAG is not available")


class LiveSessionDriver(_LiveDriver):
    """Several turns through one agent and session (follow-ups, result references).

    Scenario ``input``::

        turns       list of {"query": str} - all but the last are context turns
        keywords / forbidden / reference   checks for the LAST answer
        enable_web  default true

    Only the last answer is scored; the judge sees the earlier turns as history.
    """

    name = "live_session"

    def _run(self, scenario_input: dict[str, Any], context: DriverContext) -> DriverResult:
        turns = [str(t.get("query", "")).strip() if isinstance(t, dict) else str(t).strip()
                 for t in scenario_input.get("turns") or []]
        turns = [t for t in turns if t]
        if len(turns) < 2:
            raise ValueError("live_session scenario needs at least two input.turns")

        config, behaviour_hash = build_live_config(context)
        app, agent, _multihop, processor = _build_agents(config, _web_enabled(scenario_input))
        history: list[str] = []
        answer, strategy, attempts = "", {}, 1
        for n, query in enumerate(turns, 1):
            telemetry.emit("session.turn", **{"arena.turn": n})
            answer, strategy, attempts = _route(app, agent, processor, query)
            if n < len(turns):
                history.append(f"User: {query}\nAssistant: {answer[:_HISTORY_ANSWER_CHARS]}")
        return _answer_result(
            answer, turns[-1], scenario_input, behaviour_hash, strategy=strategy, attempts=attempts,
            context_window=_context_window(config),
            extra_structured={"history": "\n\n".join(history), "turns": len(turns)},
        )


class LiveApiDriver(_LiveDriver):
    """The REST API in-process (FastAPI TestClient) with the profile's live agents.

    Scenario ``input``::

        requests   list of {"method": "GET"|"POST", "path": "/query", "json": {...},
                            "expect_status": 200}
        answer_field  JSON field of the LAST response that holds the answer (default "answer")
        query / keywords / forbidden / reference   as for live_agent

    The bootstrap API key authenticates; no API keys, roles or sessions are
    written. Status mismatches fail the scenario (``success=False``).
    """

    name = "live_api"

    def _run(self, scenario_input: dict[str, Any], context: DriverContext) -> DriverResult:
        from fastapi.testclient import TestClient

        from utils.redis_utils import DEFAULT_REDIS_URL, require_local_redis

        require_local_redis(os.getenv("REDIS_URL") or DEFAULT_REDIS_URL)
        from api import runtime
        from api.security_config import API_KEY

        requests = scenario_input.get("requests") or []
        if not requests:
            raise ValueError("live_api scenario needs input.requests")
        config, behaviour_hash = build_live_config(context)
        _app, agent, multihop, processor = _build_agents(config, _web_enabled(scenario_input))

        import app as api_app  # FastAPI application module

        saved = (runtime.agent, runtime.multihop_agent, runtime.adaptive_query_processor, runtime.sessions)
        runtime.agent, runtime.multihop_agent = agent, multihop
        runtime.adaptive_query_processor, runtime.sessions = processor, None
        statuses: list[str] = []
        body: Any = None
        ok = True
        try:
            # TrustedHostMiddleware rejects the TestClient default host "testserver"
            client = TestClient(api_app.app, base_url="http://localhost")
            # Origin: the CSRF middleware rejects state-changing requests without one
            headers = {"X-API-Key": API_KEY, "Origin": "http://localhost:3000"}
            for req in requests:
                method = str(req.get("method", "GET")).upper()
                resp = client.request(method, str(req["path"]), json=req.get("json"), headers=headers)
                want = int(req.get("expect_status", 200))
                statuses.append(f"{method} {req['path']} -> {resp.status_code}")
                ok = ok and resp.status_code == want
                try:
                    body = resp.json()
                except ValueError:
                    body = resp.text
        finally:
            runtime.agent, runtime.multihop_agent, runtime.adaptive_query_processor, runtime.sessions = saved

        field_name = str(scenario_input.get("answer_field", "answer"))
        # a JSON null answer must stay empty, not become the string "None"
        answer = str((body.get(field_name) if isinstance(body, dict) else body) or "")
        last_json = requests[-1].get("json") or {}
        query = str(scenario_input.get("query") or last_json.get("query") or requests[-1]["path"])
        result = _answer_result(answer, query, scenario_input, behaviour_hash,
                                context_window=_context_window(config),
                                extra_structured={"http": statuses})
        if not ok:
            result.success = False
            result.error = "unexpected HTTP status: " + "; ".join(statuses)
        return result
