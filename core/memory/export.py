"""
Export/import mixin for the memory store.
Handles JSON export, snapshot generation, and JSON import.
"""

from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import TextIO

from utils.logger import Logger
from utils.private_files import private_file_writer, read_private_json, regular_file_revision, reserve_export_paths

from ._host import StoreHost
from .constants import CATEGORIES
from .operations import memory_summary
from .persistence import serialized_update
from .validation import entry_key, validate_memory_data

logger = Logger.get(__name__)

SNAPSHOT_DIVIDER = "═══════════════════════════════════════════════════════════"


class ExportImportMixin(StoreHost):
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
            store = Path(self.memory_file).resolve()
            protected = {store, Path(f"{store}.lock"), Path(f"{store}.commit.lock")}
            if Path(filepath).resolve() in protected:
                logger.warning("Cannot export over the active memory store or its locks")
                return False
            self._write_data(filepath)
            logger.info("Memory exported")
            return True
        except Exception as e:
            logger.error("Memory export failed (%s)", type(e).__name__)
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

            created = datetime.now()
            timestamp = created.strftime("%Y%m%d_%H%M%S")
            base = export_path / f"memory_export_{timestamp}"
            # Store commits replace self.data. Keep both files on one revision.
            data = self.data
            stats = memory_summary(data)
            with reserve_export_paths(base, ".json", ".txt") as (json_file, txt_file):
                self._write_data(json_file, data)
                with private_file_writer(txt_file) as f:
                    self._write_snapshot_header_and_summary(f, created, stats)
                    for category, *section in self._snapshot_sections():
                        self._write_snapshot_section(f, data[category], *section)

            logger.info("Memory snapshot exported to %s", json_file)
            return {
                'success': True,
                'json_file': str(json_file),
                'txt_file': str(txt_file),
                'timestamp': timestamp,
                'total_entries': stats['total_entries'],
                'categories': {category: stats[category] for category in CATEGORIES}
            }

        except Exception as e:
            logger.error(f"Error creating memory snapshot: {e}", exc_info=True)
            return {
                'success': False,
                'error': str(e)
            }

    @staticmethod
    def _write_snapshot_header_and_summary(f: TextIO, created: datetime, stats: dict) -> None:
        """Write the snapshot header and summary block."""
        f.write(f"{SNAPSHOT_DIVIDER}\n")
        f.write(f"  CrawlLama Memory Export - {created.strftime('%Y-%m-%d %H:%M:%S')}\n")
        f.write(f"{SNAPSHOT_DIVIDER}\n\n")

        f.write("SUMMARY:\n")
        f.write(f"  Total Entries: {stats['total_entries']}\n")
        f.write(f"  Emails: {stats['emails']}\n")
        f.write(f"  Phones: {stats['phones']}\n")
        f.write(f"  IPs: {stats['ips']}\n")
        f.write(f"  Usernames: {stats['usernames']}\n")
        f.write(f"  Domains: {stats['domains']}\n")
        f.write(f"  Notes: {stats['notes']}\n\n")

    def _snapshot_sections(self) -> list[tuple]:
        """(category, title, icon, label, details) for each snapshot section, in order."""
        return [
            ('emails', "EMAILS", "📧", _entry_value, self._write_email_details),
            ('phones', "PHONE NUMBERS", "📱", _entry_value,
             _metadata_lines(("country", "Country"), ("carrier", "Carrier"))),
            ('ips', "IP ADDRESSES", "🌐", _entry_value, _write_ip_location),
            ('usernames', "USERNAMES", "👤", _entry_value, _write_platforms),
            ('domains', "DOMAINS", "🔗", _entry_value, _no_details),
            ('notes', "NOTES", "📝", _note_preview, _write_note_category),
        ]

    def _write_snapshot_section(
        self,
        f: TextIO,
        entries: list[dict],
        title: str,
        icon: str,
        label: Callable[[dict], str],
        details: Callable[[TextIO, dict], None],
    ) -> None:
        """Write one category: heading, then per entry its label, added date and details."""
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

    @serialized_update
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
            source = Path(filepath).resolve(strict=True)
            revision = regular_file_revision(source)
            raw, opened = read_private_json(source, strict=True)
            imported_data = validate_memory_data(raw)
            if revision != opened or regular_file_revision(source) != opened:
                raise OSError("Memory import changed during read")

            if merge:
                candidate = self.data.copy()
                for category in CATEGORIES:
                    if not imported_data.get(category):
                        continue
                    key = entry_key(category)
                    target = self.data[category].copy()
                    seen = {item[key] for item in target}
                    for item in imported_data[category]:
                        if item[key] not in seen:
                            target.append(item)
                            seen.add(item[key])
                    candidate[category] = target
            else:
                candidate = self._default_data() | imported_data

            self._validate_import_quotas(candidate)
            if not self._commit_data(candidate):
                return False
            logger.info("Memory imported")
            return True
        except Exception as e:
            logger.error("Memory import failed (%s)", type(e).__name__)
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


def _write_ip_location(f: TextIO, entry: dict) -> None:
    """IP lookups store a ``geolocation`` dict (city, country); ``location`` is the legacy text."""
    metadata = entry.get('metadata', {})
    location = metadata.get('location')
    geo = metadata.get('geolocation')
    if not location and isinstance(geo, dict):
        location = ", ".join(str(geo[k]) for k in ('city', 'region', 'country') if geo.get(k))
    if location:
        f.write(f"   Location: {location}\n")


def _write_platforms(f: TextIO, entry: dict) -> None:
    platforms = entry.get('metadata', {}).get('platforms')
    if platforms:
        f.write(f"   Platforms: {', '.join(platforms[:5])}\n")


def _write_note_category(f: TextIO, note: dict) -> None:
    if note.get('category'):
        f.write(f"   Category: {note['category']}\n")
