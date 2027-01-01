"""Answer validation and multi-hop handoff to the conversation session."""
from typing import Any, TypeGuard

from core.agent.constants import is_failure_answer
from core.agent.session import SessionManager
from core.agent.session_restore import empty_last_content


def is_usable_answer(value: object) -> TypeGuard[str]:
    """Accept nonempty text, excluding fixed generation failure notices."""
    return isinstance(value, str) and bool(value.strip()) and not is_failure_answer(value)


def multihop_failure(reason: str) -> dict[str, Any]:
    """Only pass a fixed label or exception class, never exception details."""
    return {
        "answer": "The multi-hop reasoning failed. Please try again.",
        "error": True,
        "confidence": 0.0,
        "steps": 0,
        "search_queries": [],
        "reasoning_path": [f"Error: {reason}"],
    }


def checked_multihop_result(result: object, *, allow_empty: bool = False) -> dict[str, Any]:
    """Reject partial results and malformed replies from alternative agent implementations."""
    if not isinstance(result, dict) or result.get("error") or result.get("__interrupt__"):
        return multihop_failure("InvalidResult")
    # A direct API tool can legitimately return an empty collection as "".
    # In adaptive mode the same response should trigger a fallback.
    answer = result.get("answer")
    if not is_usable_answer(answer) and not (allow_empty and answer == ""):
        return multihop_failure("InvalidResult")
    return result


def conversation_args(agent: object, query: str) -> dict[str, Any]:
    """Extra arguments for the multi-hop agent, which has no session of its own.

    Only a question that depends on the conversation carries the previous turn.
    """
    depends = getattr(agent, "_depends_on_conversation", None)
    if depends is None or depends(query) is not True:
        return {}
    return {"previous_turn": agent.session.conversation_history[-1]}


def record_multihop_answer(
    session: SessionManager, query: str, result: dict[str, Any], context_limit: int
) -> None:
    """Commit only the final graph answer. The fallback agent records its own turn."""
    if result.get("error") or result.get("refused") or result.get("fallback"):
        return
    answer = result.get("answer")
    if not is_usable_answer(answer):
        return
    # Numbered like the citations in the answer; empty when nothing was searched.
    sources = result.get("sources") or []
    session.set_search_results(sources, query if sources else "")
    session.last_content = empty_last_content()
    session.record_history(query, answer, context_limit)
    session.save()
