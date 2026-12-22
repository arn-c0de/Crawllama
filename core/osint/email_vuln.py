"""Email vulnerability intelligence: leaked-credential lookups for an address.

Checks local breach lists, the LeakCheck.io public API and the configured
BreachManager sources, and renders a vulnerability report.
"""

import hashlib
import logging
import os
import re

from core.osint._common import classify_severity, section_header
from core.osint.sources import BreachManagerMixin, any_source_answered
from utils.validators import sanitize_for_logging

logger = logging.getLogger("crawllama")

# ((max leaks,), severity); anything above is 'critical'
_VULNERABILITY_SEVERITY_LADDER = (
    ((0,), 'none'),
    ((1,), 'low'),
    ((3,), 'medium'),
    ((5,), 'high'),
)

_VULNERABILITY_REPORT_WIDTH = 70


class EmailVulnerabilityIntel(BreachManagerMixin):
    """
    Email Vulnerability Intelligence - Check for leaked credentials.

    Searches public breach databases and leaked credential lists
    WITHOUT requiring API keys or authentication.

    Sources:
    - Public breach compilations
    - Pastebin & text dumps
    - GitHub leaked credentials
    - Public TXT lists
    """

    def __init__(self):
        """Initialize vulnerability intelligence."""
        self.public_sources = [
            "breach-parse lists",
            "collection #1-5",
            "combo lists",
            "pastebin dumps",
            "github leaks"
        ]
        self._breach_manager = None
        logger.info("Email Vulnerability Intelligence initialized")

    def check_vulnerability(self, email: str, manager_results: dict | None = None) -> dict:
        """
        Check if email appears in public vulnerability/breach databases.

        Args:
            email: Email address to check

        Returns:
            Dictionary with vulnerability information:
            {
                'email': str,
                'vulnerable': bool,
                'found_in': List[str],  # Sources where found
                'leak_count': int,
                'severity': str,  # 'none', 'low', 'medium', 'high', 'critical'
                'hashes': Dict[str, str],  # Email hashes for anonymous lookup
                'recommendations': List[str],
                'breach_sources': List[Dict]
            }

        Example:
            >>> vuln = EmailVulnerabilityIntel()
            >>> result = vuln.check_vulnerability('test@example.com')
            >>> result['vulnerable']
            False or True
        """
        logger.info(f"Checking vulnerability for email: {sanitize_for_logging(email, 'email')}")

        results = {
            'email': email,
            'vulnerable': False,
            'found_in': [],
            'leak_count': 0,
            'severity': 'none',
            'hashes': self._generate_email_hashes(email),
            'recommendations': [],
            'breach_sources': []
        }

        try:
            breach_sources, answered = self._collect_breach_sources(email, manager_results)

            results['breach_sources'] = breach_sources
            results['leak_count'] = len(breach_sources)
            results['vulnerable'] = results['leak_count'] > 0
            results['found_in'] = list(set(s['source'] for s in breach_sources))
            if not results['vulnerable'] and not answered:
                results['inconclusive'] = True
            results['severity'] = self._calculate_vulnerability_severity(results)
            results['recommendations'] = self._generate_security_recommendations(results)

            logger.info(f"Vulnerability check complete: {sanitize_for_logging(email, 'email')} - Vulnerable: {results['vulnerable']}")

        except Exception as e:
            logger.error(f"Error checking vulnerability for {email}: {e}")
            results['error'] = str(e)
            if not results['vulnerable']:
                results['inconclusive'] = True
                results['severity'] = 'unknown'
                results['recommendations'] = self._generate_security_recommendations(results)

        return results

    def _collect_breach_sources(self, email: str, manager_results: dict | None = None) -> tuple[list[dict], bool]:
        """Gather breach records for an email from all configured sources.

        ``manager_results``: a BreachManager.query_all() result the caller
        already has (the email flow runs the breach check first).
        """
        manager_results = self._breach_query(email, manager_results)
        queried = manager_results.get("sources_queried", [])
        answered = any_source_answered(manager_results)
        breach_sources = []
        # With an index, LocalDB checks SQLite only. Keep the text-file
        # scan in that case as the directory can contain additional lists,
        # but skip lists already imported into the index: the importer
        # stores the file name as the row's source, so the same leak would
        # otherwise be counted twice.
        if "local_db" in queried and os.path.isfile("data/breaches/breach_index.db"):
            indexed_files = {
                breach.get('Name')
                for breach in manager_results.get('breaches', [])
                if breach.get('Source') == "LocalDB"
            }
            local, local_answered = self._check_public_lists(email)
            breach_sources.extend(s for s in local if s.get('file') not in indexed_files)
            answered |= local_answered
        for breach in manager_results.get('breaches', []):
            source_name = breach.get('Source', 'Unknown')
            breach_sources.append({
                'source': source_name,
                'date': breach.get('BreachDate', 'Unknown'),
                'type': 'breach',
                'description': breach.get('Description') or breach.get('Title', 'Unknown'),
                'metadata': breach.get('Metadata')
            })
        return breach_sources, answered

    def _generate_email_hashes(self, email: str) -> dict[str, str]:
        """
        Generate email hashes for anonymous lookups.

        Args:
            email: Email address

        Returns:
            Dictionary with various hash formats
        """
        email_lower = email.lower().strip()

        # Note: MD5/SHA1 used for email lookup/indexing only, NOT for security/cryptography
        # These hashes are used to anonymously check if an email exists in breach databases
        # nosemgrep: python.lang.security.insecure-hash-algorithm-md5
        # nosemgrep: python.lang.security.insecure-hash-algorithm-sha1
        hashes = {
            'md5': hashlib.md5(email_lower.encode(), usedforsecurity=False).hexdigest(),  # nosec B324
            'sha1': hashlib.sha1(email_lower.encode(), usedforsecurity=False).hexdigest(),  # nosec B303
            'sha256': hashlib.sha256(email_lower.encode()).hexdigest()
        }

        logger.debug(f"Generated hashes for email lookup: MD5={hashes['md5'][:8]}...")
        return hashes

    def _check_public_lists(self, email: str) -> tuple[list[dict], bool]:
        """
        Check public TXT lists and combo lists.

        Scans local breach files for email matches.
        File formats supported:
        - email:password
        - email|password
        - email;password
        - CSV/TXT combo lists

        Args:
            email: Email address

        Returns:
            Findings and whether a list was successfully read
        """
        logger.info(f"Checking public lists for: {sanitize_for_logging(email, 'email')}")
        answered = False
        found_in_lists = []

        # Check if local breach files exist
        breach_dir = "data/breaches"

        if not os.path.exists(breach_dir):
            logger.info(f"Breach data directory not found: {breach_dir}")
            logger.info("To enable: Create ./data/breaches/ and add public breach lists")
            return found_in_lists, answered

        logger.info(f"Scanning {breach_dir} for breach data...")
        # The address as a whole field: a substring test also "found"
        # a@b.de inside xa@b.de or a@b.dev.
        email_re = re.compile(
            rf"(?<![\w.%+-]){re.escape(email.strip())}(?![\w-]|\.\w)", re.IGNORECASE
        )

        try:
            # Scan all TXT files in breach directory
            for filename in os.listdir(breach_dir):
                if not filename.endswith('.txt'):
                    continue

                file_path = os.path.join(breach_dir, filename)
                logger.debug(f"Scanning file: {filename}")

                try:
                    # Use efficient line-by-line reading for large files
                    with open(file_path, encoding='utf-8', errors='ignore') as f:
                        for line_num, line in enumerate(f, 1):
                            # Check if email is in the line
                            if email_re.search(line):
                                found_in_lists.append({
                                    'source': f'Local List: {filename}',
                                    'file': filename,
                                    'line': line_num,
                                    'date': 'Unknown',
                                    'type': 'credential_dump',
                                    'description': f'Found in local breach file {filename}'
                                })
                                logger.warning(f"Email found in {filename} at line {line_num}")
                                break  # Stop after first match per file

                    answered = True
                except Exception as e:
                    logger.error(f"Error scanning {filename}: {e}")

        except Exception as e:
            logger.error(f"Error accessing breach directory: {e}")

        return found_in_lists, answered

    def _calculate_vulnerability_severity(self, results: dict) -> str:
        """
        Calculate vulnerability severity based on findings.

        Args:
            results: Vulnerability check results

        Returns:
            Severity: 'none', 'low', 'medium', 'high', 'critical'
        """
        if results.get('inconclusive'):
            return 'unknown'
        return classify_severity((results['leak_count'],), _VULNERABILITY_SEVERITY_LADDER)

    def _generate_security_recommendations(self, results: dict) -> list[str]:
        """
        Generate security recommendations based on findings.

        Args:
            results: Vulnerability check results

        Returns:
            List of recommendations
        """
        recommendations = []

        if results['vulnerable']:
            recommendations.extend([
                "⚠️ Email found in public breach data!",
                "🔒 IMMEDIATELY change all passwords associated with this email",
                "🔑 Enable Two-Factor Authentication (2FA) on all accounts",
                "📧 Consider using a new email address for sensitive accounts",
                "🔍 Monitor accounts for unauthorized access attempts",
                "💾 Use a password manager (Bitwarden, 1Password, etc.)",
                "🚨 Check bank/financial accounts for suspicious activity",
                "📱 Update security questions on important accounts"
            ])

            if results['severity'] == 'critical':
                recommendations.insert(1, "🚨 CRITICAL: Multiple leaks detected - URGENT action required!")

            # Source-specific recommendations
            # found_in entries look like "LeakCheck: GitHub", so match by name
            found_in = " ".join(results['found_in']).lower()
            if 'github' in found_in:
                recommendations.append("💻 GitHub leak detected - rotate all API keys and tokens")

            if 'paste' in found_in:
                recommendations.append("📋 Found in paste dump - credentials may be actively exploited")

        elif results.get('inconclusive'):
            recommendations.extend([
                "❔ Check could not be completed: no breach source answered",
                "🔁 Retry later or configure a breach source",
            ])
        else:
            recommendations.extend([
                "✅ No vulnerabilities found in public databases",
                "💡 Continue using strong, unique passwords",
                "🔐 Consider enabling 2FA as a preventive measure",
                "📊 Regularly check your accounts for suspicious activity"
            ])

        return recommendations

    def generate_vulnerability_report(self, email: str) -> str:
        """
        Generate human-readable vulnerability report.

        Args:
            email: Email address

        Returns:
            Formatted report string
        """
        results = self.check_vulnerability(email)

        width = _VULNERABILITY_REPORT_WIDTH
        rule = '=' * width

        lines = [
            "",
            rule,
            "EMAIL VULNERABILITY INTELLIGENCE REPORT",
            *section_header(f"Email: {email}", width),
            "",
        ]

        # Status
        if results['vulnerable']:
            lines += [
                "🚨 STATUS: VULNERABLE",
                "",
                f"   Leak Count: {results['leak_count']}",
                f"   Severity: {results['severity'].upper()}",
                f"   Found In: {', '.join(results['found_in']) if results['found_in'] else 'N/A'}",
                "",
            ]
        elif results.get('inconclusive'):
            lines += ["❔ STATUS: UNKNOWN", "", "   No breach source could be queried", ""]
        else:
            lines += ["✅ STATUS: CLEAN", "", "   No vulnerabilities detected in public databases", ""]

        # Breach Sources
        if results['breach_sources']:
            lines += section_header("BREACH SOURCES:", width)
            for breach in results['breach_sources']:
                lines += [
                    "",
                    f"📍 Source: {breach.get('source', 'Unknown')}",
                    f"   Date: {breach.get('date', 'Unknown')}",
                    f"   Type: {breach.get('type', 'Unknown')}",
                ]
                if 'description' in breach:
                    lines.append(f"   Details: {breach['description']}")

        # Recommendations
        lines += ["", *section_header("SECURITY RECOMMENDATIONS:", width)]
        lines.extend(results['recommendations'])

        # Hash Information
        lines += [
            "",
            *section_header("EMAIL HASHES (for anonymous lookups):", width),
            f"MD5:    {results['hashes']['md5']}",
            f"SHA1:   {results['hashes']['sha1']}",
            f"SHA256: {results['hashes']['sha256']}",
        ]

        # Footer
        lines += [
            "",
            rule,
            "Note: This check uses publicly available breach data.",
            "For complete protection:",
            "  • Use unique passwords for every account",
            "  • Enable 2FA wherever possible",
            "  • Use a reputable password manager",
            "  • Monitor accounts regularly",
            rule,
        ]

        return "\n".join(lines) + "\n"
