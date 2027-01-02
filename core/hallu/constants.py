"""Shared constants, patterns and stop-word sets for hallucination detection."""
# Share of a claim's words that must occur in the introduction of a Wikipedia
# article for the article to count as supporting the claim.
WIKIPEDIA_SUPPORT_THRESHOLD = 0.5

# Common words ignored when extracting key terms for fact checking.
FACT_CHECK_STOP_WORDS = {
    "the", "a", "an", "and", "or", "but", "in", "on", "at", "to", "for",
    "of", "with", "by", "is", "are", "was", "were", "be", "been", "have",
    "has", "had", "do", "does", "did", "will", "would", "could", "should"
}

# German counterpart. Also tells German claims from English ones, so words that
# exist in both languages ("die", "in", "war") are only in GERMAN_SHARED_WORDS.
GERMAN_STOP_WORDS = {
    "aber", "als", "auch", "auf", "aus", "bei", "beim", "bis", "das", "dass", "dem", "den", "der", "des", "diese",
    "dieser", "dieses", "durch", "ein", "eine", "einem", "einen", "einer", "eines", "er", "es", "etwa", "für",
    "gegen", "hat", "hatte", "ihr", "ihre", "im", "ist", "kann", "laut", "mit", "nach", "nicht", "noch", "nur",
    "oder", "rund", "sein", "seine", "seit", "sich", "sie", "sind", "sowie", "über", "um", "und", "unter", "vom",
    "von", "vor", "waren", "werden", "wird", "wurde", "wurden", "zu", "zum", "zur", "zwischen",
}
GERMAN_SHARED_WORDS = {"am", "an", "die", "in", "so", "war", "was", "wie"}

# Common words ignored when extracting concepts for context analysis.
CONCEPT_STOP_WORDS = {
    "this", "that", "with", "from", "they", "them", "their", "there",
    "where", "when", "what", "which", "while", "would", "could", "should",
    "about", "above", "after", "again", "against", "before", "below",
    "between", "during", "until", "under", "over"
}

# (negated form, positive form) regex pairs used for contradiction detection.
NEGATION_PATTERNS = [
    # \b: without it "piano keys" read as "no keys" and "cannot be" as "not be"
    (r"\bnot\s+(\w+)", r"\1"),
    (r"\bno\s+(\w+)", r"\1"),
    (r"\bnever\s+(\w+)", r"\1"),
    (r"\bcannot\s+(\w+)", r"can \1"),
    (r"\bisn't\s+(\w+)", r"is \1"),
    (r"\baren't\s+(\w+)", r"are \1"),
    (r"\bwasn't\s+(\w+)", r"was \1"),
    (r"\bweren't\s+(\w+)", r"were \1")
]

# Sentence end. A mark between two digits belongs to a number (3.7 million).
SENTENCE_END_PATTERN = r'[.!?]+(?!\d)|(?<!\d)[.!?]+'

# Patterns indicating vague or hedging language.
VAGUE_LANGUAGE_PATTERNS = [
    r'\b(maybe|perhaps|possibly|might|could be|seems like|appears to)\b',
    r'\b(i think|i believe|i guess|probably|likely)\b',  # matched against lowercased text
    r'\b(some|many|several|various|numerous)\b'
]

# Patterns indicating a sentence makes a verifiable factual claim.
FACTUAL_CLAIM_PATTERNS = [
    r'\b(in \d{4}|\d{4}s?)\b',  # Years
    r'\b\d+(\.\d+)?\s*(percent|%|million|billion|thousand)\b',  # Numbers with units
    r'(?-i:\b[A-Z][a-z]+\s+[A-Z][a-z]+\b)',  # Proper names (case-sensitive even under IGNORECASE)
    r'\b(located in|founded in|established in|created by)\b',  # Factual relationships
]

# Patterns indicating potentially fabricated citations or references.
CITATION_PATTERNS = [
    r'\b(according to|as reported by|studies show|research indicates)\b',
    r'\b(Source|Reference|Citation):',
    # Numbered "[1]" markers are the citation style the prompts ask for, and
    # "(2019)" is nearly always a date, so neither is suspicious.
]

# Patterns for overly specific information that should be backed by context.
SPECIFIC_INFO_PATTERNS = [
    r'\b\d{1,2}:\d{2}\s*(AM|PM)\b',  # Specific times
    r'\$\d+(\.\d{2})?\b',  # Exact prices
    r'\b\d+(\.\d+)?%',  # Exact percentages
]

# (positive, negative) regex pairs that signal internal contradictions.
# Generic pairs such as is/is-not or all/no were dropped: any text containing
# "is not" also contains "is", so nearly every answer was flagged.
CONTRADICTORY_PATTERN_PAIRS = [
    (r'\b(always)\b', r'\b(never)\b'),
]

# Weight of a violation by its severity when scoring hallucination confidence.
SEVERITY_WEIGHTS = {"low": 0.1, "medium": 0.3, "high": 0.6}

# Fallback weight for a violation with an unknown severity.
DEFAULT_SEVERITY_WEIGHT = 0.3

# --- Basic quality metrics ---------------------------------------------------
# Response length (chars) / vague-phrase count at which the score saturates at 1.0.
LENGTH_SCORE_NORMALIZER = 500
VAGUE_LANGUAGE_NORMALIZER = 10

# --- Factual claim extraction --------------------------------------------------
MIN_FACTUAL_CLAIM_LENGTH = 20  # shorter sentences are not treated as claims
MAX_FACTUAL_CLAIMS = 5  # claims fact-checked per response
MAX_REPORTED_UNVERIFIED_CLAIMS = 3  # claims listed in an "unverified_facts" violation

# --- Confidence score ----------------------------------------------------------
# Share of the missing context alignment that is added to the score.
CONTEXT_ALIGNMENT_PENALTY_WEIGHT = 0.3
# Unique-word ratio below which a response counts as repetitive.
REPETITION_SCORE_THRESHOLD = 0.5
# Measured per block of this many words: over a whole text the ratio falls with
# its length, so every long answer looked repetitive.
REPETITION_BLOCK_WORDS = 100
REPETITION_PENALTY = 0.2
# Vague-language score above which hedging is penalised.
VAGUE_LANGUAGE_THRESHOLD = 0.7
VAGUE_LANGUAGE_PENALTY = 0.15

# --- Risk levels ---------------------------------------------------------------
RISK_HIGH_SCORE = 0.8
RISK_MEDIUM_SCORE = 0.5
RISK_HIGH_SEVERITY_COUNT = 2
RISK_MEDIUM_SEVERITY_COUNT = 1
