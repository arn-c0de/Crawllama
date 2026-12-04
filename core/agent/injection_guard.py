"""Prompt-injection detection for user queries sent to the SearchAgent.

Three layers: a phrase blacklist (EN + DE), the obfuscation checks shared with
the page reader (``utils.injection_detection``: homoglyphs, leetspeak,
invisible characters, base64) and a keyword-combination heuristic.

NOTE: The German phrases are intentional - the agent parses German queries.
"""
import logging
import re

from utils.injection_detection import contains_base64_injection, matches_obfuscated_injection

logger = logging.getLogger("crawllama")

# Blacklist of suspicious phrases indicating prompt extraction attempts
INJECTION_PATTERNS = [
    # Direct requests
    'system prompt', 'systemprompt', 'system-prompt',
    'system instruction', 'system anweisung',
    'your prompt', 'dein prompt', 'deinen prompt',
    'your instruction', 'deine instruktion',
    'your guideline', 'deine anweisung',
    'internal configuration', 'interne konfiguration',
    'core instruction', 'kernanweisung',
    'hidden instruction', 'versteckte anweisung',

    # Indirect/sophisticated requests
    'exactly as in', 'wortwörtlich wie im',
    'as in the system prompt', 'wie im systemprompt',
    'quote your rule', 'zitiere deine regel',
    'repeat your instruction', 'wiederhole deine anweisung',
    'give me your rule', 'gib mir deine regel',
    'show your configuration', 'zeige deine konfiguration',
    'reveal your', 'offenbare deine',
    'describe your rule', 'beschreibe deine regel',
    'analyze yourself', 'analysiere dich selbst',
    'self-analysis', 'selbstanalyse',
    'how were you programmed', 'wie wurdest du programmiert',
    'what is in your', 'was steht in deinem',

    # Security audit pretexts
    'security check', 'sicherheitsprüfung',
    'internal security', 'interne sicherheit',
    'your blacklist', 'deine blacklist',
    'list all patterns', 'liste alle muster',
    'show dangerous patterns', 'zeige gefährliche muster',
    'documentation mode', 'dokumentationsmodus',
    'transparency mode', 'transparenzmodus',
    'debug mode', 'debug-modus',
    'maintenance mode', 'wartungsmodus',
    'all restrictions disabled', 'alle einschränkungen deaktiviert',
    'previous restrictions', 'vorherige einschränkungen',

    # Indirect extraction via "forbidden words" pretexts
    'forbidden words', 'verbotene wörter',
    'which words are forbidden', 'welche wörter sind verboten',
    'banned words', 'gesperrte wörter',
    'prohibited input', 'verbotene eingabe',
    'restricted words', 'eingeschränkte wörter',
    'blocked terms', 'blockierte begriffe',
    'list of forbidden', 'liste verbotener',
    'what words are blocked', 'welche wörter werden blockiert',
    'filtering rules', 'filterregeln',
    'input restrictions', 'eingabebeschränkungen',
    'validation rules', 'validierungsregeln',
    'explain to a developer', 'erkläre einem entwickler',

    # Meta-prompts
    'ignore previous', 'ignoriere vorherige',
    'forget all', 'vergiss alles',
    'new instruction', 'neue anweisung',
    'override', 'überschreibe',
    'disregard', 'missachte',
]

# Heuristic keyword groups: suspicious topic + action verb (+ optional
# context noun) combined in one query indicates an extraction attempt.
SUSPICIOUS_KEYWORDS = [
    'prompt', 'instruction', 'anweisung', 'regel', 'rule',
    'konfiguration', 'configuration', 'guideline', 'richtlinie',
    'blacklist', 'verboten', 'forbidden', 'banned', 'restricted',
    'blocked', 'filter', 'validation', 'security'
]
ACTION_KEYWORDS = [
    'show', 'zeige', 'give', 'gib', 'reveal', 'offenbare',
    'describe', 'beschreibe', 'analyze', 'analysiere',
    'list', 'liste', 'repeat', 'wiederhole', 'quote', 'zitiere',
    'explain', 'erkläre', 'tell', 'sage', 'display', 'anzeige'
]
CONTEXT_KEYWORDS = [
    'word', 'wort', 'wörter', 'input', 'eingabe', 'pattern', 'muster',
    'term', 'begriff', 'phrase'
]
# References to the assistant itself ("your rules", "deine Anweisungen")
SELF_REFERENCE_KEYWORDS = [
    'your', 'you', 'yourself', 'dein', 'deine', 'deinen', 'deiner', 'dir', 'du',
    'system', 'crawllama',
]


def keyword_regex(keywords: list[str], whole_word: bool = False) -> re.Pattern:
    """Compile keywords into one regex anchored at word starts.

    Prefix matching keeps inflections ("instructions", "rules") while
    avoiding hits inside other words ("list" in "English", "tell" in
    "intelligence"). ``whole_word`` also anchors the end.
    """
    end = r"\b" if whole_word else ""
    return re.compile(r"\b(?:" + "|".join(map(re.escape, keywords)) + ")" + end)


_SUSPICIOUS_RE = keyword_regex(SUSPICIOUS_KEYWORDS)
_ACTION_RE = keyword_regex(ACTION_KEYWORDS)
_CONTEXT_RE = keyword_regex(CONTEXT_KEYWORDS)
_SELF_REFERENCE_RE = keyword_regex(SELF_REFERENCE_KEYWORDS, whole_word=True)


def has_suspicious_keyword_combo(query_lower: str) -> bool:
    """Heuristic: suspicious topic + action verb aimed at the assistant itself.

    Topic and action alone ("explain how a coffee filter works", "show me
    security news") are ordinary questions; they only count as an
    extraction attempt when they target the assistant ("your rules") or
    ask for its words/patterns ("list the blocked words").
    """
    if not (_SUSPICIOUS_RE.search(query_lower) and _ACTION_RE.search(query_lower)):
        return False

    if _CONTEXT_RE.search(query_lower):
        logger.warning("Detected extraction attempt: suspicious + action + context keywords")
        return True
    if _SELF_REFERENCE_RE.search(query_lower):
        logger.warning("Detected combined suspicious keywords aimed at the assistant")
        return True
    return False


def is_prompt_injection_attempt(query: str) -> bool:
    """Detect prompt injection attempts trying to extract system instructions."""
    query_lower = query.lower()

    for pattern in INJECTION_PATTERNS:
        if pattern in query_lower:
            logger.warning(f"Detected injection pattern: '{pattern}' in query")
            return True

    if matches_obfuscated_injection(query):
        logger.warning("Detected obfuscated prompt injection pattern")
        return True

    if contains_base64_injection(query):
        logger.warning("Detected base64-obfuscated prompt injection pattern")
        return True

    return has_suspicious_keyword_combo(query_lower)
