"""
Export/import mixin for the memory store.
Handles JSON export, snapshot generation, and JSON import.
"""

import json
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import TextIO

from utils.logger import Logger
from utils.private_files import private_file_writer

from .constants import CATEGORIES

logger = Logger.get(__name__)

SNAPSHOT_DIVIDER = "═══════════════════════════════════════════════════════════"


class ExportImportMixin:
    """Mixin providing export and import operations."""

    def export_to_json(self, filepath: str) -> bool:
        """
        Export memory to a JSON file.

        Args:
            filepath: Export destination

        Returns:
            True on success
        """
        try:
            with private_file_writer(filepath) as f:
                json.dump(self.data, f, indent=2, ensure_ascii=False)
            logger.info(f"Exported memory to {filepath}")
            return True
        except Exception as e:
            logger.error(f"Error exporting memory: {e}")
            return False

    def export_memory_snapshot(self, export_dir: str = "data/exports") -> dict:
        """
        Export current memory state to a timestamped file with both JSON and readable formats.

        Args:
            export_dir: Directory for exports (default: data/exports)

        Returns:
            Dictionary with export details (filepath, timestamp, counts)
        """
        try:
            # Create export directory if it doesn't exist
            export_path = Path(export_dir)
            export_path.mkdir(parents=True, exist_ok=True)

            # Generate timestamp-based filename
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            json_file = export_path / f"memory_export_{timestamp}.json"
            txt_file = export_path / f"memory_export_{timestamp}.txt"

            # Export JSON (complete data); both files hold PII -> owner-only
            with private_file_writer(json_file) as f:
                json.dump(self.data, f, indent=2, ensure_ascii=False)

            # Export human-readable text
            with private_file_writer(txt_file) as f:
                stats = self._write_snapshot_header_and_summary(f)
                for section in self._snapshot_sections():
                    self._write_snapshot_section(f, *section)

            logger.info(f"Memory snapshot exported to {export_dir}/memory_export_{timestamp}.*")
            return {
                'success': True,
                'json_file': str(json_file),
                'txt_file': str(txt_file),
                'timestamp': timestamp,
                'total_entries': stats['total_entries'],
                'categories': {
                    'emails': stats['emails'],
                    'phones': stats['phones'],
                    'ips': stats['ips'],
                    'usernames': stats['usernames'],
                    'domains': stats['domains'],
                    'notes': stats['notes']
                }
            }

        except Exception as e:
            logger.error(f"Error creating memory snapshot: {e}", exc_info=True)
            return {
                'success': False,
                'error': str(e)
            }

    def _write_snapshot_header_and_summary(self, f: TextIO) -> dict:
        """Write the snapshot header and summary block; return the summary stats."""
        f.write(f"{SNAPSHOT_DIVIDER}\n")
        f.write(f"  CrawlLama Memory Export - {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
        f.write(f"{SNAPSHOT_DIVIDER}\n\n")

        # Summary — BUG FIX: was self.get_stats(), now self.get_summary()
        stats = self.get_summary()
        f.write("SUMMARY:\n")
        f.write(f"  Total Entries: {stats['total_entries']}\n")
        f.write(f"  Emails: {stats['emails']}\n")
        f.write(f"  Phones: {stats['phones']}\n")
        f.write(f"  IPs: {stats['ips']}\n")
        f.write(f"  Usernames: {stats['usernames']}\n")
        f.write(f"  Domains: {stats['domains']}\n")
        f.write(f"  Notes: {stats['notes']}\n\n")
        return stats

    def _snapshot_sections(self) -> list[tuple]:
        """(category, title, icon, label, details) for each snapshot section, in order."""
        return [
            ('emails', "EMAILS", "📧", _entry_value, self._write_email_details),
            ('phones', "PHONE NUMBERS", "📱", _entry_value,
             _metadata_lines(("country", "Country"), ("carrier", "Carrier"))),
            ('ips', "IP ADDRESSES", "🌐", _entry_value, _metadata_lines(("location", "Location"))),
            ('usernames', "USERNAMES", "👤", _entry_value, _write_platforms),
            ('domains', "DOMAINS", "🔗", _entry_value, _no_details),
            ('notes', "NOTES", "📝", _note_preview, _write_note_category),
        ]

    def _write_snapshot_section(
        self,
        f: TextIO,
        category: str,
        title: str,
        icon: str,
        label: Callable[[dict], str],
        details: Callable[[TextIO, dict], None],
    ) -> None:
        """Write one category: heading, then per entry its label, added date and details."""
        entries = self.data.get(category)
        if not entries:
            return

        f.write(f"═══ {title} ═══\n\n")
        for entry in entries:
            f.write(f"{icon} {label(entry)}\n")
            f.write(f"   Added: {entry.get('added_at', 'N/A')}\n")
            details(f, entry)
            f.write("\n")

    def _write_email_details(self, f: TextIO, email: dict) -> None:
        f.write(f"   User: {email.get('user_id', 'default')}\n")
        self._write_snapshot_breach_info(f, email)

    def _write_snapshot_breach_info(self, f: TextIO, email: dict) -> None:
        """Write breach data for a single email entry, if available."""
        breach_data = email.get('metadata', {}).get('breach_data', {})
        if not breach_data:
            return

        hibp = breach_data.get('hibp', {})
        vuln = breach_data.get('vulnerability', {})

        if hibp and hibp.get('pwned'):
            f.write("   ⚠️  BREACH STATUS: COMPROMISED\n")
            f.write(f"       Breaches: {hibp.get('breach_count', 0)}\n")
            f.write(f"       Pastes: {hibp.get('paste_count', 0)}\n")

        if vuln and vuln.get('vulnerable'):
            f.write("   🔓 VULNERABILITY: EXPOSED\n")
            f.write(f"       Leak Count: {vuln.get('leak_count', 0)}\n")
            f.write(f"       Sources: {', '.join(vuln.get('found_in', [])[:3])}\n")

    def import_from_json(self, filepath: str, merge: bool = True) -> bool:
        """
        Import memory from a JSON file.

        Args:
            filepath: Import source
            merge: If True, merge with existing data; if False, replace

        Returns:
            True on success
        """
        try:
            with open(filepath, encoding='utf-8') as f:
                imported_data = json.load(f)

            if merge:
                # Merge data
                for category in CATEGORIES:
                    items = imported_data.get(category)
                    if not isinstance(items, list):
                        continue
                    target = self.data.setdefault(category, [])
                    # Notes are keyed by 'text', all other categories by 'value'
                    key = 'text' if category == 'notes' else 'value'
                    seen = {item.get(key) for item in target if isinstance(item, dict)}
                    for item in items:
                        if isinstance(item, dict) and key in item and item[key] not in seen:
                            target.append(item)
                            seen.add(item[key])
            else:
                # Replace data, keeping the required default structure
                data = self._default_data()
                data.update(imported_data)
                self.data = data

            self._save()
            logger.info(f"Imported memory from {filepath}")
            return True
        except Exception as e:
            logger.error(f"Error importing memory: {e}")
            return False


def _entry_value(entry: dict) -> str:
    return entry['value']


def _note_preview(note: dict) -> str:
    text = note['text']
    return f"{text[:100]}{'...' if len(text) > 100 else ''}"


def _no_details(f: TextIO, entry: dict) -> None:
    pass


def _metadata_lines(*fields: tuple[str, str]) -> Callable[[TextIO, dict], None]:
    """Detail writer printing ``Label: value`` for each metadata field that is set."""
    def write(f: TextIO, entry: dict) -> None:
        metadata = entry.get('metadata', {})
        for key, label in fields:
            if metadata.get(key):
                f.write(f"   {label}: {metadata[key]}\n")
    return write


def _write_platforms(f: TextIO, entry: dict) -> None:
    platforms = entry.get('metadata', {}).get('platforms')
    if platforms:
        f.write(f"   Platforms: {', '.join(platforms[:5])}\n")


def _write_note_category(f: TextIO, note: dict) -> None:
    if note.get('category'):
        f.write(f"   Category: {note['category']}\n")
