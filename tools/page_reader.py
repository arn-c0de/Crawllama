"""Web page content extraction and parsing."""
import logging
import re
from contextlib import suppress
from urllib.parse import unquote, urldefrag, urljoin, urlparse

import requests
from bs4 import BeautifulSoup

# The sanitizers moved to utils.content_sanitizer; they stay importable from here.
from utils.content_sanitizer import (
    filter_prompt_injection,  # noqa: F401 - re-exported
    sanitize_crawled_content_for_llm,
    sanitize_for_output,
)
from utils.domain_blacklist import is_url_not_blacklisted
from utils.http_response import response_text
from utils.parallel_search import parallel_map
from utils.patterns import digits_only
from utils.pdf_text import PDF_MIME, PdfError, is_pdf, pdf_text
from utils.safe_fetch import safe_get
from utils.sanitize import redact_urls_in_text, sanitize_url_for_reference
from utils.text_cleaner import get_text_cleaner, parse_html

logger = logging.getLogger("crawllama")

# Fetch limits (seconds / MB) per kind of page
_FETCH_TIMEOUT_SECONDS = 10
_MAX_PAGE_SIZE_MB = 20
_PDF_TIMEOUT_SECONDS = 20
_MAX_CONTACT_PAGE_SIZE_MB = 10

# Caps on what read_page appends to the page text
_MAX_CONTACT_SUBPAGES = 3
_MAX_PHONES_SMART = 5
_MAX_PHONES_SIMPLE = 3
_MAX_LISTED_CONTACT_PAGES = 10
_MAX_LISTED_OTHER_PAGES = 15

# Fragment keywords that make an anchor link worth keeping
_IMPORTANT_ANCHORS = ('kontakt', 'contact', 'about', 'uber', 'impressum', 'datenschutz', 'privacy')

# Path/query/fragment keywords that mark a potential contact page. The short ones
# count only at a word start: "team" is in "steam". "About" and "über" are ordinary
# words in titles, so they must start a path segment or mean "about us".
_CONTACT_RE = re.compile(
    r"kontakt|contact|impressum|imprint|datenschutz|privacy|anfahrt|unternehmen"
    r"|(?<![^\W\d_])(?:location|team|company)"
    r"|(?:^|[/?=&#])(?:about|ue?ber|über)"
    r"|(?:about|ue?ber|über)[-_ ]?(?:us|me|uns|mich)(?![^\W\d_])"
)
# Pages that nearly always state an address and phone number: loaded first
_MAIN_CONTACT_KEYWORDS = ('kontakt', 'contact', 'impressum', 'imprint')


def extract_links(html: str | BeautifulSoup, base_url: str) -> list[str]:
    """
    Extract all links from HTML content, including important anchor links.

    Args:
        html: HTML content, or a parsed document (left unchanged)
        base_url: Base URL for resolving relative links

    Returns:
        List of absolute URLs
    """
    soup = parse_html(html)
    links: dict[str, None] = {}  # insertion-ordered set
    base_domain = urlparse(base_url).netloc.lower().removeprefix("www.")

    # <base href> moves relative links. The page's own domain stays the filter.
    base_tag = soup.find("base", href=True)
    base_href = base_tag["href"] if base_tag else None
    if isinstance(base_href, str):
        with suppress(ValueError):
            base_url = urljoin(base_url, base_href)

    for link in soup.find_all("a", href=True):
        href = link.get("href")
        if not isinstance(href, str):
            continue
        # Convert relative URLs to absolute
        try:
            absolute_url = urljoin(base_url, href)
            netloc = urlparse(absolute_url).netloc.lower()
        except ValueError:
            continue  # one malformed href must not discard the whole page

        # Only include links from the same domain
        if netloc.removeprefix("www.") == base_domain:
            # Keep important anchor links, remove others
            if "#" in absolute_url:
                parts = absolute_url.split("#")
                anchor = parts[1].lower() if len(parts) > 1 else ""
                if not any(keyword in anchor for keyword in _IMPORTANT_ANCHORS):
                    absolute_url = parts[0]

            if absolute_url:
                links[absolute_url] = None

    return list(links)


def _link_target(link: str) -> str:
    """Decoded path, query and fragment of a link, lowercased.

    Without the domain: on "kontakt-mueller.de" or "company.com" it matched
    and EVERY link became a contact page.
    """
    parsed = urlparse(link)
    return unquote(f"{parsed.path}?{parsed.query}#{parsed.fragment}").lower()


def _is_main_contact_page(link: str) -> bool:
    return any(keyword in _link_target(link) for keyword in _MAIN_CONTACT_KEYWORDS)


def find_contact_pages(links: list[str]) -> list[str]:
    """
    Filter links to find potential contact pages.

    Args:
        links: List of URLs

    Returns:
        List of potential contact page URLs
    """
    return [link for link in links if _CONTACT_RE.search(_link_target(link))]


def _contact_pages_to_load(links: list[str], page_url: str) -> list[str]:
    """Distinct contact pages other than *page_url*, the most useful ones first.

    Anchors and trailing slashes lead to the same page and must not use up the
    few pages that are loaded.
    """
    def page_key(link: str) -> str:
        return urldefrag(link).url.rstrip("/")

    pages: dict[str, str] = {}
    for link in sorted(find_contact_pages(links), key=lambda link: not _is_main_contact_page(link)):
        pages.setdefault(page_key(link), urldefrag(link).url)
    pages.pop(page_key(page_url), None)
    return list(pages.values())


def search_contact_info(
    url: str,
    max_subpages: int = _MAX_CONTACT_SUBPAGES,
    main_html: str | BeautifulSoup | None = None,
    links: list[str] | None = None,
) -> dict:
    """
    Intelligently search for contact information on a website.

    Searches main page and relevant subpages (kontakt, impressum, etc.)

    Args:
        url: Main URL to search
        max_subpages: Maximum number of subpages to check (default 3)
        main_html: HTML (raw or parsed) of ``url`` if the caller already fetched
            it (no second request; ``url`` should then be the final URL after
            redirects)
        links: Links of that page if the caller already extracted them

    Returns:
        Dictionary with all found contact information
    """
    logger.info("Searching contact info")  # lgtm[py/clear-text-logging-sensitive-data] - URL omitted

    # Lists in page order: callers show only the first few phone numbers
    all_contacts: dict[str, list[str]] = {
        "emails": [],
        "phones": [],
        "pages_checked": []
    }

    # Check main page first
    try:
        if main_html is None:
            response = _fetch_html_page(url)
            if response is not None:
                main_html = response_text(response)
                url = _final_url(response, url)
        if main_html is not None:
            main_html = parse_html(main_html)
            _merge_page_contacts(all_contacts, main_html, url)

            # Extract and filter links
            if links is None:
                links = extract_links(main_html, url)
            contact_pages = _contact_pages_to_load(links, url)
            # A complete contact page needs no others. They would take a second each.
            if _is_main_contact_page(url) and all_contacts["emails"] and all_contacts["phones"]:
                contact_pages = []

            logger.info(f"Found {len(contact_pages)} potential contact pages")

            # Loaded together: a slow site costs one timeout instead of one per page.
            # The fetcher still spaces requests to the same domain.
            pages = contact_pages[:max_subpages]
            for contact_url, page_html in zip(pages, parallel_map(_load_contact_page, pages), strict=True):
                if page_html is not None:
                    _merge_page_contacts(all_contacts, page_html, contact_url)

    except Exception as e:
        logger.error("Failed to search contact info (%s)", type(e).__name__)

    logger.info(f"Total found: {len(all_contacts['emails'])} emails, {len(all_contacts['phones'])} phones")

    return all_contacts


def _load_contact_page(url: str) -> str | None:
    """HTML of a contact page, or None if it cannot be read."""
    try:
        response = safe_get(url, timeout=_FETCH_TIMEOUT_SECONDS, max_size_mb=_MAX_CONTACT_PAGE_SIZE_MB)
        return response_text(response) if response and _is_html(response) else None
    except Exception as e:
        logger.warning("Failed to check contact page (%s)", type(e).__name__)
        return None


def _merge_page_contacts(all_contacts: dict, page_html: str | BeautifulSoup, page_url: str) -> None:
    """Add one page's e-mails and phone numbers to the running totals."""
    contact_info = get_text_cleaner().extract_contact_info(page_html)
    for kind, normalize in (("emails", str.lower), ("phones", digits_only)):
        known = {normalize(value) for value in all_contacts[kind]}
        for value in contact_info[kind]:
            if normalize(value) not in known:
                known.add(normalize(value))
                all_contacts[kind].append(value)
    all_contacts["pages_checked"].append(page_url)


def _is_html(response: requests.Response) -> bool:
    """True if the response declares an HTML content type."""
    content_type = response.headers.get("Content-Type", "").lower()
    return "text/html" in content_type or "application/xhtml+xml" in content_type


def _is_plain_text(response: requests.Response) -> bool:
    """True for text files such as a raw README."""
    return response.headers.get("Content-Type", "").lower().startswith(("text/plain", "text/markdown"))


def _is_pdf(response: requests.Response) -> bool:
    """True for a PDF, also if the server only calls it a download."""
    content_type = response.headers.get("Content-Type", "").lower()
    return content_type.startswith((PDF_MIME, "application/octet-stream", "application/x-pdf")) and is_pdf(
        response.content
    )


def _fetch_html_page(url: str, *, allow_pdf: bool = False) -> requests.Response | None:
    """Fetch a URL via safe_get and return the response only if it is HTML or plain text (or PDF, if allowed)."""
    # Fetch with safe_get (includes retry, rate limiting, robots.txt, size limit)
    response = safe_get(url, timeout=_FETCH_TIMEOUT_SECONDS, max_size_mb=_MAX_PAGE_SIZE_MB)

    if response is None:
        logger.warning("Failed to fetch page")  # lgtm[py/clear-text-logging-sensitive-data] - URL omitted
        return None

    # Check content type
    if not _is_html(response) and not _is_plain_text(response) and not (allow_pdf and _is_pdf(response)):
        # lgtm[py/clear-text-logging-sensitive-data] - Not logging content type to avoid false positive
        logger.warning("Unsupported content type detected")
        return None

    return response


def _final_url(response: requests.Response, fallback: str) -> str:
    """URL the response came from after redirects (base for relative links)."""
    final = getattr(response, "url", None)
    return final if isinstance(final, str) and final else fallback


def _build_contact_block(
    emails: list[str],
    phones: list[str],
    phone_limit: int,
    pages_checked: list[str] | None = None,
) -> str | None:
    """Build a formatted contact information block, or None if nothing was found."""
    if not emails and not phones:
        return None

    contact_block = "\n--- Contact Information ---\n"
    if emails:
        # Sanitize emails to prevent XSS
        safe_emails = [sanitize_for_output(email) for email in emails]
        contact_block += "Email: " + ", ".join(safe_emails) + "\n"
    if phones:
        # Sanitize phone numbers to prevent XSS
        safe_phones = [sanitize_for_output(phone) for phone in phones[:phone_limit]]
        contact_block += "Phone: " + ", ".join(safe_phones) + "\n"
    if pages_checked is not None and len(pages_checked) > 1:
        contact_block += f"\n(Found on {len(pages_checked)} pages)"

    return contact_block


def _extract_contact_block(
    url: str, page_html: str | BeautifulSoup, smart_contact_search: bool, links: list[str] | None = None
) -> str | None:
    """Extract contact information from the page (and subpages if smart search)."""
    if smart_contact_search:
        # Use intelligent contact search
        # Reuse the page read_page already fetched instead of loading it again
        all_contacts = search_contact_info(url, max_subpages=_MAX_CONTACT_SUBPAGES, main_html=page_html, links=links)
        return _build_contact_block(
            all_contacts["emails"],
            all_contacts["phones"],
            phone_limit=_MAX_PHONES_SMART,
            pages_checked=all_contacts["pages_checked"],
        )

    # Simple contact extraction
    contact_info = get_text_cleaner().extract_contact_info(page_html)
    return _build_contact_block(
        contact_info["emails"],
        contact_info["phones"],
        phone_limit=_MAX_PHONES_SIMPLE,
    )


def _link_list_block(title: str, links: list[str], limit: int, show_remaining: bool = False) -> str:
    """Bullet list of at most *limit* links under a ``--- title (count) ---`` header.

    The header text is parsed back by core.agent.context_builder; keep it stable.
    """
    block = f"\n--- {title} ({len(links)}) ---\n"
    # Sanitize URLs to prevent XSS in links
    block += "\n".join(f"- {sanitize_for_output(sanitize_url_for_reference(link))}" for link in links[:limit])
    if show_remaining and len(links) > limit:
        block += f"\n... and {len(links) - limit} more"
    return block


def _build_link_blocks(links: list[str]) -> list[str]:
    """Build formatted blocks listing contact subpages and additional subpages."""
    if not links:
        return []

    blocks = []

    # Highlight contact pages
    contact_pages = find_contact_pages(links)
    if contact_pages:
        blocks.append(_link_list_block("Contact Subpages", contact_pages, _MAX_LISTED_CONTACT_PAGES))

    # Show other pages
    contact_set = set(contact_pages)
    other_pages = [link for link in links if link not in contact_set]
    if other_pages:
        blocks.append(
            _link_list_block("Additional Subpages", other_pages, _MAX_LISTED_OTHER_PAGES, show_remaining=True)
        )

    return blocks


def read_page(
    url: str,
    max_length: int = 8000,
    include_links: bool = True,
    smart_contact_search: bool = True,
    include_contact_info: bool = True,
) -> str | None:
    """
    Fetch and extract text content from a web page with contact info and links.

    Args:
        url: URL to fetch
        max_length: Maximum text length (default 8000)
        include_links: Whether to include found links in the output
        smart_contact_search: Whether to search contact pages automatically
        include_contact_info: Whether to append extracted contact blocks

    Returns:
        Extracted text content with contact info and links or None if failed
    """
    logger.info("Reading page")  # lgtm[py/clear-text-logging-sensitive-data] - URL content not logged to avoid leaking data

    # Validate URL (blacklist check)
    if not is_url_not_blacklisted(url):
        logger.warning("URL blocked by blacklist")  # lgtm[py/clear-text-logging-sensitive-data] - URL omitted
        return None

    try:
        response = _fetch_html_page(url, allow_pdf=True)
        if response is None:
            return None

        if (pdf := _is_pdf(response)) or _is_plain_text(response):
            content = pdf_text(response.content, max_length + 1, _PDF_TIMEOUT_SECONDS) if pdf else response_text(response)
            # Cut before the injection patterns run, as for HTML: they are slow on megabytes of text.
            text = redact_urls_in_text(content, for_sharing=True)
            return sanitize_crawled_content_for_llm(text[:max_length + 1], max_length=max_length)

        # One parsed document for links, contacts and text
        soup = parse_html(response_text(response))

        # Relative links resolve against the page's final URL: after a
        # redirect (http://x.de -> https://www.x.de/de/) the requested URL
        # gives wrong links, and the same-domain filter then drops them all.
        base_url = _final_url(response, url)
        needs_links = include_links or (include_contact_info and smart_contact_search)
        links = extract_links(soup, base_url) if needs_links else []

        # Extract contact information
        contact_block = None
        if include_contact_info:
            contact_block = _extract_contact_block(base_url, soup, smart_contact_search, links)

        # Extract text last: clean_html strips navigation (and its links) from the document
        text = get_text_cleaner().clean_html(soup, max_length=None)
        text = redact_urls_in_text(text, for_sharing=True)
        if len(text) > max_length:
            text = text[:max_length] + "..."

        # Sanitize content to prevent prompt injection attacks
        text = sanitize_crawled_content_for_llm(text, max_length=max_length)

        if contact_block:
            text += "\n" + sanitize_crawled_content_for_llm(contact_block, max_length=max_length)

        # List links if requested
        if include_links:
            for link_block in _build_link_blocks(links):
                text += "\n" + sanitize_crawled_content_for_llm(link_block, max_length=max_length)

        logger.info(f"Extracted {len(text)} characters from page")  # lgtm[py/clear-text-logging-sensitive-data] - URL omitted
        return text

    except PdfError as e:
        logger.warning("PDF not readable: %s", e)
        return None
    except requests.RequestException as e:
        logger.error("Failed to read page (%s)", type(e).__name__)  # lgtm[py/clear-text-logging-sensitive-data] - URL omitted
        return None
    except Exception as e:
        logger.error("Unexpected error reading page (%s)", type(e).__name__)  # lgtm[py/clear-text-logging-sensitive-data] - URL omitted
        return None
