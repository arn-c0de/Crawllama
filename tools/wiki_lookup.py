"""Wikipedia lookup tool."""
import logging
import re
import threading
from contextlib import contextmanager

import wikipedia

logger = logging.getLogger("crawllama")

# wikipedia.set_lang() changes a process-wide setting; hold this lock while a
# language is set so concurrent lookups in other languages can't interleave.
_wikipedia_lock = threading.Lock()


@contextmanager
def _wikipedia_language(lang: str):
    """Use ``lang`` for the wikipedia calls inside the block (thread-safe)."""
    with _wikipedia_lock:
        wikipedia.set_lang(lang)
        yield


#: wording around the subject that would only confuse the Wikipedia search
_QUERY_NOISE = re.compile(
    r"\b(?:laut|gemäß|according to|per|auf|in|on|from|aus|der|die|das|the)?\s*"
    r"(?:wikipedia|wiki|enzyklopädie|encyclopedia)\b\s*[:,-]?\s*"
    r"|^\s*(?:wer|was|who|what)\s+(?:war|ist|sind|waren|was|is|are|were)\s+"
    r"|^\s*(?:erzähl\w*\s+mir\s+(?:etwas\s+)?über|tell\s+me\s+about)\s+"
    r"|[?!.]+\s*$",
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
    return text or query.strip()


def _lookup_in(subject: str, lang: str, sentences: int) -> str | None:
    """Summary of the best search hit for *subject* in one language, else None."""
    with _wikipedia_language(lang):
        # search() returns real titles; page(..., auto_suggest=True) is known to
        # rewrite correct names into other articles ("Alan Turing" -> "Alan Turning")
        titles = wikipedia.search(subject, results=3)
        if not titles:
            return None
        # A disambiguation page as first hit is common ("Merkur"); the next
        # hits are often the actual article, so try them before giving up.
        page = None
        ambiguous_options: list[str] = []
        for title in titles:
            try:
                page = wikipedia.page(title, auto_suggest=False)
                break
            except wikipedia.DisambiguationError as e:
                ambiguous_options = ambiguous_options or list(e.options[:5])
            except wikipedia.PageError:
                # A search hit without a loadable page (renamed/deleted):
                # try the next hit instead of giving up on all of them.
                continue
        if page is None:
            if ambiguous_options:
                return f"Ambiguous term. Possible meanings: {', '.join(ambiguous_options)}"
            return None
        summary = wikipedia.summary(page.title, sentences=sentences, auto_suggest=False)
    logger.info(f"Found Wikipedia page: {page.title} ({lang})")
    return f"Wikipedia ({lang}): {page.title} - {page.url}\n{summary}"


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
    """
    subject = clean_wiki_query(query)
    logger.info(f"Wikipedia lookup: '{subject}' (lang={lang})")

    for language in dict.fromkeys([lang, "en"]):
        try:
            result = _lookup_in(subject, language, sentences)
        except wikipedia.PageError:
            result = None
        except Exception as e:
            logger.error(f"Wikipedia lookup failed: {e}")
            return None
        if result:
            return result

    logger.warning(f"Wikipedia page not found: '{subject}'")
    return None


def wiki_search(query: str, lang: str = "de", results: int = 5) -> list[str]:
    """
    Search for Wikipedia pages.

    Args:
        query: Search query
        lang: Language code
        results: Number of results

    Returns:
        List of page titles
    """
    logger.info("Starting Wikipedia search")

    try:
        with _wikipedia_language(lang):
            search_results = wikipedia.search(query, results=results)

        logger.info(f"Found {len(search_results)} Wikipedia pages")
        return search_results

    except Exception as e:
        logger.error(f"Wikipedia search failed: {e}")
        return []


def wiki_get_full_page(title: str, lang: str = "de") -> dict | None:
    """
    Get full Wikipedia page content.

    Args:
        title: Page title
        lang: Language code

    Returns:
        Dictionary with page data or None
    """
    try:
        with _wikipedia_language(lang):
            page = wikipedia.page(title)
            # Page properties are fetched lazily, so read them while the
            # language is still set
            return {
                "title": page.title,
                "url": page.url,
                "summary": page.summary,
                "content": page.content,
                "links": page.links[:20]  # First 20 links
            }

    except Exception as e:
        logger.error(f"Failed to get Wikipedia page '{title}': {e}")
        return None
