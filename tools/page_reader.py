"""Web page content extraction and parsing."""
import logging
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

# The sanitizers moved to utils.content_sanitizer; they stay importable from here.
from utils.content_sanitizer import (
    filter_prompt_injection,  # noqa: F401 - re-exported
    sanitize_crawled_content_for_llm,
    sanitize_for_output,
)
from utils.domain_blacklist import is_url_not_blacklisted
from utils.patterns import HTML_PARSER
from utils.safe_fetch import safe_get
from utils.text_cleaner import get_text_cleaner

logger = logging.getLogger("crawllama")

# Fetch limits (seconds / MB) per kind of page
_FETCH_TIMEOUT_SECONDS = 10
_MAX_PAGE_SIZE_MB = 20
_MAX_CONTACT_PAGE_SIZE_MB = 10

# Caps on what read_page appends to the page text
_MAX_CONTACT_SUBPAGES = 3
_MAX_PHONES_SMART = 5
_MAX_PHONES_SIMPLE = 3
_MAX_LISTED_CONTACT_PAGES = 10
_MAX_LISTED_OTHER_PAGES = 15

# Fragment keywords that make an anchor link worth keeping
_IMPORTANT_ANCHORS = ('kontakt', 'contact', 'about', 'uber', 'impressum', 'datenschutz', 'privacy')

# Path/query/fragment keywords that mark a potential contact page
_CONTACT_KEYWORDS = (
    'kontakt', 'contact', 'impressum', 'imprint',
    'about', 'uber', 'über', 'datenschutz', 'privacy',
    'anfahrt', 'location', 'team', 'unternehmen', 'company',
)


def extract_links(html: str, base_url: str) -> list[str]:
    """
    Extract all links from HTML content, including important anchor links.

    Args:
        html: HTML content
        base_url: Base URL for resolving relative links

    Returns:
        List of absolute URLs
    """
    # SECURITY: see HTML_PARSER (no XXE, linear-time on hostile markup)
    soup = BeautifulSoup(html, HTML_PARSER)
    links = []
    base_domain = urlparse(base_url).netloc

    for link in soup.find_all("a", href=True):
        href = link.get("href")
        # Convert relative URLs to absolute
        absolute_url = urljoin(base_url, href)

        # Only include links from the same domain
        if urlparse(absolute_url).netloc == base_domain:
            # Keep important anchor links, remove others
            if "#" in absolute_url:
                parts = absolute_url.split("#")
                anchor = parts[1].lower() if len(parts) > 1 else ""
                if not any(keyword in anchor for keyword in _IMPORTANT_ANCHORS):
                    absolute_url = parts[0]

            if absolute_url and absolute_url not in links:
                links.append(absolute_url)

    return links


def find_contact_pages(links: list[str]) -> list[str]:
    """
    Filter links to find potential contact pages.

    Args:
        links: List of URLs

    Returns:
        List of potential contact page URLs
    """
    contact_pages = []
    for link in links:
        # Path, query and fragment only: on "kontakt-mueller.de" or
        # "company.com" the domain matched and EVERY link became a contact page.
        parsed = urlparse(link)
        target = f"{parsed.path}?{parsed.query}#{parsed.fragment}".lower()
        if any(keyword in target for keyword in _CONTACT_KEYWORDS):
            contact_pages.append(link)

    return contact_pages


def search_contact_info(url: str, max_subpages: int = _MAX_CONTACT_SUBPAGES, main_html: str | None = None) -> dict:
    """
    Intelligently search for contact information on a website.

    Searches main page and relevant subpages (kontakt, impressum, etc.)

    Args:
        url: Main URL to search
        max_subpages: Maximum number of subpages to check (default 3)
        main_html: HTML of ``url`` if the caller already fetched it (no second
            request; ``url`` should then be the final URL after redirects)

    Returns:
        Dictionary with all found contact information
    """
    logger.info("Searching contact info")  # lgtm[py/clear-text-logging-sensitive-data] - URL omitted

    all_contacts = {
        "emails": set(),
        "phones": set(),
        "pages_checked": []
    }

    # Check main page first
    try:
        if main_html is None:
            response = _fetch_html_page(url)
            if response is not None:
                main_html = response.text
                url = _final_url(response, url)
        if main_html is not None:
            _merge_page_contacts(all_contacts, main_html, url)

            # Extract and filter links
            links = extract_links(main_html, url)
            contact_pages = find_contact_pages(links)

            logger.info(f"Found {len(contact_pages)} potential contact pages")

            # Check contact pages
            for contact_url in contact_pages[:max_subpages]:
                try:
                    logger.info("Checking contact page")  # lgtm[py/clear-text-logging-sensitive-data] - URL omitted
                    subpage_response = safe_get(
                        contact_url, timeout=_FETCH_TIMEOUT_SECONDS, max_size_mb=_MAX_CONTACT_PAGE_SIZE_MB
                    )
                    if subpage_response:
                        if not _is_html(subpage_response):
                            continue
                        _merge_page_contacts(all_contacts, subpage_response.text, contact_url)
                except Exception as e:
                    logger.warning(f"Failed to check contact page: {e}")  # lgtm[py/clear-text-logging-sensitive-data] - URL omitted

    except Exception as e:
        logger.error(f"Failed to search contact info: {e}")

    # Convert sets to lists
    all_contacts["emails"] = list(all_contacts["emails"])
    all_contacts["phones"] = list(all_contacts["phones"])

    logger.info(f"Total found: {len(all_contacts['emails'])} emails, {len(all_contacts['phones'])} phones")

    return all_contacts


def _merge_page_contacts(all_contacts: dict, page_html: str, page_url: str) -> None:
    """Add one page's e-mails and phone numbers to the running totals."""
    contact_info = get_text_cleaner().extract_contact_info(page_html)
    all_contacts["emails"].update(contact_info["emails"])
    all_contacts["phones"].update(contact_info["phones"])
    all_contacts["pages_checked"].append(page_url)


def _is_html(response: requests.Response) -> bool:
    """True if the response declares an HTML content type."""
    return "text/html" in response.headers.get("Content-Type", "")


def _fetch_html_page(url: str) -> requests.Response | None:
    """Fetch a URL via safe_get and return the response only if it is HTML."""
    # Fetch with safe_get (includes retry, rate limiting, robots.txt, size limit)
    response = safe_get(url, timeout=_FETCH_TIMEOUT_SECONDS, max_size_mb=_MAX_PAGE_SIZE_MB)

    if response is None:
        logger.warning("Failed to fetch page")  # lgtm[py/clear-text-logging-sensitive-data] - URL omitted
        return None

    # Check content type
    if not _is_html(response):
        # lgtm[py/clear-text-logging-sensitive-data] - Not logging content type to avoid false positive
        logger.warning("Non-HTML content type detected")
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


def _extract_contact_block(url: str, page_html: str, smart_contact_search: bool) -> str | None:
    """Extract contact information from the page (and subpages if smart search)."""
    if smart_contact_search:
        # Use intelligent contact search
        # Reuse the page read_page already fetched instead of loading it again
        all_contacts = search_contact_info(url, max_subpages=_MAX_CONTACT_SUBPAGES, main_html=page_html)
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
    block += "\n".join(f"- {sanitize_for_output(link)}" for link in links[:limit])
    if show_remaining and len(links) > limit:
        block += f"\n... and {len(links) - limit} more"
    return block


def _build_link_blocks(page_html: str, url: str) -> list[str]:
    """Build formatted blocks listing contact subpages and additional subpages."""
    links = extract_links(page_html, url)
    if not links:
        return []

    blocks = []

    # Highlight contact pages
    contact_pages = find_contact_pages(links)
    if contact_pages:
        blocks.append(_link_list_block("Contact Subpages", contact_pages, _MAX_LISTED_CONTACT_PAGES))

    # Show other pages
    other_pages = [link for link in links if link not in contact_pages]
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
        response = _fetch_html_page(url)
        if response is None:
            return None

        # Extract text
        text = get_text_cleaner().clean_html(response.text, max_length=max_length)

        # Sanitize content to prevent prompt injection attacks
        text = sanitize_crawled_content_for_llm(text, max_length=max_length)

        # Relative links resolve against the page's final URL: after a
        # redirect (http://x.de -> https://www.x.de/de/) the requested URL
        # gives wrong links, and the same-domain filter then drops them all.
        base_url = _final_url(response, url)

        # Extract contact information
        if include_contact_info:
            contact_block = _extract_contact_block(base_url, response.text, smart_contact_search)
            if contact_block:
                text += "\n" + sanitize_crawled_content_for_llm(contact_block, max_length=max_length)

        # Extract links if requested
        if include_links:
            for link_block in _build_link_blocks(response.text, base_url):
                text += "\n" + sanitize_crawled_content_for_llm(link_block, max_length=max_length)

        logger.info(f"Extracted {len(text)} characters from page")  # lgtm[py/clear-text-logging-sensitive-data] - URL omitted
        return text

    except requests.RequestException as e:
        logger.error(f"Failed to read page: {e}")  # lgtm[py/clear-text-logging-sensitive-data] - URL omitted
        return None
    except Exception as e:
        logger.error(f"Unexpected error reading page: {e}")  # lgtm[py/clear-text-logging-sensitive-data] - URL omitted
        return None
