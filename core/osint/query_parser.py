"""OSINT Query Parser for advanced search operators.

Supports operators like:
- site:example.com
- inurl:admin
- intext:"confidential"
- intitle:"index of"
- filetype:pdf
- email:test@example.com
- phone:"+49 123 456789"
- company-history:"Example Corp" from:2015 to:2026
- archive-coverage:"Example Corp"
"""

import logging
import re
from dataclasses import dataclass, field

from core.memory.constants import BY_NAME

logger = logging.getLogger("crawllama")
_RECALL_CATEGORIES = "|".join(map(re.escape, BY_NAME))

# An address after "email:". Unlike utils.patterns.EMAIL_RE, which finds plain
# addresses in any text, this never starts inside an address: "o'neil@x.com"
# must not become neil@x.com, somebody else's. Also takes umlaut domains.
_EMAIL_VALUE_RE = re.compile(
    r"""[^\s@,;:<>()"'][^\s@,;:<>()"]{0,63}@(?:[\w-]{1,63}\.){1,10}(?:xn--[\w-]{1,59}|[^\W\d_]{2,63})(?![\w-])"""
)
# One phone number, quoted or as digits and separators with an optional extension
_PHONE_NUMBER = r'(?:"[^"]+"|[+(]?\d[\d\s/().-]*\d(?:\s*(?:ext(?:ension)?\.?|x|#)\s*\d+)?)'
# Between two numbers; without comma only in front of an international prefix
_PHONE_SEPARATOR = r'(?:\s*[,;]\s*|\s+(?=\+))'
_IPV4_WITH_PORT = re.compile(r'(\d{1,3}(?:\.\d{1,3}){3}):\d+')
_IP_LIKE = r'["\[]?(?:\d{1,3}(?:\.\d{1,3}){3}|[0-9a-f]*:[0-9a-f:]*:[0-9a-f.:]*)[^\s,;]*'

# Mail providers: an address there is never published on the provider's own
# site, so "site:gmail.com" would only filter out every useful result.
FREEMAIL_DOMAINS = frozenset({
    "gmail.com", "googlemail.com", "yahoo.com", "yahoo.de", "hotmail.com", "hotmail.de",
    "outlook.com", "outlook.de", "live.com", "live.de", "msn.com", "icloud.com", "me.com",
    "aol.com", "gmx.de", "gmx.net", "gmx.at", "gmx.ch", "web.de", "t-online.de",
    "freenet.de", "posteo.de", "mailbox.org", "proton.me", "protonmail.com", "pm.me",
    "tutanota.com", "tuta.io", "yandex.com", "yandex.ru", "mail.ru", "zoho.com",
})

# Operator fields shown by SearchQuery.__repr__ when set: (field, quote value)
_REPR_OPERATOR_FIELDS = (
    ('site', False),
    ('inurl', False),
    ('intext', True),
    ('intitle', True),
    ('filetype', False),
    ('email', False),
    ('phone', True),
    ('domain', False),
    ('ip', False),
    ('username', False),
    ('company_history', True),
    ('archive_coverage', True),
    ('year_from', False),
    ('year_to', False),
    ('country', False),
    ('lang', False),
    ('region', False),
    ('exclude', False),
)


@dataclass
class SearchQuery:
    """Parsed search query with operators."""
    text: str  # Remaining search text
    site: str | None = None
    inurl: str | None = None
    intext: str | None = None
    intitle: str | None = None
    filetype: str | None = None
    email: str | None = None
    phone: str | None = None
    domain: str | None = None
    ip: str | None = None
    username: str | None = None
    company_history: str | None = None
    archive_coverage: str | None = None
    year_from: int | None = None  # only with company_history
    year_to: int | None = None
    country: str | None = None
    lang: str | None = None
    region: str | None = None
    exclude: list[str] = field(default_factory=list)
    raw_query: str = ""  # Original query

    # Multiple targets support
    emails: list[str] = field(default_factory=list)
    phones: list[str] = field(default_factory=list)
    ips: list[str] = field(default_factory=list)
    domains: list[str] = field(default_factory=list)
    usernames: list[str] = field(default_factory=list)

    # Memory operations
    remember_type: str | None = None  # email, phone, ip, username, domain, note
    remember_value: str | None = None
    recall_category: str | None = None  # emails, phones, ips, usernames, domains, notes, all, search
    recall_query: str | None = None
    forget_type: str | None = None  # email, phone, ip, username, domain, note, category, all
    forget_value: str | None = None

    def __repr__(self):
        parts = [f"text='{self.text}'"]
        for name, quoted in _REPR_OPERATOR_FIELDS:
            value = getattr(self, name)
            if value:
                parts.append(f"{name}='{value}'" if quoted else f"{name}={value}")
        return f"SearchQuery({', '.join(parts)})"


def _cut(text: str, match: re.Match) -> str:
    """Remove exactly the matched span: str.replace also removed the same
    text inside other words ("site:a" inside "website:a.com")."""
    return text[:match.start()] + " " + text[match.end():]


class OSINTQueryParser:
    """Parse OSINT search queries with operators."""

    # Operator patterns (matched case-insensitively, like the routing in
    # core.agent.constants.has_osint_operators). ``(?<![\w-])`` keeps operators from matching inside
    # other words (``ip:`` in ``zip:``, ``site:`` in ``website:``).
    OPERATORS = {
        'site': r'(?<![\w-])site:([^\s]+)',
        'inurl': r'(?<![\w-])inurl:([^\s]+)',
        'intext': r'(?<![\w-])intext:(?:"([^"]+)"|([^\s]+))',
        'intitle': r'(?<![\w-])intitle:(?:"([^"]+)"|([^\s]+))',
        'filetype': r'(?<![\w-])filetype:([^\s]+)',
        'email': (
            r'(?<![\w-])email:(.+?)(?=\s(?:site:|inurl:|intext:|intitle:|filetype:|phone:|domain:|ip:|'
            r'username:|country:|lang:|region:|phonenumber:|remember\s|recall\b|forget\s)|$)'
        ),  # Support multiple emails without swallowing following operators
        # Quoted, or digits/separators only so following operators are not swallowed
        'phone': rf'(?<![\w-])(?:phone|phonenumber):\s*({_PHONE_NUMBER}(?:{_PHONE_SEPARATOR}{_PHONE_NUMBER})*)',
        # A space may follow the colon if the value is recognizable (see has_osint_operators)
        'domain': r'(?<![\w-])domain:(?:\s+(?=[^\s.]+\.\w))?([^\s,;]+(?:\s*[,;]\s*[^\s.,;]+\.[^\s,;]+)*)[,;]*',
        # Several addresses, or one value of any form that the lookup then rejects
        'ip': rf'(?<![\w-])ip:(?:\s*({_IP_LIKE}(?:\s*[,;]\s*{_IP_LIKE})*)|([^\s]+))',
        # A list only up to the end or the next operator: "username:bob, please check" names one
        'username': (
            r'(?<![\w-])username:(?:(?<=^username:)\s+(?=\S+$))?'
            r'([^\s,;]+(?:(?:\s*[,;]\s*[^\s,;:]+)+(?=\s*$|\s+\w+:))?)[,;]*'
        ),
        'company_history': r'(?<![\w-])company-history:(?:"([^"]+)"|([^\s"]+))',
        'archive_coverage': r'(?<![\w-])archive-coverage:(?:"([^"]+)"|([^\s"]+))',
        'year_from': r'(?<![\w-])from:(\d{4})(?!\S)',
        'year_to': r'(?<![\w-])to:(\d{4})(?!\S)',
        'country': r'(?<![\w-])country:([^\s]+)',
        'lang': r'(?<![\w-])lang:([^\s]+)',
        'region': r'(?<![\w-])region:([^\s]+)',
        'exclude': r'(?<!\S)-([^\s]+)',
        # Memory operators: notes take the rest of the query, other types one token
        'remember': rf'(?<!\S)remember\s+(\w+):(?:(?<=note:)(.+)$|((?<=phone:){_PHONE_NUMBER}|"[^"]+"|\S+))',
        # Only a whole-query command with a known category: "toyota recalled
        # cars" and "Recall election results 2024" are searches, not commands
        'recall': (
            rf'^\s*recall(?:\s+({_RECALL_CATEGORIES}|all))?'
            r'(?:\s+search:(.+))?\s*$'
        ),
        'forget': rf'(?<!\S)forget\s+(\w+):(?:(?<=note:)(.+)$|((?<=phone:){_PHONE_NUMBER}|"[^"]+"|\S+))'
    }

    # Compiled once, case-insensitive ("Site:", "EMAIL:" are operators too)
    _COMPILED_OPERATORS = {name: re.compile(p, re.IGNORECASE) for name, p in OPERATORS.items()}

    # Pattern to detect multiple emails/phones in text
    EMAIL_PATTERN = _EMAIL_VALUE_RE

    def __init__(self):
        """Initialize query parser."""
        logger.info("OSINT Query Parser initialized")

    def parse(self, query: str) -> SearchQuery:
        """
        Parse query string into structured search.

        Args:
            query: Raw search query

        Returns:
            SearchQuery object with parsed operators

        Examples:
            >>> parser = OSINTQueryParser()
            >>> q = parser.parse('site:github.com inurl:python "machine learning"')
            >>> print(q.site)
            'github.com'
            >>> print(q.text)
            '"machine learning"'

            >>> q = parser.parse('email:test@example.com site:linkedin.com')
            >>> print(q.email)
            'test@example.com'
        """
        remaining = query.strip()
        parsed = SearchQuery(text="", raw_query=query)

        # IMPORTANT: Parse memory operators FIRST (forget, remember, recall)
        # These need priority because they can contain other operator keywords like "email:" or "phone:"
        remaining = self._extract_memory_operators(parsed, remaining)
        remaining = self._extract_history_operators(parsed, remaining)

        remaining = self._extract_plain_operator(parsed, 'site', remaining)
        remaining = self._extract_plain_operator(parsed, 'inurl', remaining)
        remaining = self._extract_quoted_operator(parsed, 'intext', remaining)
        remaining = self._extract_quoted_operator(parsed, 'intitle', remaining)
        remaining = self._extract_plain_operator(parsed, 'filetype', remaining)
        remaining = self._extract_email_operator(parsed, remaining)
        remaining = self._extract_phone_operator(parsed, remaining)
        remaining = self._extract_plain_operator(parsed, 'domain', remaining)
        remaining = self._extract_ip_operator(parsed, remaining)
        remaining = self._extract_plain_operator(parsed, 'username', remaining)
        # Quotes and list commas are not part of the value, "@" is not part of a username
        parsed.domains = self._split_list(parsed.domain)
        parsed.domain = parsed.domains[0] if parsed.domains else None
        parsed.usernames = [name for item in self._split_list(parsed.username) if (name := item.removeprefix('@'))]
        parsed.username = parsed.usernames[0] if parsed.usernames else None
        remaining = self._extract_plain_operator(parsed, 'country', remaining)
        remaining = self._extract_plain_operator(parsed, 'lang', remaining)
        # Explicit DDGS region operator
        remaining = self._extract_plain_operator(parsed, 'region', remaining)
        remaining = self._extract_exclusions(parsed, remaining)

        # Clean up remaining text
        parsed.text = ' '.join(remaining.split()).strip()

        return parsed

    def _search_operator(self, name: str, text: str) -> re.Match | None:
        """Search ``text`` for operator ``name`` (case-insensitive)."""
        return self._COMPILED_OPERATORS[name].search(text)

    def _extract_typed_memory_operator(self, name: str, remaining: str) -> tuple[str | None, str | None, str]:
        """Extract ``remember type:value`` / ``forget type:value``.

        Returns (lower-cased type, value, remaining text); type and value are
        None when the operator is absent.
        """
        match = self._search_operator(name, remaining)
        if not match:
            return None, None, remaining
        value = match.group(2).strip() if match.group(2) else match.group(3).strip().strip('"')
        return match.group(1).lower(), value, _cut(remaining, match)

    def _extract_memory_operators(self, parsed: SearchQuery, remaining: str) -> str:
        """Extract memory operators (remember, recall, forget) from the query."""
        # Remember
        # type: email, phone, ip, username, category, note
        remember_type, remember_value, remaining = self._extract_typed_memory_operator('remember', remaining)
        if remember_type:
            parsed.remember_type, parsed.remember_value = remember_type, remember_value

        # Recall
        recall_match = self._search_operator('recall', remaining)
        if recall_match:
            category = recall_match.group(1).lower() if recall_match.group(1) else 'all'
            # "recall email" means the emails category
            parsed.recall_category = category if category == 'all' else BY_NAME[category].plural
            parsed.recall_query = recall_match.group(2).strip() if recall_match.group(2) else None
            remaining = _cut(remaining, recall_match)

        # Forget
        # type: email, phone, ip, username, domain, note, category, all
        forget_type, forget_value, remaining = self._extract_typed_memory_operator('forget', remaining)
        if forget_type:
            parsed.forget_type, parsed.forget_value = forget_type, forget_value

        return remaining

    def _extract_history_operators(self, parsed: SearchQuery, remaining: str) -> str:
        """Extract the archive lookups. "from:" and "to:" are ordinary words without them."""
        remaining = self._extract_quoted_operator(parsed, 'company_history', remaining)
        remaining = self._extract_quoted_operator(parsed, 'archive_coverage', remaining)
        if parsed.company_history:
            for name in ('year_from', 'year_to'):
                match = self._search_operator(name, remaining)
                if match:
                    setattr(parsed, name, int(match.group(1)))
                    remaining = _cut(remaining, match)
        return remaining

    def _extract_plain_operator(self, parsed: SearchQuery, name: str, remaining: str) -> str:
        """Extract an operator with a single unquoted value (e.g. site:example.com)."""
        match = self._search_operator(name, remaining)
        if not match:
            return remaining

        setattr(parsed, name, match.group(1))
        return _cut(remaining, match)

    def _extract_quoted_operator(self, parsed: SearchQuery, name: str, remaining: str) -> str:
        """Extract an operator that supports quoted or unquoted values (intext, intitle)."""
        match = self._search_operator(name, remaining)
        if not match:
            return remaining

        # Handle both quoted and unquoted values
        setattr(parsed, name, match.group(1) or match.group(2))
        return _cut(remaining, match)

    def _extract_email_operator(self, parsed: SearchQuery, remaining: str) -> str:
        """Extract the email operator, supporting multiple emails in one value."""
        email_match = self._search_operator('email', remaining)
        if not email_match:
            return remaining

        email_string = email_match.group(1)
        # Extract all emails from the string
        emails = self.EMAIL_PATTERN.findall(email_string)
        if emails:
            parsed.email = emails[0]  # Keep first for backward compatibility
            parsed.emails = emails
            # Cut only up to the last address: free text and exclusions after
            # it ("email:a@b.com researcher -spam") still belong to the query.
            last = list(self.EMAIL_PATTERN.finditer(email_string))[-1]
            end = email_match.start(1) + last.end()
            # Closing quote or bracket and punctuation of the address itself
            tail = re.sub(r'^["\'>,;.)\s]+(?=\s|$)', '', remaining[end:]).lstrip(" ,;")
            return f"{remaining[:email_match.start()]} {tail}"
        # Single email without proper format
        parsed.email = email_string.strip()
        parsed.emails = [email_string.strip()]
        return _cut(remaining, email_match)

    def _extract_phone_operator(self, parsed: SearchQuery, remaining: str) -> str:
        """Extract the phone operator, supporting multiple comma/semicolon-separated numbers."""
        phone_match = self._search_operator('phone', remaining)
        if not phone_match:
            return remaining

        # Split by common separators for multiple phones
        numbers = re.split(rf'[,;]|{_PHONE_SEPARATOR}', phone_match.group(1))
        phones = [number for p in numbers if (number := p.strip(' "'))]
        if phones:
            parsed.phone = phones[0]  # Keep first for backward compatibility
            parsed.phones = phones
        return _cut(remaining, phone_match)

    @staticmethod
    def _split_list(values: str | None) -> list[str]:
        """The items of a comma or semicolon separated list, without quotes."""
        return [item for part in re.split(r'[,;]', values or '') if (item := part.strip(' "\''))]

    def _extract_ip_operator(self, parsed: SearchQuery, remaining: str) -> str:
        """Extract the ip operator: one or several addresses, without quotes, brackets and port."""
        match = self._search_operator('ip', remaining)
        if not match:
            return remaining

        ips = []
        for value in re.split(r'[,;]', match.group(1) or match.group(2)):
            value = value.strip(' "\'')
            if value.startswith('['):  # [2001:db8::1]:443
                value = value[1:].partition(']')[0]
            with_port = _IPV4_WITH_PORT.fullmatch(value)
            if with_port:
                value = with_port.group(1)
            if value:
                ips.append(value)
        if ips:
            parsed.ip = ips[0]  # Keep first for backward compatibility
            parsed.ips = ips
        return _cut(remaining, match)

    def _extract_exclusions(self, parsed: SearchQuery, remaining: str) -> str:
        """Extract exclusions (- operator) - ONLY if not part of phone/email operators."""
        # Look for standalone words starting with - (not within phone:... or email:...)
        exclude_pattern = r'\s-(\w+)(?=\s|$)'
        exclude_matches = re.findall(exclude_pattern, remaining)
        if not exclude_matches:
            return remaining

        parsed.exclude = exclude_matches
        # Remove exclusions from remaining text
        for exc in exclude_matches:
            remaining = re.sub(rf'\s-{re.escape(exc)}(?=\s|$)', '', remaining)
        return remaining

    def build_search_query(self, parsed: SearchQuery) -> str:
        """
        Build search engine query from parsed operators.

        Args:
            parsed: SearchQuery object

        Returns:
            Formatted query string for search engines

        Example:
            >>> parser = OSINTQueryParser()
            >>> q = parser.parse('site:github.com python')
            >>> parser.build_search_query(q)
            'site:github.com python'
        """
        parts = []

        # Add operators
        if parsed.site:
            parts.append(f'site:{parsed.site}')
        if parsed.inurl:
            parts.append(f'inurl:{parsed.inurl}')
        if parsed.intext:
            parts.append(f'intext:"{parsed.intext}"')
        if parsed.intitle:
            parts.append(f'intitle:"{parsed.intitle}"')
        if parsed.filetype:
            parts.append(f'filetype:{parsed.filetype}')

        # Add email search (improved query for better results)
        if parsed.email:
            # Search for exact email with quotes for precise matches
            parts.append(f'"{parsed.email}"')
            # Add contact/impressum keywords to find relevant pages
            if '@' in parsed.email:
                domain = parsed.email.rsplit('@', 1)[1].lower()
                if domain and not parsed.site and domain not in FREEMAIL_DOMAINS:
                    # If no site specified, search within that domain
                    parts.append(f'site:{domain}')
                parts.append('(contact OR impressum OR kontakt OR about)')
            else:
                # If just username without @, search for it with email-related terms
                parts.append('email OR contact OR "@"')

        # Add phone search (improved query)
        if parsed.phone:
            # Search for exact phone number with quotes
            parts.append(f'"{parsed.phone}"')
            # Add contact keywords
            parts.append('(contact OR impressum OR kontakt OR phone OR telefon)')

        # Add main text
        if parsed.text:
            parts.append(parsed.text)

        # Add exclusions
        parts.extend(f'-{exc}' for exc in parsed.exclude)

        # Exclude common irrelevant results for email/phone searches
        if parsed.email or parsed.phone:
            parts.append('-"was bedeutet" -"bedeutung" -"定义" -"什么意思"')

        return ' '.join(parts)
