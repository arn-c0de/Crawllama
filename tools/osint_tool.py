"""OSINT Tool for CrawlLama Agent Integration.

Provides unified interface to OSINT features:
- Advanced search operators
- Email intelligence
- Phone intelligence
- Persistent memory store
- AI-powered query enhancement
"""

import ipaddress
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from typing import Any

from core.llm_client import OllamaClient
from core.memory_store import MemoryStore, get_memory_store
from core.model_registry import DEFAULT_OLLAMA_BASE_URL, DEFAULT_OLLAMA_MODEL
from core.ollama_limits import supported_window
from core.osint import (
    DomainIntelligence,
    EmailIntelligence,
    IPIntelligence,
    OSINTCompliance,
    OSINTQueryParser,
    PhoneIntelligence,
    QueryEnhancer,
    SocialIntelligence,
)
from core.osint.module import IntelModule
from tools.osint_formatting import (
    _format_intelligence_sections,
)
from tools.osint_memory_ops import OSINTMemoryOpsMixin
from utils.privacy import redact_email, redact_ip_address, redact_phone_number
from utils.sanitize import sanitize_for_logging

logger = logging.getLogger("crawllama")

# "user: john doe" asks for everything behind the marker, "check user:john" for one
# word. "company profile: history" is prose and has a space behind the colon.
_SOCIAL_QUERY = re.compile(r'\s*(?:username|user|profile|social):(.+)', re.IGNORECASE | re.DOTALL)
_SOCIAL_MARKER = re.compile(r'(?<![\w-])(?:username|user|profile|social):([^\s,;]+)', re.IGNORECASE)


# An unmarked single token that can only be a handle: words joined by "_", or a
# name with a number of two or more digits behind it. Dots, hyphens and a
# single digit are what product names and abbreviations look like.
_UNMARKED_HANDLE = re.compile(
    r'(?=.{3,30}$)(?:[A-Za-z0-9]+(?:_[A-Za-z0-9]+)+|[A-Za-z]{2,}\d{2,})', re.ASCII
)


def _marked_handle(text: str) -> str | None:
    """The username behind a social marker, never a part of an e-mail address."""
    match = _SOCIAL_QUERY.match(text) or _SOCIAL_MARKER.search(text)
    handle = match.group(1).strip().lstrip('@') if match else ''
    return handle if handle and '@' not in handle else None


def _reusable(value: str | None, analysis: dict | None) -> dict[str, dict]:
    """Map a single-item analysis for batch reuse; errors are not reused."""
    if value and analysis and 'error' not in analysis:
        return {value: analysis}
    return {}


def _further(values: list[str]) -> list[str]:
    """The distinct values after the first one."""
    return list(dict.fromkeys(values))[1:]


class OSINTTool(OSINTMemoryOpsMixin):
    """Unified OSINT tool for agent."""

    def __init__(self, llm_client: OllamaClient, config: dict | None = None):
        """
        Initialize OSINT tool.

        Args:
            llm_client: Ollama LLM client
            config: Configuration dictionary
        """
        self.config = config or {}

        # Initialize modules
        self.query_parser = OSINTQueryParser()
        self.email_intel = EmailIntelligence()
        self.phone_intel = PhoneIntelligence()
        self.domain_intel = DomainIntelligence()
        self.social_intel = SocialIntelligence()
        self.ip_intel = IPIntelligence()
        self.query_enhancer = QueryEnhancer(llm_client)
        self.compliance = OSINTCompliance(config=self.config)

        # Check if OSINT is enabled in config
        self.enabled = self.config.get('osint', {}).get('enabled', True)

        logger.info(f"OSINT Tool initialized (enabled: {self.enabled})")

    @property
    def memory(self) -> MemoryStore:
        """Resolve the store in the current request, even when the tool is reused."""
        return get_memory_store()

    def process_query(self, query: str, user_id: str = "default") -> dict:
        """
        Process OSINT query with full intelligence.

        Args:
            query: Search query
            user_id: User identifier

        Returns:
            Dictionary with processed results

        Example:
            >>> osint = OSINTTool(llm_client)
            >>> result = osint.process_query("site:github.com python")
            >>> result['query_type']
            'advanced_search'
        """
        if not self.enabled:
            logger.warning("OSINT features are disabled")
            return {'error': 'OSINT features disabled'}

        # Check compliance
        allowed, reason = self.compliance.check_query(query, user_id, 'general_osint')
        if not allowed:
            logger.warning(f"OSINT query blocked: {reason}")
            return {
                'error': 'Query not allowed',
                'reason': reason,
                'terms': self.compliance.display_terms()
            }

        # Parse query
        parsed = self.query_parser.parse(query)
        logger.info("Parsed OSINT query")

        query_type = self._determine_query_type(parsed)
        result: dict[str, Any] = {
            'original_query': query,
            'parsed_query': str(parsed),
            'query_type': query_type,
            'intelligence': {},
            'suggestions': {},
            'memory_operation': None
        }

        # Handle memory operations
        memory_operation = self._run_memory_operation(parsed)
        if memory_operation is not None:
            result['memory_operation'] = memory_operation
            return result

        result['intelligence'] = self._collect_intelligence(parsed, query_type, user_id)

        # AI-powered suggestions
        result['suggestions'] = self._get_suggestions(query, parsed)

        return result

    def _run_memory_operation(self, parsed) -> dict | None:
        """Run remember/recall/forget operation if requested, else return None."""
        if parsed.remember_type:
            return self._handle_remember(parsed)
        if parsed.recall_category:
            return self._handle_recall(parsed)
        if parsed.forget_type:
            return self._handle_forget(parsed)
        return None

    def _collect_intelligence(self, parsed, query_type: str, user_id: str) -> dict:
        """Run all applicable intelligence analyses for the parsed query."""
        intelligence: dict = {}
        kinds = [kind for kind in _INTEL_KINDS if query_type == kind.query_type or not kind.own_query_type_only]

        for kind in kinds:
            first = self._first_result(kind, parsed, query_type, user_id)
            if first is not None:
                intelligence[kind.key] = first
            values = getattr(parsed, f'{kind.field}s')
            if kind.summary_batch and values and len(values) > 1:
                # The batch reuses the first result instead of analyzing - and
                # compliance-counting - that value twice
                intelligence[f'{kind.key}_batch'] = getattr(self, kind.summary_batch)(
                    values, user_id=user_id, precomputed=_reusable(getattr(parsed, kind.field), first)
                )

        # Further values of a list, each with its own quota slot
        for kind in kinds:
            if not kind.summary_batch:
                results = [
                    self._analyze(kind, value, user_id) for value in _further(getattr(parsed, f'{kind.field}s'))
                ]
                if results:
                    intelligence[f'{kind.key}_batch'] = results

        return intelligence

    def _first_result(self, kind: '_IntelKind', parsed, query_type: str, user_id: str) -> dict | None:
        """Result for the first value of the query, None if it names none."""
        target = getattr(parsed, kind.field, None)
        if target:
            return self._analyze(kind, target, user_id, reserved=kind.first_reserved)
        if kind.from_text and query_type == kind.query_type:
            # Auto-detected: the target is the query text, which process_query checked
            return kind.from_text(self, parsed.text or "")
        return None

    def _analyze(self, kind: '_IntelKind', target: str, user_id: str, reserved: bool = False) -> dict:
        """Compliance check (unless a slot is *reserved*), then the analysis of one target."""
        denied = None if reserved else self._compliance_denial(target, user_id, kind.compliance_type)
        if denied:
            return denied

        logger.info(f"Analyzing {kind.key}: {kind.redact(target)}")
        return kind.search(self, target) if kind.search else self._module(kind).analyze(target)

    def _module(self, kind: '_IntelKind') -> IntelModule:
        """The intel module of *kind*, looked up at call time."""
        return getattr(self, f'{kind.key}_intel')

    def _compliance_denial(self, value: str, user_id: str, query_type: str) -> dict | None:
        """Run the compliance check; return the error result if denied, else None."""
        allowed, reason = self.compliance.check_query(value, user_id, query_type)
        if allowed:
            return None
        return {'error': 'Query not allowed', 'reason': reason}

    def analyze_email(self, email: str, user_id: str = "default") -> dict:
        """
        Analyze email address.

        Args:
            email: Email address
            user_id: User identifier

        Returns:
            Email intelligence results
        """
        return self._analyze(_KINDS['email'], email, user_id)

    def analyze_emails_batch(
        self, emails: list[str], user_id: str = "default", precomputed: dict[str, dict] | None = None
    ) -> dict:
        """
        Analyze multiple email addresses in batch.

        Args:
            emails: List of email addresses
            user_id: User identifier
            precomputed: Already analyzed emails (value -> result) to reuse
                instead of running and compliance-counting them again

        Returns:
            Dictionary with batch results
        """
        logger.info(f"Batch analyzing {len(emails)} emails")
        summary = {'valid': 0, 'invalid': 0, 'disposable': 0, 'total_variations': 0}

        def summarize(analysis: dict) -> None:
            summary['valid' if analysis.get('valid') else 'invalid'] += 1
            if analysis.get('disposable'):
                summary['disposable'] += 1
            summary['total_variations'] += len(analysis.get('variations', []))

        return self._run_batch(
            emails, 'email', 'email_search', self.email_intel.analyze,
            summarize, summary, user_id, precomputed, redact_email,
        )

    def analyze_phone(self, phone: str, region: str | None = None, user_id: str = "default") -> dict:
        """
        Analyze phone number.

        Args:
            phone: Phone number
            region: Region code (e.g., 'DE', 'US')
            user_id: User identifier

        Returns:
            Phone intelligence results
        """
        denied = self._compliance_denial(phone, user_id, 'phone_search')
        if denied:
            return denied

        logger.info(f"Analyzing phone: {redact_phone_number(phone)}")
        return self.phone_intel.analyze_phone(phone, region)

    def analyze_phones_batch(
        self,
        phones: list[str],
        region: str | None = None,
        user_id: str = "default",
        precomputed: dict[str, dict] | None = None,
    ) -> dict:
        """
        Analyze multiple phone numbers in batch.

        Args:
            phones: List of phone numbers
            region: Default region code
            user_id: User identifier
            precomputed: Already analyzed numbers (value -> result) to reuse

        Returns:
            Dictionary with batch results
        """
        logger.info(f"Batch analyzing {len(phones)} phone numbers")
        summary: dict = {'valid': 0, 'invalid': 0, 'mobile': 0, 'landline': 0, 'countries': set()}

        def summarize(analysis: dict) -> None:
            if not analysis.get('valid'):
                summary['invalid'] += 1
                return
            summary['valid'] += 1
            phone_type = (analysis.get('type') or '').lower()
            if 'mobile' in phone_type:
                summary['mobile'] += 1
            elif 'landline' in phone_type or 'fixed' in phone_type:
                summary['landline'] += 1
            if analysis.get('country'):
                summary['countries'].add(analysis['country'])

        # The region is not part of the module interface
        analyze = partial(self.phone_intel.analyze_phone, region=region) if region is not None else self.phone_intel.analyze
        results = self._run_batch(
            phones, 'phone', 'phone_search', analyze,
            summarize, summary, user_id, precomputed, redact_phone_number,
        )
        # Convert set to list for JSON serialization
        results['summary']['countries'] = sorted(results['summary']['countries'])
        return results

    def _run_batch(
        self,
        values: list[str],
        kind: str,
        compliance_type: str,
        analyze: Callable[[str], dict],
        summarize: Callable[[dict], None],
        summary: dict,
        user_id: str,
        precomputed: dict[str, dict] | None,
        redact: Callable[[str], str],
    ) -> dict:
        """Shared batch loop: compliance check, analysis, summary, error entries."""
        precomputed = precomputed or {}
        results: dict = {'total': len(values), 'analyzed': 0, 'results': [], 'summary': summary}

        for value in values:
            analysis = precomputed.get(value)
            if analysis is None:
                denied = self._compliance_denial(value, user_id, compliance_type)
                if denied:
                    results['results'].append({kind: value, **denied})
                    continue
                try:
                    analysis = analyze(value)
                except Exception as e:
                    logger.error(f"Error analyzing {redact(value)}: {e}")
                    results['results'].append({kind: value, 'error': str(e)})
                    continue

            # Summarize before appending so a summary error cannot duplicate entries
            try:
                summarize(analysis)
            except Exception as e:
                logger.warning(f"Could not summarize {kind} result: {e}")
            results['results'].append(analysis)
            results['analyzed'] += 1

        logger.info(f"Batch analysis complete: {results['analyzed']}/{results['total']} successful")
        return results

    def analyze_domain(self, domain: str, user_id: str = "default", _reserved: bool = False) -> dict:
        """
        Analyze domain with IP geolocation.

        Args:
            domain: Domain name
            user_id: User identifier

        Returns:
            Domain intelligence results
        """
        return self._analyze(_KINDS['domain'], domain, user_id, reserved=_reserved)

    def analyze_ip(self, ip: str, user_id: str = "default") -> dict:
        """
        Analyze IP address with comprehensive intelligence.

        Args:
            ip: IP address
            user_id: User identifier

        Returns:
            IP intelligence results
        """
        return self._analyze(_KINDS['ip'], ip, user_id)

    def analyze_social_username(self, username: str, platforms: list[str] | None = None, user_id: str = "default") -> dict:
        """
        Analyze username across social media platforms.

        Args:
            username: Username to analyze
            platforms: List of platforms to check (default: all)
            user_id: User identifier

        Returns:
            Social intelligence results
        """
        denied = self._compliance_denial(username, user_id, 'social_search')
        if denied:
            return denied

        logger.info(f"Analyzing social username: {sanitize_for_logging(username, 'user_id')}")
        return self.social_intel.search_username_across_platforms(username, platforms)

    def build_search_query(self, parsed_query) -> str:
        """
        Build optimized search query from parsed query.

        Args:
            parsed_query: SearchQuery object

        Returns:
            Formatted search query
        """
        return self.query_parser.build_search_query(parsed_query)

    def check_terms(self, user_id: str = "default") -> bool:
        """
        Check if user has accepted terms.

        Args:
            user_id: User identifier

        Returns:
            True if terms accepted
        """
        return self.compliance.check_terms_accepted(user_id)

    def accept_terms(self, user_id: str = "default"):
        """
        Accept OSINT terms.

        Args:
            user_id: User identifier
        """
        self.compliance.accept_terms(user_id)
        logger.info(f"OSINT terms accepted for user: {user_id}")

    def get_usage_stats(self, user_id: str = "default") -> dict:
        """
        Get usage statistics.

        Args:
            user_id: User identifier

        Returns:
            Usage statistics
        """
        return self.compliance.get_usage_stats(user_id)

    def _determine_query_type(self, parsed_query) -> str:
        """
        Determine type of OSINT query.

        Args:
            parsed_query: SearchQuery object

        Returns:
            Query type string
        """
        direct_matches = (
            (parsed_query.email, 'email_intelligence'),
            (parsed_query.phone, 'phone_intelligence'),
            (parsed_query.domain, 'domain_intelligence'),
            (parsed_query.ip or self._is_ip_query(parsed_query.text), 'ip_intelligence'),
            # The parser strips "username:" from the text, so check the field
            (getattr(parsed_query, 'username', None), 'social_intelligence'),
        )
        for matched, query_type in direct_matches:
            if matched:
                return query_type

        if self._is_username_query(parsed_query.text):
            return 'social_intelligence'
        if parsed_query.site or parsed_query.inurl or parsed_query.intext:
            return 'advanced_search'
        return 'general_search'

    def _is_username_query(self, query_terms: str) -> bool:
        """
        Check if query appears to be a username search.

        Args:
            query_terms: Search terms

        Returns:
            True if likely a username query
        """
        if not query_terms:
            return False

        if _marked_handle(query_terms):
            return True
        # "@handle" only as a whole query: "write to bob@acme.com please"
        # contains an "@" too and is no social lookup
        if re.fullmatch(r'@[\w.-]{2,30}', query_terms.strip()):
            return True

        # A single handle-like token ("john_doe", "jdoe92"). Plain words such as
        # "python" or "weather" are ordinary searches, not a 12-platform scan,
        # and neither are years and versions ("2026", "3.14"), nor product
        # names and abbreviations ("node.js", "covid-19", "python3", "e.g."):
        # those need "username:" or "@".
        return _UNMARKED_HANDLE.fullmatch(query_terms.strip()) is not None

    def _is_ip_query(self, query_text: str) -> bool:
        """
        Check if query appears to be an IP address.

        Args:
            query_text: Query text to check

        Returns:
            True if likely an IP address
        """
        if not query_text:
            return False

        try:
            ipaddress.ip_address(query_text.strip())
        except ValueError:
            return False
        return True

    def _ip_text_search(self, text: str) -> dict:
        """IP intelligence for a query whose text is the address (auto-detection)."""
        ip = text.strip()
        logger.info(f"Executing IP intelligence search for: {redact_ip_address(ip)}")

        try:
            return self.ip_intel.analyze(ip)
        except Exception as e:
            logger.error(f"IP intelligence search failed: {e}")
            return {
                'error': f'IP intelligence search failed: {e}',
                'ip': ip
            }

    def _social_text_search(self, text: str) -> dict:
        """Social intelligence for a query without a username field: a marked handle, else the text."""
        return self._social_search(_marked_handle(text) or text)

    def _social_search(self, username: str) -> dict:
        """Search one username; the result carries the counts next to the module's analysis."""
        username = username.strip().lstrip('@')

        try:
            results = self.social_intel.analyze(username)
            summary = results.get('summary', {})

            return {
                'username': username,
                'platforms_found': summary.get('platforms_with_presence', 0),
                'total_platforms': summary.get('total_platforms_checked', 0),
                'social_intelligence': results
            }
        except Exception as e:
            logger.error(f"Social intelligence search failed: {e}")
            return {
                'error': f'Social intelligence search failed: {e}',
                'username': username
            }

    def _get_suggestions(self, query: str, parsed_query) -> dict:
        """
        Get AI-powered suggestions.

        Args:
            query: Original query
            parsed_query: Parsed query

        Returns:
            Suggestions dict
        """
        try:
            # Identify entity type
            entity_type = self.query_enhancer.identify_entity_type(query)

            # Get query variations (limit to 3 for performance)
            variations = self.query_enhancer.generate_variations(query, max_variations=3)

            # Get operator suggestions
            operators = self.query_enhancer.suggest_operators(query)

            return {
                'entity_type': entity_type,
                'variations': variations,
                'operators': operators
            }
        except Exception as e:
            logger.error(f"Failed to get suggestions: {e}")
            return {}


@dataclass(frozen=True)
class _IntelKind:
    """One row of the intelligence table: how OSINTTool collects one query type.

    The analysis itself is ``analyze()`` of the module in the tool's
    "<key>_intel" attribute; a row only names what differs around that call.
    """

    query_type: str  # key of the module in core.osint.module.INTEL_MODULES
    key: str  # result key; further values are stored under "<key>_batch"
    field: str  # SearchQuery field with the first value; "<field>s" has all of them
    compliance_type: str  # quota the analysis of one value counts against
    redact: Callable[[str], str]  # target as it may appear in the log
    # Tool method that summarizes all values at once; without one, further
    # values are analyzed and listed individually
    summary_batch: str | None = None
    # process_query already reserved the general_osint slot for the first value;
    # reserving a second one would halve the hourly limit
    first_reserved: bool = False
    # (tool, query text) -> result for a query of this type that names no value
    from_text: Callable[[OSINTTool, str], dict] | None = None
    # (tool, target) -> tool-level result around the module's analysis
    search: Callable[[OSINTTool, str], dict] | None = None
    # Run only for a query of this type, not whenever the query carries a value
    own_query_type_only: bool = False


# Order of analysis; it decides which request takes a quota slot first
_INTEL_KINDS = (
    _IntelKind('email_intelligence', 'email', 'email', 'email_search', redact_email,
               summary_batch='analyze_emails_batch'),
    _IntelKind('phone_intelligence', 'phone', 'phone', 'phone_search', redact_phone_number,
               summary_batch='analyze_phones_batch'),
    _IntelKind('domain_intelligence', 'domain', 'domain', 'general_osint',
               partial(sanitize_for_logging, value_type='domain'), first_reserved=True),
    _IntelKind('ip_intelligence', 'ip', 'ip', 'ip_search', redact_ip_address,
               from_text=OSINTTool._ip_text_search),
    _IntelKind('social_intelligence', 'social', 'username', 'social_search',
               partial(sanitize_for_logging, value_type='user_id'), first_reserved=True,
               from_text=OSINTTool._social_text_search, search=OSINTTool._social_search,
               own_query_type_only=True),
)
_KINDS = {kind.key: kind for kind in _INTEL_KINDS}


# Tool function for agent integration
def osint_search(query: str, config: dict | None = None) -> str:
    """
    OSINT search tool function for agent.

    Args:
        query: OSINT query with operators
        config: Configuration dict

    Returns:
        Formatted results string

    Example:
        >>> result = osint_search("email:test@example.com")
        >>> "Email Intelligence" in result
        True
    """

    llm_config = config.get('llm', {}) if config else {}
    llm = OllamaClient(
        base_url=llm_config.get('base_url', DEFAULT_OLLAMA_BASE_URL),
        model=llm_config.get('model', DEFAULT_OLLAMA_MODEL),
        # a different window reloads the model
        num_ctx=supported_window(
            llm_config.get('base_url'), llm_config.get('model', DEFAULT_OLLAMA_MODEL), llm_config.get('context_window') or 0,
        ),
        **{key: llm_config[key] for key in ('keep_alive', 'unload_on_exit') if key in llm_config},
    )
    osint = OSINTTool(llm, config)

    if not osint.check_terms():
        return osint.compliance.display_terms()

    result = osint.process_query(query)
    if 'error' in result:
        return f"Error: {result['error']}\nReason: {result.get('reason', 'Unknown')}"

    output = [
        f"OSINT Analysis for: {query}\n",
        f"Query Type: {result['query_type']}",
        f"Parsed: {result['parsed_query']}\n",
    ]
    output.extend(_format_intelligence_sections(result))
    return "\n".join(output)
