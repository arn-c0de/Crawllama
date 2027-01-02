"""Comprehensive Audit Logging System.

Provides structured audit logging for all security-relevant events.
Logs are stored in JSON format with rotation for compliance and forensics.

Security Features:
- Structured JSON logging
- Automatic log rotation
- Sensitive data redaction
- Tamper-evident logging (optional)
- Compliance-ready format
- Search and filter capabilities

Example Usage:
    audit_logger = AuditLogger()

    # Log an event
    audit_logger.log_event(
        event_type="authentication",
        action="api_key_verify",
        user_id="user_123",
        status="success",
        metadata={"ip": "192.168.1.1"}
    )
"""
import json
import logging
import os
import re
import secrets
import threading
from collections.abc import Iterator
from datetime import datetime
from ipaddress import ip_address
from pathlib import Path
from typing import IO, Any

from utils.datetime_utils import ensure_aware, utcnow
from utils.logger import Logger, SecureRotatingFileHandler
from utils.private_files import open_private_regular
from utils.sanitize import redact_urls_in_text
from utils.singleton import lazy_singleton
from utils.units import BYTES_PER_MB

# Kept under the old private name for existing imports.
_SecureRotatingFileHandler = SecureRotatingFileHandler

logger = Logger.get(__name__)

_REDACTED = "***REDACTED***"

# Keys whose values must never be written to the audit log in clear text.
_SENSITIVE_KEY_RE = re.compile(
    r"(pass(word|wd|phrase)?|secret|token|api[_-]?key|apikey|"
    r"authorization|auth|credential|cookie|session|private[_-]?key)",
    re.IGNORECASE,
)
_IP_FIELDS = {"ip", "ip_address", "client_ip", "remote_addr", "remote_ip"}

# Inline `key=value` / `key: value` secrets embedded in free-text (e.g. error strings).
_INLINE_SECRET_RE = re.compile(
    r"(?i)\b(pass(?:word|wd|phrase)?|secret|token|api[_-]?key|apikey|"
    # an optional quote after the name covers JSON: {"api_key": "..."}
    r"authorization|credential|private[_-]?key)\b[\"']?[^\S\r\n]*[=:][^\S\r\n]*"
    r"(?:(?:Bearer|Basic)[ \t]+)?(?:\"[^\"\r\n]*(?:\"|$)|'[^'\r\n]*(?:'|$)|\S+)"
)


# Bare credentials without a "key=" in front ("invalid key sk-proj-...").
_BARE_SECRET_RE = re.compile(
    r"\b(?:sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|"
    r"xox[baprs]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{16}|(?:Bearer|Basic)[ \t]+[A-Za-z0-9._~+/=-]{16,})"
)


def _redact_sensitive(value: Any) -> Any:
    """Recursively redact sensitive values before they reach the audit log.

    Mapping entries whose key looks sensitive are masked wholesale; free-text
    strings have inline ``secret=...`` pairs scrubbed. This implements the
    "sensitive data redaction" guarantee documented for this module.
    """
    if isinstance(value, dict):
        return {
            k: (_REDACTED if isinstance(k, str) and (k.lower() in _IP_FIELDS or _SENSITIVE_KEY_RE.search(k))
                else _redact_sensitive(v))
            for k, v in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_redact_sensitive(v) for v in value]
    if isinstance(value, str):
        text = _INLINE_SECRET_RE.sub(lambda m: f"{m.group(1)}={_REDACTED}", redact_urls_in_text(value))
        return _BARE_SECRET_RE.sub(_REDACTED, text)
    return value


def _redact_audit_client(event: dict[str, Any]) -> dict[str, Any]:
    """Mask client addresses in new events and records written by older versions."""
    user_id = event.get("user_id")
    address = event.get("ip_address")
    if address is not None:
        event["ip_address"] = _REDACTED
        if user_id == address:
            event["user_id"] = _REDACTED
    if isinstance(user_id, str):
        try:
            ip_address(user_id)
        except ValueError:
            pass
        else:
            event["user_id"] = _REDACTED
    return event


class AuditEvent:
    """Structured audit event."""

    def __init__(
        self,
        event_type: str,
        action: str,
        user_id: str,
        status: str,
        ip_address: str | None = None,
        endpoint: str | None = None,
        method: str | None = None,
        status_code: int | None = None,
        response_time: float | None = None,
        error: str | None = None,
        metadata: dict[str, Any] | None = None
    ):
        """Initialize audit event.

        Args:
            event_type: Type of event (authentication, authorization, data_access, etc.)
            action: Specific action taken
            user_id: User identifier (hashed API key or session ID)
            status: Event status (success, failure, denied)
            ip_address: Client IP address
            endpoint: API endpoint accessed
            method: HTTP method
            status_code: HTTP status code
            response_time: Request processing time in seconds
            error: Error message if failed
            metadata: Additional event metadata
        """
        self.event_id = self._generate_event_id()
        self.timestamp = utcnow().isoformat()
        self.event_type = event_type
        self.action = action
        self.user_id = user_id
        self.status = status
        self.ip_address = ip_address
        self.endpoint = endpoint
        self.method = method
        self.status_code = status_code
        self.response_time = response_time
        self.error = error
        self.metadata = metadata or {}

    def _generate_event_id(self) -> str:
        """Generate unique event ID."""
        return secrets.token_urlsafe(16)

    def to_dict(self) -> dict[str, Any]:
        """Convert event to dictionary, redacting any sensitive values."""
        return _redact_audit_client({
            "event_id": self.event_id,
            "timestamp": self.timestamp,
            "event_type": self.event_type,
            "action": self.action,
            "user_id": self.user_id,
            "status": self.status,
            "ip_address": self.ip_address,
            "endpoint": self.endpoint,
            "method": self.method,
            "status_code": self.status_code,
            "response_time": self.response_time,
            "error": _redact_sensitive(self.error),
            "metadata": _redact_sensitive(self.metadata)
        })

    def to_json(self) -> str:
        """Convert event to JSON string."""
        return json.dumps(self.to_dict(), default=str)


# Device, inode, size and mtime_ns of an opened file. A rollover only renames a
# rotated file, so its identity, unlike its path, stays valid until it changes.
_FileIdentity = tuple[int, int, int, int]


class AuditLogger:
    """Audit logging manager with structured JSON output."""

    def __init__(
        self,
        log_dir: str = "logs",
        log_file: str = "audit.json",
        max_bytes: int = 10 * BYTES_PER_MB,  # 10MB
        backup_count: int = 10
    ):
        """Initialize audit logger.

        Args:
            log_dir: Directory for audit logs
            log_file: Audit log filename
            max_bytes: Maximum size per log file before rotation
            backup_count: Number of rotated log files to keep
        """
        self.log_dir = Path(log_dir)
        self.log_dir.mkdir(parents=True, exist_ok=True)
        # Audit logs may contain PII (IPs, user ids) — keep them owner-only.
        self._restrict_permissions(self.log_dir, 0o700)

        self.log_path = self.log_dir / log_file

        # Create rotating file handler that re-tightens perms on every rollover.
        self.handler = _SecureRotatingFileHandler(
            self.log_path,
            maxBytes=max_bytes,
            backupCount=backup_count,
            encoding='utf-8'
        )

        # A logger of its own, deliberately outside the registry: getLogger("audit")
        # would be shared, so every further AuditLogger would add its handler to it.
        self.logger = logging.Logger("audit")  # noqa: LOG001
        self.logger.setLevel(logging.INFO)
        self.logger.addHandler(self.handler)
        self.logger.propagate = False  # Don't propagate to root logger

        # Event counts of rotated files for get_stats(), keyed by file identity.
        self._rotated_counts: dict[_FileIdentity, dict[str, int]] = {}
        self._rotated_counts_lock = threading.Lock()

        logger.info(f"Audit logger initialized: {self.log_path}")

    @staticmethod
    def _restrict_permissions(path: Path, mode: int) -> None:
        """Best-effort tighten filesystem permissions (no-op where unsupported)."""
        try:
            if path.exists():
                path.chmod(mode)
        except OSError as e:  # e.g. unsupported filesystem / Windows
            logger.debug(f"Could not set permissions {oct(mode)} on {path}: {e}")

    def log_event(
        self,
        event_type: str,
        action: str,
        user_id: str,
        status: str,
        **kwargs
    ):
        """Log an audit event.

        Args:
            event_type: Type of event
            action: Action performed
            user_id: User identifier
            status: Event status
            **kwargs: Additional event fields
        """
        event = AuditEvent(
            event_type=event_type,
            action=action,
            user_id=user_id,
            status=status,
            **kwargs
        )

        # Log as JSON
        self.logger.info(event.to_json())

    def log_authentication(
        self,
        user_id: str,
        status: str,
        ip_address: str | None = None,
        error: str | None = None
    ):
        """Log authentication event."""
        self.log_event(
            event_type="authentication",
            action="api_key_verify",
            user_id=user_id,
            status=status,
            ip_address=ip_address,
            error=error
        )

    def log_authorization(
        self,
        user_id: str,
        role: str,
        endpoint: str,
        status: str,
        required_role: str | None = None
    ):
        """Log authorization event."""
        self.log_event(
            event_type="authorization",
            action="role_check",
            user_id=user_id,
            status=status,
            endpoint=endpoint,
            metadata={"role": role, "required_role": required_role}
        )

    def log_data_access(
        self,
        user_id: str,
        action: str,
        resource: str,
        status: str,
        ip_address: str | None = None
    ):
        """Log data access event."""
        self.log_event(
            event_type="data_access",
            action=action,
            user_id=user_id,
            status=status,
            ip_address=ip_address,
            metadata={"resource": resource}
        )

    def log_config_change(
        self,
        user_id: str,
        config_key: str,
        old_value: Any,
        new_value: Any,
        ip_address: str | None = None
    ):
        """Log configuration change."""
        def display_value(value: Any) -> str:
            if _SENSITIVE_KEY_RE.search(config_key):
                return _REDACTED
            return str(_redact_sensitive(value))[:100]

        self.log_event(
            event_type="configuration",
            action="config_update",
            user_id=user_id,
            status="success",
            ip_address=ip_address,
            metadata={
                "config_key": config_key,
                "old_value": display_value(old_value),
                "new_value": display_value(new_value)
            }
        )

    def log_security_event(
        self,
        event_subtype: str,
        user_id: str,
        status: str,
        ip_address: str | None = None,
        details: str | None = None
    ):
        """Log security-specific event (CSRF, rate limit, etc.)."""
        self.log_event(
            event_type="security",
            action=event_subtype,
            user_id=user_id,
            status=status,
            ip_address=ip_address,
            metadata={"details": details}
        )

    def log_api_request(
        self,
        user_id: str,
        endpoint: str,
        method: str,
        status_code: int,
        response_time: float,
        ip_address: str | None = None,
        error: str | None = None
    ):
        """Log API request."""
        status = "success" if 200 <= status_code < 400 else "failure"

        self.log_event(
            event_type="api_request",
            action=f"{method} {endpoint}",
            user_id=user_id,
            status=status,
            endpoint=endpoint,
            method=method,
            status_code=status_code,
            response_time=response_time,
            ip_address=ip_address,
            error=error
        )

    def search_logs(
        self,
        event_type: str | None = None,
        user_id: str | None = None,
        status: str | None = None,
        start_time: datetime | None = None,
        end_time: datetime | None = None,
        limit: int = 100
    ) -> list[dict[str, Any]]:
        """Search audit logs with filters.

        Args:
            event_type: Filter by event type
            user_id: Filter by user ID
            status: Filter by status
            start_time: Filter by start timestamp
            end_time: Filter by end timestamp
            limit: Maximum number of results

        Returns:
            List of matching audit events
        """
        results: list[dict[str, Any]] = []

        if limit <= 0:
            return results

        for log_file in self._log_files_newest_first():
            try:
                for line in self._lines_newest_first(log_file):
                    event = self._parse_event(line)
                    if event is None:
                        continue
                    _redact_audit_client(event)
                    try:
                        if not self._event_matches(event, event_type, user_id, status, start_time, end_time):
                            continue
                    except (ValueError, TypeError):
                        continue  # unusable timestamp

                    if "metadata" in event:
                        event["metadata"] = _redact_sensitive(event["metadata"])
                    results.append(event)
                    if len(results) >= limit:
                        return results
            except FileNotFoundError:
                continue  # The file may have rotated since listing it.
            except OSError as error:
                logger.error("Failed to read audit log (%s)", type(error).__name__)

        return results

    @staticmethod
    def _parse_event(line: bytes) -> dict[str, Any] | None:
        """Decode one log line; None for anything that is not a JSON object."""
        try:
            event = json.loads(line.decode("utf-8"))
        except (ValueError, RecursionError):
            return None
        return event if isinstance(event, dict) else None

    @staticmethod
    def _lines_newest_first(path: Path) -> Iterator[bytes]:
        """Read backwards in blocks so a small query can stop near EOF."""
        with open(path, "rb", opener=open_private_regular) as stream:
            position = stream.seek(0, 2)
            tail = []
            while position:
                size = min(position, 65536)
                position -= size
                stream.seek(position)
                parts = stream.read(size).split(b"\n")
                if len(parts) > 1:
                    tail.append(parts.pop())
                    yield b"".join(reversed(tail))
                    tail.clear()
                    yield from reversed(parts[1:])
                tail.append(parts[0])
            if tail:
                yield b"".join(reversed(tail))

    def _log_files_newest_first(self) -> list[Path]:
        """Return the current log file followed by existing rotated files."""
        candidates = [self.log_path]
        candidates.extend(Path(f"{self.log_path}.{i}") for i in range(1, self.handler.backupCount + 1))
        return [path for path in candidates if path.exists()]

    @staticmethod
    def _event_matches(
        event: dict[str, Any],
        event_type: str | None,
        user_id: str | None,
        status: str | None,
        start_time: datetime | None,
        end_time: datetime | None,
    ) -> bool:
        """Return True if an audit event passes all given filters."""
        if event_type and event.get("event_type") != event_type:
            return False
        if user_id and event.get("user_id") != user_id:
            return False
        if status and event.get("status") != status:
            return False
        if start_time or end_time:
            event_time = ensure_aware(datetime.fromisoformat(event.get("timestamp", "")))
            earliest, latest = ensure_aware(start_time), ensure_aware(end_time)
            if earliest is not None and event_time < earliest:
                return False
            if latest is not None and event_time > latest:
                return False
        return True

    def get_stats(self) -> dict[str, Any]:
        """Get audit log statistics across the current and all rotated files.

        Returns:
            Dictionary with log statistics
        """
        file_size_bytes = 0
        total_events = 0
        event_types: dict[str, int] = {}

        seen: set[_FileIdentity] = set()
        for log_file in self._log_files_newest_first():
            counts: dict[str, int] = {}
            try:
                with open(log_file, "rb", opener=open_private_regular) as f:
                    info = os.fstat(f.fileno())
                    file_size_bytes += info.st_size
                    # Only the live file is appended to; parsing up to ~10 MB
                    # per rotated file on every call is avoidable.
                    if log_file == self.log_path:
                        self._count_event_types(f, counts)
                    else:
                        identity = self._file_identity(info)
                        seen.add(identity)
                        counts = self._rotated_event_types(f, identity, counts)
            except FileNotFoundError:
                pass  # The file may have rotated since listing it.
            except Exception as e:
                logger.error("Failed to get audit stats (%s)", type(e).__name__)
            # Merged even after a read error, which keeps the lines counted so far.
            for event_type, number in counts.items():
                total_events += number
                event_types[event_type] = event_types.get(event_type, 0) + number

        with self._rotated_counts_lock:
            # Forget files that a rollover has deleted since.
            for identity in self._rotated_counts.keys() - seen:
                del self._rotated_counts[identity]
        return {
            "log_file": str(self.log_path),
            "file_size_bytes": file_size_bytes,
            "total_events": total_events,
            "event_types": event_types,
        }

    @staticmethod
    def _file_identity(info: os.stat_result) -> _FileIdentity:
        return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns

    def _count_event_types(self, stream: IO[bytes], counts: dict[str, int]) -> None:
        """Add the events per type in ``stream`` to ``counts``, in order of appearance."""
        for line in stream:
            event = self._parse_event(line)
            if event is None:
                continue
            event_type = event.get("event_type", "unknown")
            if isinstance(event_type, str):
                counts[event_type] = counts.get(event_type, 0) + 1

    def _rotated_event_types(
        self, stream: IO[bytes], identity: _FileIdentity, counts: dict[str, int]
    ) -> dict[str, int]:
        """Event counts of an opened rotated file, parsed only when it is new or changed."""
        with self._rotated_counts_lock:
            cached = self._rotated_counts.get(identity)
        if cached is not None:
            return cached
        self._count_event_types(stream, counts)
        # Another process may still hold the file open and append after the
        # rename; such a read is not a stable result.
        if self._file_identity(os.fstat(stream.fileno())) == identity:
            with self._rotated_counts_lock:
                self._rotated_counts[identity] = dict(counts)
        return counts


@lazy_singleton
def get_audit_logger() -> AuditLogger:
    """Get the global audit logger instance.

    Initializes on first call with default configuration.
    """
    return AuditLogger()
