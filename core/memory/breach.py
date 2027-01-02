"""
Breach intelligence mixin for the memory store.
Handles breach/vulnerability data for email addresses.
"""

from copy import deepcopy

from utils.logger import Logger

from ._host import StoreHost
from .constants import find_email_entry, now_iso
from .persistence import serialized_update

logger = Logger.get(__name__)

# How many breach records / leak sources are kept per email.
MAX_STORED_BREACHES = 5
MAX_STORED_BREACH_SOURCES = 10

_DIVIDER = '=' * 60


def breach_name(breach: dict) -> str:
    """Return a breach's display name (HIBP uses ``Name``/``Title``, ours ``name``)."""
    return breach.get('Name') or breach.get('name') or breach.get('Title') or 'Unknown'


def breach_date(breach: dict) -> str:
    """Return a breach's date (HIBP uses ``BreachDate``, ours ``date``)."""
    return breach.get('BreachDate') or breach.get('date') or breach.get('Date') or 'Unknown'


class BreachIntelMixin(StoreHost):
    """Mixin providing breach intelligence operations."""

    def _find_email_entry(self, email: str) -> dict | None:
        """Stored entry for *email* (already normalized), or None."""
        return find_email_entry(self.data, email)

    @serialized_update
    def update_email_breach_info(
        self, email: str, breach_info: dict | None, vuln_info: dict | None = None
    ) -> bool:
        """
        Update breach/vulnerability information for an email.

        Args:
            email: Email address to update
            breach_info: Breach data from HIBP or similar
            vuln_info: Vulnerability data from leak checks

        Returns:
            True if updated, False if email not found
        """
        email = email.lower().strip()
        entry = self._find_email_entry(email)

        if not entry:
            sanitized_email = self._sanitize_email_for_logging(email)
            logger.warning(f"Email {sanitized_email} not found in memory for breach update")
            return False

        metadata = dict(entry.get("metadata") or {})
        stored = dict(metadata.get("breach_data") or {})
        now = now_iso()
        stored['last_attempted'] = now

        # An inconclusive check (no source answered) says nothing: stored as
        # "not pwned" it showed SAFE and erased an earlier COMPROMISED result.
        if breach_info and breach_info.get('inconclusive') and not breach_info.get('pwned'):
            if 'hibp' not in stored:
                stored['hibp'] = {'inconclusive': True}
            breach_info = None
        if vuln_info and vuln_info.get('inconclusive') and not vuln_info.get('vulnerable'):
            if 'vulnerability' not in stored:
                stored['vulnerability'] = {'inconclusive': True}
            vuln_info = None

        # A check that some sources did not answer cannot withdraw an earlier hit
        if (
            breach_info and breach_info.get('sources_failed') and not breach_info.get('pwned')
            and (stored.get('hibp') or {}).get('pwned')
        ):
            breach_info = None
        if (
            vuln_info and vuln_info.get('sources_failed') and not vuln_info.get('vulnerable')
            and (stored.get('vulnerability') or {}).get('vulnerable')
        ):
            vuln_info = None

        # "Last checked" dates the stored result: an inconclusive check keeps
        # the earlier result, so it must not make that result look current.
        if breach_info or vuln_info:
            stored['last_checked'] = now

        if breach_info:
            stored['hibp'] = {
                'pwned': breach_info.get('pwned', False),
                'breach_count': breach_info.get('breach_count', 0),
                'paste_count': breach_info.get('paste_count', 0),
                'severity': breach_info.get('severity', 'none'),
                'last_breach': breach_info.get('last_breach'),
                'breaches': breach_info.get('breaches', [])[:MAX_STORED_BREACHES],
                'sources_failed': breach_info.get('sources_failed', []),
            }

        if vuln_info:
            stored['vulnerability'] = {
                'vulnerable': vuln_info.get('vulnerable', False),
                'leak_count': vuln_info.get('leak_count', 0),
                'severity': vuln_info.get('severity', 'none'),
                'found_in': vuln_info.get('found_in', []),
                'breach_sources': vuln_info.get('breach_sources', [])[:MAX_STORED_BREACH_SOURCES],
                'sources_failed': vuln_info.get('sources_failed', []),
            }

        metadata["breach_data"] = deepcopy(stored)
        emails = self.data["emails"].copy()
        emails[emails.index(entry)] = {**entry, "metadata": metadata, "last_updated": now}
        if not self._replace_category("emails", emails):
            return False

        sanitized_email = self._sanitize_email_for_logging(email)
        logger.info(f"Updated breach info for email: {sanitized_email}")
        return True

    def get_email_with_breach_info(self, email: str) -> dict | None:
        """
        Get email entry with formatted breach information.

        Args:
            email: Email address to retrieve

        Returns:
            Dictionary with email and breach data, or None if not found
        """
        email = email.lower().strip()
        entry = self._find_email_entry(email)

        if not entry:
            return None

        # Format breach data for display
        result = {
            'email': entry['value'],
            'added_at': entry.get('added_at'),
            'last_updated': entry.get('last_updated'),
            'metadata': entry.get('metadata', {}),
            'breach_summary': None
        }

        breach_data = entry.get('metadata', {}).get('breach_data', {})
        if breach_data:
            summary = {
                'last_checked': breach_data.get('last_checked'),
                'status': 'SAFE',
                'details': []
            }

            # HIBP data
            hibp = breach_data.get('hibp') or {}
            if hibp.get('pwned'):
                summary['status'] = 'COMPROMISED'
                summary['details'].append({
                    'type': 'Data Breach',
                    'severity': (hibp.get('severity') or 'unknown').upper(),
                    'breach_count': hibp.get('breach_count', 0),
                    'paste_count': hibp.get('paste_count', 0),
                    'last_breach': hibp.get('last_breach'),
                    'breaches': hibp.get('breaches', [])
                })

            # Vulnerability data
            vuln = breach_data.get('vulnerability') or {}
            if vuln.get('vulnerable'):
                if summary['status'] == 'SAFE':
                    summary['status'] = 'EXPOSED'
                summary['details'].append({
                    'type': 'Public Leak',
                    'severity': (vuln.get('severity') or 'unknown').upper(),
                    'leak_count': vuln.get('leak_count', 0),
                    'found_in': vuln.get('found_in', []),
                    'sources': vuln.get('breach_sources', [])
                })

            # Nothing found, but not every check got an answer: not SAFE
            if summary['status'] == 'SAFE' and (
                hibp.get('inconclusive') or vuln.get('inconclusive')
            ):
                summary['status'] = 'UNKNOWN'
            elif summary['status'] == 'SAFE' and (hibp.get('sources_failed') or vuln.get('sources_failed')):
                summary['status'] = 'INCOMPLETE'
            result['breach_summary'] = summary

        return deepcopy(result)

    def format_email_breach_report(self, email: str) -> str:
        """
        Generate formatted breach report for an email.

        Args:
            email: Email address

        Returns:
            Formatted report string
        """
        info = self.get_email_with_breach_info(email)

        if not info:
            return f"Email {email} not found in memory."

        report = f"\n{_DIVIDER}\n"
        report += "EMAIL BREACH REPORT (from Memory)\n"
        report += f"{_DIVIDER}\n"
        report += f"Email: {info['email']}\n"
        report += f"Added: {info.get('added_at', 'Unknown')}\n"

        if info.get('last_updated'):
            report += f"Updated: {info['last_updated']}\n"

        breach_summary = info.get('breach_summary')
        if not breach_summary:
            report += "\n❓ Status: NO SCAN DATA\n"
            report += "   Run a breach scan to check this email.\n"
        else:
            report += self._format_breach_summary(breach_summary)

        report += f"{_DIVIDER}\n"
        return report

    def _format_breach_summary(self, breach_summary: dict) -> str:
        """Format the status line and detail sections of a breach summary."""
        status_lines = {
            'SAFE': "\n✅ Status: SAFE\n",
            'EXPOSED': "\n🔓 Status: EXPOSED\n",
            'COMPROMISED': "\n🚨 Status: COMPROMISED\n",
            'INCOMPLETE': "\n❔ Status: NO HITS, but some breach sources did not answer\n",
            'UNKNOWN': "\n❔ Status: UNKNOWN (no breach source answered)\n",
        }
        status = breach_summary.get('status', 'UNKNOWN')
        last_checked = breach_summary.get('last_checked') or 'Never'

        text = status_lines.get(status, "")
        text += f"   Last Checked: {last_checked}\n\n"

        for detail in breach_summary.get('details', []):
            text += f"{_DIVIDER}\n"
            text += f"{detail['type']} - Severity: {detail['severity']}\n"
            text += f"{_DIVIDER}\n"

            if detail['type'] == 'Data Breach':
                text += self._format_data_breach_detail(detail)
            elif detail['type'] == 'Public Leak':
                text += self._format_public_leak_detail(detail)

            text += "\n"
        return text

    @staticmethod
    def _format_data_breach_detail(detail: dict) -> str:
        """Format a single data-breach detail section."""
        text = f"Breach Count: {detail['breach_count']}\n"
        text += f"Paste Count: {detail['paste_count']}\n"
        if detail.get('last_breach'):
            text += f"Last Breach: {detail['last_breach']}\n"

        if detail.get('breaches'):
            text += "\nKnown Breaches:\n"
            for i, breach in enumerate(detail['breaches'], 1):
                if isinstance(breach, dict):
                    text += f"  {i}. {breach_name(breach)} ({breach_date(breach)})\n"
                else:
                    text += f"  {i}. {breach}\n"
        return text

    @staticmethod
    def _format_public_leak_detail(detail: dict) -> str:
        """Format a single public-leak detail section."""
        text = f"Leak Count: {detail['leak_count']}\n"
        if detail.get('found_in'):
            text += f"Found in: {', '.join(detail['found_in'])}\n"

        if detail.get('sources'):
            text += "\nLeak Sources:\n"
            for i, source in enumerate(detail['sources'], 1):
                if isinstance(source, dict):
                    src_name = source.get('source', 'Unknown')
                    src_type = source.get('type', 'unknown')
                    text += f"  {i}. {src_name} ({src_type})\n"
                else:
                    text += f"  {i}. {source}\n"
        return text
