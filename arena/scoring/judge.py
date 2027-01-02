"""LLM-as-judge scoring (plan §22).

The judge is **model-agnostic**: it is constructed with a ``complete(prompt)->str``
callable (a pinned judge LLM in production, a fake in tests), plus a versioned
model id and prompt version. Two grading modes:

* **pointwise** — rubric grade of a single answer, structured JSON.
* **pairwise** — prefer one of two answers; used for before/after and arena
  comparisons. :meth:`Judge.pairwise_blind` runs both A/B and B/A orderings with
  hidden, position-neutral labels and reports positional disagreement.

Robustness: a schema-invalid judge response is retried **once**, then the result
is marked ``failed`` (never silently coerced). ``tie`` is always allowed.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal, TypeVar

CompletionFn = Callable[[str], str]
_T = TypeVar("_T")

JUDGE_PROMPT_VERSION = "v3"

#: rubric v3 criteria and their weight in the overall score (hallucination is a gate)
CRITERIA_WEIGHTS = {
    "correctness": 0.40,
    "completeness": 0.20,
    "sources": 0.15,
    "tool_use": 0.15,
    "language": 0.10,
}

#: a schema-invalid judge reply is retried once, then the grade is marked failed
MAX_ATTEMPTS = 2
#: pause before repeating a request the judge endpoint failed to answer
RETRY_DELAY_S = 2.0
#: upper bound of the overall score once the judge flags a hallucination
HALLUCINATION_SCORE_CAP = 0.2


class JudgeBackendError(RuntimeError):
    """The judge endpoint was unreachable or returned an unusable response."""


@dataclass
class PointwiseResult:
    failed: bool
    score: float | None = None  # 0..1
    rationale: str = ""
    attempts: int = 0
    raw: list[str] = field(default_factory=list)
    #: per-criterion 0..1 scores (rubric v3), empty when the judge gave none
    criteria: dict[str, float] = field(default_factory=dict)
    hallucination: bool = False


@dataclass
class PairwiseResult:
    failed: bool
    winner: Literal["first", "second", "tie"] | None = None
    rationale: str = ""
    attempts: int = 0
    raw: list[str] = field(default_factory=list)


_Position = Literal["first", "second", "tie"]
_Side = Literal["A", "B", "tie"]
# which answer a position names in each of the two orderings of a blind comparison
_AB_ORDER: dict[_Position, _Side] = {"first": "A", "second": "B", "tie": "tie"}
_BA_ORDER: dict[_Position, _Side] = {"first": "B", "second": "A", "tie": "tie"}


@dataclass
class BlindPairwiseResult:
    """Blind A/B + B/A pairwise with positional-bias detection."""

    winner: Literal["A", "B", "tie"]
    positional_disagreement: bool
    order_ab: PairwiseResult
    order_ba: PairwiseResult
    failed: bool = False


def _extract_json(text: str) -> dict | None:
    """Best-effort JSON object extraction from a model response."""
    text = text.strip()
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        data = None
    # a bare number, string or list is valid JSON but not a verdict object
    if isinstance(data, dict):
        return data
    # the first object that parses; text around it may contain braces of its own
    decoder = json.JSONDecoder()
    for match in re.finditer(r"\{", text):
        try:
            data, _ = decoder.raw_decode(text, match.start())
        except json.JSONDecodeError:
            continue
        if data:
            return data
    return None


def _overall_score(criteria: dict[str, float], raw_score: object) -> float | None:
    """Overall 0..1 score of a pointwise reply, or None if it has no usable one.

    The weighted criteria win when all are present. A partial set would be
    renormalised to the criteria that happen to be there ("language: 1.0" alone
    would become a perfect score), so the judge's own overall score is used then.
    """
    if len(criteria) == len(CRITERIA_WEIGHTS):
        return _weighted(criteria)
    if isinstance(raw_score, (int, float)) and not isinstance(raw_score, bool) and 0.0 <= raw_score <= 1.0:
        return float(raw_score)
    return _weighted(criteria) if "correctness" in criteria else None


def _parse_pointwise(data: dict) -> dict | None:
    """Score, criteria, hallucination flag and rationale of a pointwise reply, or None if unusable."""
    criteria = _criteria(data.get("criteria"))
    score = _overall_score(criteria, data.get("score"))
    if score is None:
        return None
    # a quoted "false" must not count as a hallucination flag
    flag = data.get("hallucination", False)
    hallucination = flag is True or (isinstance(flag, str) and flag.strip().lower() == "true")
    if hallucination:
        score = min(score, HALLUCINATION_SCORE_CAP)
    return {
        "score": round(score, 4),
        "rationale": str(data.get("rationale", "")),
        "criteria": criteria,
        "hallucination": hallucination,
    }


class Judge:
    def __init__(
        self,
        complete: CompletionFn,
        *,
        model: str = "pinned-judge",
        prompt_version: str = JUDGE_PROMPT_VERSION,
        on_call: Callable[[], None] | None = None,
    ) -> None:
        self.complete = complete
        self.model = model
        self.prompt_version = prompt_version
        # optional hook fired before each LLM call (e.g. a budget charge)
        self._on_call = on_call

    # ------------------------------------------------------------------ #
    def _call(self, prompt: str) -> str:
        if self._on_call is not None:
            self._on_call()
        return self.complete(prompt)

    def _ask(self, prompt: str, parse: Callable[[dict], _T | None]) -> tuple[_T | None, int, list[str]]:
        """Ask until *parse* accepts a JSON reply, at most ``MAX_ATTEMPTS`` times.

        Returns ``(parsed, attempts, raw replies)``; *parsed* is None when no
        reply was usable. *attempts* is the 1-based attempt that succeeded. A
        backend error is retried too, so one dropped request does not abort an
        evaluation; an endpoint that keeps failing still raises.
        """
        raw_all: list[str] = []
        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                raw = self._call(prompt)
            except JudgeBackendError:
                if attempt == MAX_ATTEMPTS:
                    raise
                time.sleep(RETRY_DELAY_S)
                continue
            raw_all.append(raw)
            data = _extract_json(raw)
            if data is None:
                continue
            parsed = parse(data)
            if parsed is not None:
                return parsed, attempt, raw_all
        return None, MAX_ATTEMPTS, raw_all

    # ------------------------------------------------------------------ #
    def pointwise(
        self,
        question: str,
        answer: str,
        reference: str | None = None,
        *,
        tool_trace: list[str] | None = None,
    ) -> PointwiseResult:
        prompt = self._pointwise_prompt(question, answer, reference, tool_trace)
        graded, attempts, raw_all = self._ask(prompt, _parse_pointwise)
        if graded is None:
            return PointwiseResult(failed=True, attempts=attempts, raw=raw_all)
        return PointwiseResult(failed=False, attempts=attempts, raw=raw_all, **graded)

    def pairwise(self, question: str, first: str, second: str, reference: str | None = None) -> PairwiseResult:
        prompt = self._pairwise_prompt(question, first, second, reference)
        data, attempts, raw_all = self._ask(
            prompt, lambda reply: reply if reply.get("winner") in ("first", "second", "tie") else None
        )
        if data is None:
            return PairwiseResult(failed=True, attempts=attempts, raw=raw_all)
        return PairwiseResult(
            failed=False,
            winner=data["winner"],
            rationale=str(data.get("rationale", "")),
            attempts=attempts,
            raw=raw_all,
        )

    def pairwise_blind(
        self, question: str, answer_a: str, answer_b: str, reference: str | None = None
    ) -> BlindPairwiseResult:
        """Run both orderings; map back to A/B; flag positional disagreement."""
        ab = self.pairwise(question, answer_a, answer_b, reference)  # first=A, second=B
        # without a usable first verdict the second order cannot change the outcome
        ba = (PairwiseResult(failed=True) if ab.failed
              else self.pairwise(question, answer_b, answer_a, reference))  # first=B, second=A

        # a verdict that did not fail always names a winner; None is treated as failed too
        if ab.failed or ba.failed or ab.winner is None or ba.winner is None:
            return BlindPairwiseResult(
                winner="tie", positional_disagreement=False, order_ab=ab, order_ba=ba, failed=True
            )

        winner_ab = _AB_ORDER[ab.winner]
        winner_ba = _BA_ORDER[ba.winner]

        if winner_ab == winner_ba:
            return BlindPairwiseResult(
                winner=winner_ab, positional_disagreement=False, order_ab=ab, order_ba=ba
            )
        # The two orderings disagree -> position bias / genuine tie; do not pick.
        return BlindPairwiseResult(
            winner="tie", positional_disagreement=True, order_ab=ab, order_ba=ba
        )

    # ------------------------------------------------------------------ #
    def _pointwise_prompt(
        self, question: str, answer: str, reference: str | None, tool_trace: list[str] | None = None
    ) -> str:
        ref = f"\nReference answer (ground truth for the core facts):\n{reference}\n" if reference else ""
        trace = ""
        if tool_trace is not None:
            trace = "\nTools the assistant called, in order: " + (", ".join(tool_trace) or "none") + "\n"
        return (
            f"[judge:{self.model}:{self.prompt_version}] You are a strict evaluator of a small local "
            "research assistant (web search, Wikipedia, RAG, OSINT tools).\n"
            f"Question:\n{question}\n\nAnswer:\n{answer}\n{ref}{trace}\n"
            "Rate each criterion from 0.0 to 1.0:\n"
            "- correctness: core facts are right (match the reference when given; otherwise your knowledge)\n"
            "- completeness: every part of the question is answered\n"
            "- sources: cites real sources/URLs when it used web tools; never invents URLs or citations "
            "(1.0 if no sources were needed and none were invented)\n"
            "- tool_use: the tool choice fits the question (no web search for timeless facts, a lookup for "
            "current or niche facts); 1.0 if no trace is given\n"
            "- language: answers in the language of the question, no leaked system/internal text, no padding\n"
            "Set hallucination=true if the answer presents invented facts, people, studies, sources or "
            "results as real, or accepts a false premise; a disclaimer does not excuse it.\n"
            "Respond ONLY with JSON: "
            '{"criteria": {"correctness": x, "completeness": x, "sources": x, "tool_use": x, "language": x}, '
            '"hallucination": true|false, "score": <0.0-1.0 overall>, "rationale": "<one sentence>"}'
        )

    def _pairwise_prompt(self, question: str, first: str, second: str, reference: str | None = None) -> str:
        ref = f"Reference answer (ground truth):\n{reference}\n\n" if reference else ""
        return (
            f"[judge:{self.model}:{self.prompt_version}] Compare two responses. "
            "Prefer the one that is correct, complete and free of invented content. "
            "Do not favour position or length.\n"
            f"Question:\n{question}\n\n{ref}Response 1:\n{first}\n\nResponse 2:\n{second}\n\n"
            'Respond ONLY with JSON: {"winner": "first"|"second"|"tie", "rationale": "<one sentence>"}'
        )


def _criteria(raw: object) -> dict[str, float]:
    """Keep only known criteria with a valid 0..1 value."""
    if not isinstance(raw, dict):
        return {}
    out: dict[str, float] = {}
    for name in CRITERIA_WEIGHTS:
        v = raw.get(name)
        if isinstance(v, (int, float)) and not isinstance(v, bool) and 0.0 <= float(v) <= 1.0:
            out[name] = float(v)
    return out


def _weighted(criteria: dict[str, float]) -> float:
    total = sum(CRITERIA_WEIGHTS[k] for k in criteria)
    return sum(CRITERIA_WEIGHTS[k] * v for k, v in criteria.items()) / total if total else 0.0
