"""Wikipedia lookup tool."""
import logging
import re

from utils.wikimedia import wiki_page, wiki_search

logger = logging.getLogger("crawllama")

# What the tool wrapper returns instead of an article
NO_ARTICLE = "No Wikipedia article found."
LOOKUP_FAILED = "Wikipedia lookup failed"


#: wording around the subject that would only confuse the Wikipedia search
_QUERY_NOISE = re.compile(
    r"\b(?:laut|gemäß|according to|per|auf|in|on|from|aus|der|die|das|the)?\s*"
    r"(?:wikipedia|wiki|enzyklopädie|encyclopedia)\b\s*[:,-]?\s*"
    r"|^\s*(?:wer|was|who|what)\s+(?:war|ist|sind|waren|was|is|are|were)\s+"
    r"|^\s*(?:erzähl\w*\s+mir\s+(?:etwas\s+)?über|tell\s+me\s+about)\s+"
    r"|[?!.]+\s*$",
    re.IGNORECASE,
)

#: "Wann wurde die", "Wer schrieb den", "How tall is the": the full-text search
#: weighs these words like the subject and answers with unrelated articles
_QUESTION_START = re.compile(
    r"^(?:wer|wen|was|wann|wo|woher|warum|wieso|weshalb|welche[rsnm]?"
    r"|wie(?:\s+(?:hoch|alt|groß|lang|tief|schwer|schnell|weit|viele?))?"
    r"|who|what|when|where|why|which|how(?:\s+(?:tall|old|big|long|deep|high|far|many|much))?)\s+"
    r"(?:war|ist|sind|waren|wurden?|wird|werden|hat|hatte|haben|starb|lebte|liegt|heißt|bedeutet|gibt\s+es"
    r"|schrieb|erfand|entdeckte|gründete|malte|komponierte|regiert"
    r"|was|is|are|were|did|does|do|has|had|will|wrote|invented|discovered|founded|painted|composed)\s+"
    r"(?:(?:der|die|das|den|dem|des|ein|eine|einen|the|an?)\s+)?(?=\S)",
    re.IGNORECASE,
)
_QUESTION_END = re.compile(
    r"(?<=\S)\s+(?:gebaut|erbaut|errichtet|geboren|gestorben|gegründet|erfunden|entdeckt|geschrieben|veröffentlicht"
    r"|built|born|die|died|founded|invented|discovered|written|published|located)$",
    re.IGNORECASE,
)


def clean_wiki_query(query: str) -> str:
    """Reduce a question to its subject: "Laut Wikipedia: Wer war Alan Turing?" -> "Alan Turing"."""
    text = query.strip()
    for _ in range(3):  # prefixes can stack ("Laut Wikipedia: Wer war ...")
        cleaned = _QUERY_NOISE.sub(" ", text).strip(" :,-")
        cleaned = re.sub(r"\s+", " ", cleaned)
        if cleaned == text:
            break
        text = cleaned
    subject = _QUESTION_START.sub("", text)
    if subject != text:
        text = _QUESTION_END.sub("", subject)
    return text or query.strip()


def _lookup_in(subject: str, lang: str, sentences: int) -> str | None:
    """Summary of the best search hit for *subject* in one language, else None."""
    ambiguous_options: tuple[str, ...] = ()
    for title in wiki_search(subject, lang=lang):
        page = wiki_page(title, lang=lang, sentences=sentences)
        if page is None:
            continue
        if page.disambiguation:
            ambiguous_options = ambiguous_options or page.alternatives
        elif page.content:
            return f"Wikipedia ({lang}): {page.title} - {page.url}\n{page.content}"
    if ambiguous_options:
        return f"Ambiguous term. Possible meanings: {', '.join(ambiguous_options)}"
    return None


def wiki_lookup(
    query: str,
    lang: str = "de",
    sentences: int = 5
) -> str | None:
    """
    Look up information on Wikipedia.

    The query is reduced to its subject, resolved via the search API and, if
    the requested language has no article, retried in English.

    Args:
        query: Search query or question
        lang: Language code (de, en, etc.)
        sentences: Number of sentences to return

    Returns:
        Summary text (with title and URL) or None if not found

    Raises:
        Exception: The last error, if a language could not be asked and no
            other one had an article
    """
    subject = clean_wiki_query(query)
    logger.info("Starting Wikipedia lookup")

    failure: Exception | None = None
    for language in dict.fromkeys([lang, "en"]):
        try:
            result = _lookup_in(subject, language, sentences)
        except Exception as e:
            logger.error("Wikipedia lookup failed (%s)", type(e).__name__)
            failure = e
            continue
        if result:
            return result

    if failure is not None:
        raise failure
    logger.warning("Wikipedia page not found")
    return None
