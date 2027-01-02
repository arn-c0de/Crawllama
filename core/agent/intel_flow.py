"""Memory intel storage and memory-store context formatting for SearchAgent.

Collaborator of SearchAgent (same pattern as ToolsFlow / OSINTFlow /
ResultFlow / ContextBuilder). The agent and ToolsFlow call the public entry
points (auto_store_intel, memory_store_context) directly; the session comes
from self.agent.
"""
import ipaddress
import logging
import re
from datetime import datetime
from typing import Any

from core.agent.constants import EMAIL_PATTERN
from core.memory.breach import breach_name
from core.memory_store import get_memory_store
from utils.patterns import has_min_phone_digits, keyword_regex

logger = logging.getLogger("crawllama")

# Words signalling "store data from the previous answer" rather than from
# the query itself ("merke dir alle emails", "remember those")
CONTEXT_REFERENCE_KEYWORDS = [
    'alle', 'diese', 'dieses', 'das', 'die', 'those', 'that', 'them', 'all', 'the'
]
# Reference words like "email"/"phone" without an actual value also indicate
# the user wants to store something from the previous answer.
INTEL_REFERENCE_WORDS = ['email', 'phone', 'nummer', 'adresse', 'address']

# Whole words: as substrings "die"/"the"/"all" occur in nearly every sentence
# ("Studie", "other", "small"), which stored the whole previous answer.
_CONTEXT_REFERENCE_RE = keyword_regex(CONTEXT_REFERENCE_KEYWORDS, whole_word=True)
# Plain articles are too common to act as a reference on their own
_WEAK_CONTEXT_REFERENCES = frozenset({'das', 'die', 'the', 'that'})
_STRONG_CONTEXT_REFERENCE_RE = keyword_regex(
    [w for w in CONTEXT_REFERENCE_KEYWORDS if w not in _WEAK_CONTEXT_REFERENCES], whole_word=True
)

# Phone number extraction patterns. The context variant additionally allows
# "/" as separator in local numbers (e.g. "04321/99 00 000").
# Patterns are tried in order and a later match overlapping an earlier one is
# skipped, so "+49 4321 9900 000" is not also stored as "4321 9900 000".
_INTL_PHONE = r'\+\d{1,3}[\s.-]?\d{1,4}[\s.-]?\d{3,4}[\s.-]?\d{3,5}(?:[-]?\d{1,4})?'  # +49 40 822.268-0
_PAREN_PHONE = r'\(\d{3,5}\)[\s.-]?\d{3,4}[\s.-]?\d{3,5}(?:-\d{1,4})?'  # (040) 822268-0
_SLASH_PHONE = r'\d{3,5}/\d{2,4}(?:\s?\d{2,4}){1,3}'  # 04321/99 00 000


def _local_phone(separators: str) -> str:
    """Local number such as "040 822268-0" with the given separator class."""
    # The last group also takes a dotted one: "030.123.456.78" lost its "78"
    return rf'\d{{3,5}}[{separators}]\d{{3,4}}[{separators}]?\d{{3,5}}(?:[-.]?\d{{1,4}})?'


CONTEXT_PHONE_PATTERNS = [_INTL_PHONE, _PAREN_PHONE, _SLASH_PHONE, _local_phone(r'\s/.-')]
QUERY_PHONE_PATTERNS = [_INTL_PHONE, _PAREN_PHONE, _local_phone(r'\s.-')]

# Plain-value memory categories shown after the emails: (store key, header)
_PLAIN_MEMORY_CATEGORIES = (
    ('phones', '📱 Phone numbers'),
    ('ips', '🌐 IP addresses'),
    ('usernames', '👤 Usernames'),
    ('domains', '🔗 Domains'),
)

# Characters of a note shown in the memory context
_NOTE_PREVIEW_CHARS = 100

NOTE_URL_PATTERN = re.compile(r'https?://[^\s<>"\']+')
LOOSE_PHONE_PATTERN = re.compile(r'\+?\d[\d\s.-]{6,}')
_IPV4_CANDIDATE = re.compile(r'(?<![\d.])\d{1,3}(?:\.\d{1,3}){3}(?!\.?\d)')
# IBAN, also a leading part of one: "DE89 3704 0044 0532 0130 00"
_IBAN_CANDIDATE = re.compile(r'\b[A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]{4}){2,7}(?:[ ]?[A-Z0-9]{1,3})?\b')
# A label in front of a digit run that names it as something else than a phone
# number: "Bestellung 4711-2024-00815", "order no. ...", "Version ...". German
# compounds need their number word, since "Kundenservice 030 ..." is a phone.
_NON_PHONE_LABEL = re.compile(
    r'(?:\b(?:version|build|release|tracking|serial|sku|isbn|iban|aktenzeichen)'
    r'(?:[\s-]+(?:number|num|no|nr|id))?'
    r'|\b(?:order|invoice|ticket|reference|ref|bestellung|rechnung|auftrag|sendung|vorgang'
    r'|customer|account|contract|case|item|article)[\s-]+(?:number|num|no|nr|id)'
    r'|\b(?:bestell|rechnungs|auftrags|kunden|artikel|sendungs|versions|serien|vertrags|konto|steuer|vorgangs|ticket)'
    r'-?(?:nummer|nr|id)'
    r')[\s.:#]*$',
    re.IGNORECASE,
)
# A department in front of digits names an identifier ("Bestellung 4711-2024-00815")
# unless the digits have the shape of a phone number ("Fragen zur Rechnung: 030 1234567").
_DEPARTMENT_LABEL = re.compile(
    r'\b(?:order|invoice|ticket|reference|ref|bestellung|rechnung|auftrag|sendung|vorgang)[\s.:#]*$',
    re.IGNORECASE,
)
# Digits glued to a word are part of an identifier: "RE-2024-001234", "AB123 456 7890"
_ATTACHED_BEFORE = re.compile(r'(?:[^\W\d_][-_]?|[\d#])$')
# ... unless that word announces a phone number: "Tel030 1234567", "Fax-030 ..."
_PHONE_WORD_BEFORE = re.compile(r'\b(?:tel|telefon|phone|fon|fax|mobil|mobile|handy)[-_.:]?$', re.IGNORECASE)


def _non_phone_spans(text: str) -> list[tuple[int, int]]:
    """Spans of URLs, IBANs and IPv4 addresses: digit groups inside them are no phone numbers.

    "192.168.100.200" was stored as the phone number "192.168.100", and so
    was the item number in a link of the previous answer.
    """
    spans = [match.span() for match in NOTE_URL_PATTERN.finditer(text)]
    spans.extend(match.span() for match in _IBAN_CANDIDATE.finditer(text))
    for match in _IPV4_CANDIDATE.finditer(text):
        try:
            ipaddress.IPv4Address(match.group())
        except ValueError:
            continue  # e.g. "030.123.456.78": a dotted phone number
        spans.append(match.span())
    return spans


def _is_other_number(text: str, start: int, end: int) -> bool:
    """True if the digits at ``text[start:end]`` belong to an identifier, not a phone number.

    Auto-store keeps what it finds, so an order number or a version stored
    as somebody's phone number stays in the memory store.
    """
    number = text[start:end]
    if number.startswith(('+', '(')):
        return False  # international and "(030) ..." spellings are never identifiers
    before = text[max(0, start - 40):start]
    if _ATTACHED_BEFORE.search(before) and not _PHONE_WORD_BEFORE.search(before):
        return True
    if _NON_PHONE_LABEL.search(before):
        return True
    if _DEPARTMENT_LABEL.search(before) and not number.startswith('0'):
        return True
    return text[end:end + 1].isalnum()


def _store_metadata(source: str) -> dict[str, str]:
    """Metadata of an auto-stored item: where it came from and when."""
    return {'source': source, 'timestamp': datetime.now().isoformat()}


def _try_store(store_method, value: str, **kwargs) -> bool:
    """Store one item; a rejected item (quota/validation) must not stop the rest."""
    try:
        return bool(store_method(value, **kwargs))
    except ValueError as e:
        logger.warning(f"Skipped storing item: {e}")
        return False


class MemoryIntelFlow:
    """Store OSINT intel into the memory store and format it back into context."""

    def __init__(self, agent):
        self.agent = agent

    def auto_store_intel(self, query: str) -> None:
        """
        Automatically extract and store emails, phones, URLs from query.

        Args:
            query: User query containing intel to store
        """
        try:
            memory = get_memory_store()
            query_lower = query.lower()
            stored_count = 0

            # Check if user wants to store URLs as notes
            store_urls_as_notes = 'notes' in query_lower or 'notiz' in query_lower

            if self._wants_store_from_context(query) and self.agent.session.conversation_history:
                last_response = self.agent.session.conversation_history[-1].get('response', '')
                stored_count += self._store_intel_from_text(
                    memory,
                    last_response,
                    source='context',
                    phone_patterns=CONTEXT_PHONE_PATTERNS,
                    store_urls_as_notes=store_urls_as_notes,
                )

            # Extract directly from query
            stored_count += self._store_intel_from_text(
                memory,
                query,
                source='user_query',
                phone_patterns=QUERY_PHONE_PATTERNS,
            )

            if stored_count > 0:
                logger.info(f"✅ Auto-stored {stored_count} intelligence items from query")
            else:
                logger.debug("No intelligence items found to store")

        except Exception as e:
            logger.error(f"Failed to auto-store intel: {e}", exc_info=True)

    @staticmethod
    def _wants_store_from_context(query: str) -> bool:
        """Check if the user wants to store intel from the previous answer."""
        query_lower = query.lower()

        # A value in the query is what the user wants stored ("remember the
        # email max@firma.de"): the previous answer must not be swept as well.
        if EMAIL_PATTERN.findall(query) or LOOSE_PHONE_PATTERN.findall(query):
            return False

        # "merke die email" / "remember the phone" without an actual value
        # indicates the user wants to store from context
        if any(word in query_lower for word in INTEL_REFERENCE_WORDS):
            return True

        # Pronouns like "alle", "diese", "those" point at previous output
        if _STRONG_CONTEXT_REFERENCE_RE.search(query_lower):
            return True

        # Articles ("das", "die", "the", "that") occur in ordinary questions
        # that merely start with a store verb ("Remember when the Berlin wall
        # fell?", "Speicher im Handy erweitern, wie geht das?"). They only
        # refer to the previous answer when they end a short command:
        # "merke dir das", "remember that".
        words = re.findall(r"\w+", query_lower)
        return len(words) <= 4 and bool(words) and words[-1] in _WEAK_CONTEXT_REFERENCES

    def _store_intel_from_text(
        self,
        memory,
        text: str,
        source: str,
        phone_patterns: list[str],
        store_urls_as_notes: bool = False,
    ) -> int:
        """Extract and store URLs, emails, and phones from a text. Returns the count."""
        stored_count = 0

        if store_urls_as_notes:
            stored_count += self._store_urls_as_notes(memory, text, source)

        for email in EMAIL_PATTERN.findall(text):
            if _try_store(memory.remember_email, email, metadata=_store_metadata(source)):
                # Email is already sanitized in memory.remember_email() logging
                stored_count += 1

        stored_count += self._store_phones(memory, text, phone_patterns, source)
        return stored_count

    @staticmethod
    def _store_urls_as_notes(memory, text: str, source: str) -> int:
        """Store all URLs found in the text as notes. Returns the count."""
        stored_count = 0
        for url in NOTE_URL_PATTERN.findall(text):
            if _try_store(memory.add_note, f"URL: {url}", metadata=_store_metadata(source)):
                logger.info("Auto-stored URL as note")  # lgtm[py/clear-text-logging-sensitive-data] - URL omitted to avoid logging content
                stored_count += 1
        return stored_count

    @staticmethod
    def _extract_phones(text: str, phone_patterns: list[str]) -> list[str]:
        """Phone numbers in ``text``: no overlapping fragments, no duplicates."""
        taken = _non_phone_spans(text)
        phones: list[str] = []
        for pattern in phone_patterns:
            for match in re.finditer(pattern, text):
                start, end = match.span()
                if any(start < t_end and t_start < end for t_start, t_end in taken):
                    continue  # part of a number an earlier pattern already took
                taken.append((start, end))
                if _is_other_number(text, start, end):
                    continue
                phone = match.group().strip()
                # Only keep it if it looks like a real phone (at least 6 digits)
                if has_min_phone_digits(phone) and phone not in phones:
                    phones.append(phone)
        return phones

    @classmethod
    def _store_phones(cls, memory, text: str, phone_patterns: list[str], source: str) -> int:
        """Store phone numbers matching any of the patterns. Returns the count."""
        stored_count = 0
        for phone in cls._extract_phones(text, phone_patterns):
            if _try_store(memory.remember_phone, phone, metadata=_store_metadata(source)):
                # Phone is already sanitized in memory.remember_phone() logging
                stored_count += 1
        return stored_count

    def memory_store_context(self) -> str:
        """
        Get formatted context from Memory Store.

        Returns:
            Formatted string with all stored intelligence
        """
        try:
            memory = get_memory_store()
            summary = memory.get_summary()

            if summary['total_entries'] == 0:
                return "💾 Memory Store: No entries saved."

            context_parts = ["💾 Stored Information (Memory Store):"]
            context_parts.extend(self._format_memory_emails(memory, summary))
            for key, header in _PLAIN_MEMORY_CATEGORIES:
                context_parts.extend(self._format_memory_category(memory, summary, key, header))
            context_parts.extend(self._format_memory_notes(memory, summary))

            return "\n".join(context_parts)

        except Exception as e:
            logger.error(f"Failed to get memory store context: {e}", exc_info=True)
            return "💾 Memory Store: Error retrieving data."

    def _format_memory_emails(self, memory, summary: dict[str, Any]) -> list[str]:
        """Format the email section including breach status (max 10 entries)."""
        return self._format_memory_category(
            memory, summary, 'emails', "📧 Email addresses", format_item=self._format_email_entry
        )

    @staticmethod
    def _format_email_entry(item: dict[str, Any]) -> str:
        """Format one stored email with its breach status, if available."""
        email_display = f"  • {item['value']}"

        breach_data = item.get('metadata', {}).get('breach_data', {})
        if not breach_data:
            return email_display

        hibp = breach_data.get('hibp') or {}
        if not hibp.get('pwned'):
            vuln = breach_data.get('vulnerability') or {}
            if vuln.get('vulnerable'):
                return email_display + " ⚠️ EXPOSED"
            if hibp.get('inconclusive') or vuln.get('inconclusive') or not hibp or breach_data.get('inconclusive'):
                return email_display + " ❔ UNKNOWN"
            if hibp.get('sources_failed') or vuln.get('sources_failed'):
                return email_display + " ❔ NO HITS (incomplete)"
            return email_display + " ✅ CLEAN"

        breach_count = hibp.get('breach_count', 0)
        severity = (hibp.get('severity') or 'unknown').upper()
        email_display += f" ⚠️ COMPROMISED ({breach_count} breaches, {severity})"

        breaches = hibp.get('breaches', [])
        if breaches:
            breach_names = [breach_name(b) for b in breaches[:3]]
            email_display += f"\n      Breaches: {', '.join(breach_names)}"
            if len(breaches) > 3:
                email_display += f" (+{len(breaches)-3} more)"

        return email_display

    @staticmethod
    def _format_memory_category(
        memory,
        summary: dict[str, Any],
        key: str,
        header: str,
        max_items: int = 10,
        format_item=None,
    ) -> list[str]:
        """Format one memory category: header, up to *max_items* entries, overflow line.

        Entries are rendered by ``format_item(entry)``; the default shows the
        plain stored value (phones, ips, ...).
        """
        count = summary[key]
        if count == 0:
            return []

        lines = [f"\n{header} ({count}):"]
        lines.extend(
            format_item(item) if format_item else f"  • {item['value']}"
            for item in memory.data.get(key, [])[:max_items]
        )
        if count > max_items:
            lines.append(f"  ... and {count - max_items} more")
        return lines

    @staticmethod
    def _format_note_entry(item: dict[str, Any]) -> str:
        """One stored note; "..." only marks a note that was cut."""
        text = item.get('text', '')
        return f"  • {text[:_NOTE_PREVIEW_CHARS]}{'...' if len(text) > _NOTE_PREVIEW_CHARS else ''}"

    @staticmethod
    def _format_memory_notes(memory, summary: dict[str, Any]) -> list[str]:
        """Format the notes section (max 5 entries, truncated content)."""
        return MemoryIntelFlow._format_memory_category(
            memory, summary, 'notes', "📝 Notes", max_items=5,
            format_item=MemoryIntelFlow._format_note_entry,
        )
