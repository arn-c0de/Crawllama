"""Email Intelligence Module for OSINT.

Provides:
- Email syntax validation
- Domain verification
- MX record lookup
- Disposable email detection
- Social profile discovery
- Email pattern generation
- Data breach & leak detection
"""

import logging
import math
import re

from core.osint._common import (
    DNS_ATTEMPT_TIMEOUT,
    DNS_TIMEOUT,
    classify_severity,
    section_header,
    tor_blocks_local_lookup,
    weighted_confidence,
)
from core.osint.sources import BreachManagerMixin, any_source_answered
from utils.parallel_search import parallel_map
from utils.tor_mode import is_tor_enabled
from utils.validators import resolve_public_addresses, sanitize_for_logging

logger = logging.getLogger("crawllama")

# Words of an address separated by single dots. Common special characters only.
_LOCAL_PART_RE = re.compile(r"(?=.{1,64}$)[A-Za-z0-9_%+'&=!~-]+(?:\.[A-Za-z0-9_%+'&=!~-]+)*")
_MAIL_DOMAIN_RE = re.compile(r'(?:[A-Za-z0-9-]{1,63}\.)+(?:[A-Za-z]{2,63}|xn--[A-Za-z0-9-]{1,59})')

# Common disposable email domains
DISPOSABLE_DOMAINS = {
    '10minutemail.com', 'tempmail.com', 'guerrillamail.com',
    'mailinator.com', 'throwaway.email', 'temp-mail.org',
    'getnada.com', 'trashmail.com', 'fakeinbox.com',
    'maildrop.cc', 'sharklasers.com', 'guerrillamail.info'
}

# ((max breaches, max pastes), severity); anything above is 'critical'
_BREACH_SEVERITY_LADDER = (
    ((0, 0), 'none'),
    ((2, 1), 'low'),
    ((5, 3), 'medium'),
    ((10, math.inf), 'high'),
)

_BREACH_REPORT_WIDTH = 60


class EmailIntelligence(BreachManagerMixin):
    """Email OSINT capabilities."""

    def __init__(self):
        """Initialize email intelligence."""
        self.disposable_domains = DISPOSABLE_DOMAINS
        self._breach_manager = None
        logger.info("Email Intelligence initialized")

    def analyze_email(self, email: str, *, include_breaches: bool = True) -> dict:
        """
        Comprehensive email analysis.

        Args:
            email: Email address to analyze

        Returns:
            Dictionary with analysis results:
            {
                'email': str,
                'valid': bool,
                'domain': str,
                'username': str,
                'mx_records': List[str],
                'disposable': bool,
                'domain_exists': bool,
                'confidence': float,
                'variations': List[str],
                'breach_info': Dict  # NEW: Data breach information
            }

        Example:
            >>> intel = EmailIntelligence()
            >>> result = intel.analyze_email('test@example.com')
            >>> result['valid']
            True
            >>> result['domain']
            'example.com'
        """
        logger.info(f"Analyzing email: {sanitize_for_logging(email, 'email')}")

        results = {
            'email': email,
            'valid': False,
            'domain': '',
            'username': '',
            'mx_records': [],
            'disposable': False,
            'domain_exists': False,
            'confidence': 0.0,
            'variations': [],
            'breach_info': {}  # NEW
        }

        # Validate syntax
        results['valid'] = self.validate_syntax(email)
        if not results['valid']:
            logger.warning(f"Invalid email syntax: {sanitize_for_logging(email, 'email')}")
            return results

        # Extract parts
        results['username'], results['domain'] = self.extract_parts(email)

        # Check if disposable
        results['disposable'] = self.is_disposable(results['domain'])

        # Check MX records
        results['mx_records'] = self.check_mx_records(results['domain'])
        # In Tor mode the DNS check is skipped, so existence is unknown
        results['domain_exists'] = len(results['mx_records']) > 0 and not is_tor_enabled()

        # Generate variations
        results['variations'] = self.generate_variations(email)

        # NEW: Check data breaches
        if include_breaches:
            results['breach_info'] = self.check_data_breaches(email)

        # Calculate confidence
        results['confidence'] = self._calculate_confidence(results)

        logger.info(f"Email analysis complete: {sanitize_for_logging(email, 'email')} (confidence: {results['confidence']:.2f})")
        return results

    def validate_syntax(self, email: str) -> bool:
        """
        Validate email syntax using regex.

        Args:
            email: Email address

        Returns:
            True if valid syntax

        Example:
            >>> intel = EmailIntelligence()
            >>> intel.validate_syntax('test@example.com')
            True
            >>> intel.validate_syntax('invalid.email')
            False
        """
        local, _, domain = email.rpartition('@')
        try:
            domain = domain.encode('idna').decode('ascii')  # müller.de -> xn--mller-kva.de
        except UnicodeError:
            domain = ''
        is_valid = bool(_LOCAL_PART_RE.fullmatch(local) and _MAIL_DOMAIN_RE.fullmatch(domain))
        logger.debug("Email syntax valid: %s", is_valid)
        return is_valid

    def extract_parts(self, email: str) -> tuple:
        """
        Extract username and domain from email.

        Args:
            email: Email address

        Returns:
            Tuple of (username, domain)

        Example:
            >>> intel = EmailIntelligence()
            >>> intel.extract_parts('john.doe@example.com')
            ('john.doe', 'example.com')
        """
        if '@' not in email:
            return ('', '')

        parts = email.split('@')
        return (parts[0], parts[1])

    def check_mx_records(self, domain: str) -> list[str]:
        """
        Check MX records for domain using DNS lookup.

        Args:
            domain: Domain name

        Returns:
            List of MX record hosts

        Example:
            >>> intel = EmailIntelligence()
            >>> mx = intel.check_mx_records('gmail.com')
            >>> len(mx) > 0
            True
        """
        try:
            # Tor mode: a local DNS lookup would leak the target domain to the
            # local resolver, so skip the check entirely.
            if tor_blocks_local_lookup("local DNS check for domain"):
                return [f"{domain} (DNS check skipped in Tor mode)"]

            # SECURITY (internal DNS oracle): a domain or mail server that
            # resolves into this host's networks is reported as not found, so
            # the lookup cannot map internal zones. Mail-only domains without
            # an address record stay valid.
            domain_addresses = resolve_public_addresses(domain)
            if domain_addresses is None:
                logger.warning("MX check skipped: domain resolves to a non-public address")
                return []

            mx_hosts = self._query_mx(domain)
            if mx_hosts is not None:
                addresses = parallel_map(
                    resolve_public_addresses, [mx_host.split()[-1] for mx_host in mx_hosts], max_workers=5
                )
                if None in addresses:
                    logger.warning("MX check skipped: mail server resolves to a non-public address")
                    return []
                return mx_hosts

            # Confirmed absence of MX records: RFC 5321 falls back to the
            # domain's address record ("implicit MX").
            if not domain_addresses:
                logger.warning(f"Domain {sanitize_for_logging(domain, 'domain')} does not resolve")
                return []
            logger.info(f"Domain {sanitize_for_logging(domain, 'domain')} resolves (no MX record)")
            return [f"{domain} (A record, implicit MX)"]
        except Exception as e:
            logger.error(f"MX lookup error for {sanitize_for_logging(domain, 'domain')}: {type(e).__name__}")
            return []

    @staticmethod
    def _query_mx(domain: str) -> list[str] | None:
        """Real MX lookup via dnspython.

        Returns the mail servers (``"10 mx.example.com"``), ``[]`` if the domain
        does not exist or publishes a null MX ("accepts no mail"), and None
        only when DNS confirms there is no MX record. An unavailable resolver
        yields no verified mail servers.
        """
        try:
            import dns.resolver
        except ImportError:
            return []
        resolver = dns.resolver.Resolver()
        resolver.timeout = DNS_ATTEMPT_TIMEOUT
        resolver.lifetime = DNS_TIMEOUT
        try:
            answers = resolver.resolve(domain, 'MX')
        except dns.resolver.NXDOMAIN:
            logger.warning(f"Domain {sanitize_for_logging(domain, 'domain')} does not exist")
            return []
        except dns.resolver.NoAnswer:
            return None
        except dns.exception.DNSException as e:
            logger.debug(f"MX query failed for {sanitize_for_logging(domain, 'domain')}: {type(e).__name__}")
            return []
        hosts = [
            f"{r.preference} {r.exchange.to_text().rstrip('.')}"
            for r in sorted(answers, key=lambda r: r.preference)
            if r.exchange.to_text() != "."  # RFC 7505 null MX
        ]
        logger.info(f"Found {len(hosts)} MX records for {sanitize_for_logging(domain, 'domain')}")
        return hosts

    def is_disposable(self, domain: str) -> bool:
        """
        Check if email domain is disposable/temporary.

        Args:
            domain: Domain name

        Returns:
            True if disposable

        Example:
            >>> intel = EmailIntelligence()
            >>> intel.is_disposable('tempmail.com')
            True
            >>> intel.is_disposable('gmail.com')
            False
        """
        host = domain.lower()
        is_disp = any(host == known or host.endswith(f'.{known}') for known in self.disposable_domains)
        if is_disp:
            logger.info(f"Disposable email domain detected: {sanitize_for_logging(domain, 'domain')}")
        return is_disp

    def generate_variations(self, email: str) -> list[str]:
        """
        Generate potential email variations.

        Args:
            email: Original email

        Returns:
            List of email variations

        Example:
            >>> intel = EmailIntelligence()
            >>> variations = intel.generate_variations('john.doe@company.com')
            >>> 'johndoe@company.com' in variations
            True
        """
        if not self.validate_syntax(email):
            return []

        username, domain = self.extract_parts(email)
        variations = [email]

        if '.' in username:
            # Remove dots / replace dot with underscore
            variations.append(f"{username.replace('.', '')}@{domain}")
            variations.append(f"{username.replace('.', '_')}@{domain}")

        # Replace underscore with dot
        if '_' in username:
            variations.append(f"{username.replace('_', '.')}@{domain}")

        # First initial + last name (if dot present)
        if '.' in username:
            parts = username.split('.')
            # Guard against empty parts (".john@x.com", "john.@x.com")
            if len(parts) >= 2 and parts[0] and parts[1]:
                variations.append(f"{parts[0][0]}.{parts[1]}@{domain}")
                variations.append(f"{parts[0]}{parts[1][0]}@{domain}")

        # Remove duplicates (order-preserving: the original address stays first)
        variations = list(dict.fromkeys(variations))

        logger.debug(f"Generated {len(variations)} email variations")
        return variations

    def check_data_breaches(self, email: str, manager_results: dict | None = None) -> dict:
        """
        Check if email appears in known data breaches.

        Uses Have I Been Pwned API (respecting rate limits).

        Args:
            email: Email address to check

        Returns:
            Dictionary with breach information:
            {
                'email': str,
                'pwned': bool,
                'breach_count': int,
                'breaches': List[Dict],
                'paste_count': int,
                'last_breach': str or None,
                'severity': str  # 'low', 'medium', 'high', 'critical'
            }

        Example:
            >>> intel = EmailIntelligence()
            >>> result = intel.check_data_breaches('test@example.com')
            >>> result['pwned']
            False or True
        """
        logger.info(f"Checking data breaches for: {sanitize_for_logging(email, 'email')}")

        results = {
            'email': email,
            'pwned': False,
            'breach_count': 0,
            'breaches': [],
            'paste_count': 0,
            'last_breach': None,
            'severity': 'none',
            'recommendations': []
        }

        try:
            # manager_results: a query_all() result the caller already has,
            # so one lookup does not query every breach source twice.
            manager_results = self._breach_query(email, manager_results)
            breaches = manager_results.get('breaches', [])
            paste_count = manager_results.get('paste_count', 0)

            results['breach_count'] = len(breaches)
            results['paste_count'] = paste_count
            results['pwned'] = results['breach_count'] > 0 or results['paste_count'] > 0
            results['breaches'] = breaches
            # "Not pwned" only means something if at least one source answered:
            # with every source failing (or none configured) it is unknown.
            results['sources_failed'] = list(manager_results.get('sources_failed', []))
            if not results['pwned'] and not any_source_answered(manager_results):
                results['inconclusive'] = True

            # Find most recent breach
            if breaches:
                breach_dates = [
                    b.get('BreachDate', '') or b.get('date', '')
                    for b in breaches
                    if b.get('BreachDate') or b.get('date')
                ]
                if breach_dates:
                    results['last_breach'] = max(breach_dates)

            # Calculate severity
            results['severity'] = self._calculate_breach_severity(results)

            # Generate recommendations
            results['recommendations'] = self._generate_breach_recommendations(results)

            logger.info(f"Breach check complete: {sanitize_for_logging(email, 'email')} - Pwned: {results['pwned']}, Breaches: {results['breach_count']}")

        except Exception as e:
            logger.error(f"Error checking breaches for {sanitize_for_logging(email, 'email')}: {type(e).__name__}")
            results['error'] = str(e)
            results['inconclusive'] = True
            results['severity'] = 'unknown'
            results['recommendations'] = self._generate_breach_recommendations(results)

        return results

    def _calculate_breach_severity(self, results: dict) -> str:
        """
        Calculate breach severity level.

        Args:
            results: Breach check results

        Returns:
            Severity level: 'none', 'low', 'medium', 'high', 'critical'
        """
        if results.get('inconclusive'):
            return 'unknown'
        return classify_severity(
            (results['breach_count'], results['paste_count']), _BREACH_SEVERITY_LADDER
        )

    def _generate_breach_recommendations(self, results: dict) -> list[str]:
        """
        Generate security recommendations based on breach results.

        Args:
            results: Breach check results

        Returns:
            List of recommendation strings
        """
        recommendations = []

        if results['pwned']:
            recommendations.append("⚠️ This email has been found in data breaches")
            recommendations.append("🔒 Change passwords for all accounts using this email")
            recommendations.append("🔑 Enable two-factor authentication (2FA) where possible")

            if results['breach_count'] > 5:
                recommendations.append("🚨 Multiple breaches detected - consider using a new email address")

            if results['paste_count'] > 0:
                recommendations.append("📋 Email found in public pastes - monitor for suspicious activity")

            recommendations.append("🔍 Use a password manager to generate unique passwords")
            recommendations.append("📧 Monitor accounts for unauthorized access")

        elif results.get('inconclusive'):
            recommendations.append("❔ Breach check could not be completed (no breach source answered)")
            recommendations.append("🔁 Retry later or configure a breach source (e.g. HIBP API key)")
        else:
            recommendations.append("✅ No breaches found in public databases")
            recommendations.append("💡 Continue practicing good security hygiene")

        return recommendations

    def generate_breach_report(self, email: str) -> str:
        """
        Generate a human-readable breach report.

        Args:
            email: Email address

        Returns:
            Formatted report string
        """
        results = self.check_data_breaches(email)

        width = _BREACH_REPORT_WIDTH
        rule = '=' * width

        lines = ["", *section_header(f"Data Breach Report for: {email}", width), ""]

        if results['pwned']:
            lines.append("⚠️  STATUS: COMPROMISED")
            lines.append(f"    Breach Count: {results['breach_count']}")
            lines.append(f"    Paste Count: {results['paste_count']}")
            lines.append(f"    Severity: {results['severity'].upper()}")
            if results['last_breach']:
                lines.append(f"    Last Breach: {results['last_breach']}")
        elif results.get('inconclusive'):
            lines.append("❔ STATUS: UNKNOWN")
            lines.append("    No breach source could be queried")
        elif results.get('sources_failed'):
            lines.append("❔ STATUS: NO HITS, BUT INCOMPLETE")
            lines.append(f"    Not answered: {', '.join(results['sources_failed'])}")
        else:
            lines.append("✅ STATUS: CLEAN")
            lines.append("    No breaches found in public databases")

        lines += ["", *section_header("RECOMMENDATIONS:", width)]
        lines.extend(f"  {rec}" for rec in results['recommendations'])

        lines += [
            "",
            rule,
            "Note: This check uses public breach databases.",
            "Always use strong, unique passwords and enable 2FA.",
            rule,
        ]

        return "\n".join(lines) + "\n"

    def _calculate_confidence(self, results: dict) -> float:
        """
        Calculate confidence score for email analysis.

        Args:
            results: Analysis results dict

        Returns:
            Confidence score (0.0 - 1.0)
        """
        return weighted_confidence([
            (results['valid'], 0.3),             # valid syntax
            (results['domain_exists'], 0.4),     # domain has MX records
            (not results['disposable'], 0.3),
        ])

    def search_email_online(self, email: str, max_results: int = 5) -> list[dict]:
        """
        Search for email address across common platforms.

        Args:
            email: Email address
            max_results: Maximum results to return

        Returns:
            List of found profiles/mentions

        Note:
            This is a placeholder. Full implementation requires:
            - API integrations (GitHub, LinkedIn, etc.)
            - Proper rate limiting
            - Authentication where needed
        """
        logger.info(f"Searching online for: {sanitize_for_logging(email, 'email')}")

        results = []

        # Placeholder for future implementation
        # Would search:
        # - GitHub: https://github.com/search?q={email}
        # - LinkedIn: (requires API)
        # - Twitter/X: (requires API)
        # - Various paste sites (respecting robots.txt)

        logger.warning("Online search not yet implemented (requires API integrations)")

        return results

    def find_company_pattern(self, emails: list[str]) -> str | None:
        """
        Analyze multiple emails to find company email pattern.

        Args:
            emails: List of emails from same company

        Returns:
            Pattern string or None

        Example:
            >>> intel = EmailIntelligence()
            >>> pattern = intel.find_company_pattern([
            ...     'john.doe@company.com',
            ...     'jane.smith@company.com'
            ... ])
            >>> pattern
            '{first}.{last}@company.com'
        """
        if len(emails) < 2:
            return None

        # Extract common domain
        domains = [self.extract_parts(e)[1] for e in emails if self.validate_syntax(e)]
        if not domains:
            return None

        # Most common domain
        domain = max(set(domains), key=domains.count)

        # Analyze username patterns
        usernames = [self.extract_parts(e)[0] for e in emails
                    if self.validate_syntax(e) and self.extract_parts(e)[1] == domain]

        # Check for common patterns
        if all('.' in u for u in usernames):
            return f"{{first}}.{{last}}@{domain}"
        elif all('_' in u for u in usernames):
            return f"{{first}}_{{last}}@{domain}"
        else:
            return f"{{firstlast}}@{domain}"
