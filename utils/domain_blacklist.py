"""Domain blacklist for filtering unsafe or unwanted websites."""
import re
from collections.abc import Iterable
from pathlib import Path
from threading import Lock
from typing import NamedTuple
from urllib.parse import urlparse

from utils.logger import Logger
from utils.private_files import private_file_writer

logger = Logger.get(__name__)

_SCHEME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*://")
# Expensive constructs in user-supplied patterns: nested quantifiers such as
# (.+)+, (.*)* or (\w+)+, and backreferences.
_NESTED_QUANTIFIER_RE = re.compile(r"\([^)]*[*+][^)]*\)[*+]")
_BACKREFERENCE_RE = re.compile(r"\\[1-9]")


class _Rules(NamedTuple):
    patterns: frozenset[str]
    compiled: tuple[re.Pattern[str], ...]


class DomainBlacklist:
    """Manage domain blacklist for URL filtering."""

    # Default blacklist categories
    DEFAULT_BLACKLIST = {
        # Malware and phishing
        "malware": [
            r".*\.tk$",
            r".*\.ml$",
            r".*\.ga$",
            r".*\.cf$",
            r".*\.gq$",
        ],
        # Spam and low-quality content
        "spam": [
            r".*casino.*",
            r".*pharma.*",
            r".*viagra.*",
            r".*lottery.*",
        ],
        # Adult content
        "adult": [],  # Can be populated if needed
        # Social media tracking pixels
        "tracking": [
            r".*\.doubleclick\.net$",
            r".*\.facebook\.com/tr(?:[/?#]|$)",
            r".*\.google-analytics\.com$",
        ]
    }

    def __init__(
        self,
        custom_blacklist: list[str] | None = None,
        blacklist_file: str | None = None,
        categories: list[str] | None = None
    ):
        """
        Initialize domain blacklist.

        Args:
            custom_blacklist: List of custom blacklist patterns
            blacklist_file: Path to file with blacklist patterns (None: no file, "default": use data/blacklist.txt)
            categories: Categories to enable (default: all)
        """
        self._lock = Lock()
        self.blacklist_file = "data/blacklist.txt" if blacklist_file == "default" else blacklist_file
        self.categories = list(categories) if categories is not None else ["malware", "spam", "tracking"]
        self._rules = self._compile_patterns(self._defaults().union(custom_blacklist or ()))
        if self.blacklist_file:
            self.load_from_file(self.blacklist_file)

    @property
    def patterns(self) -> frozenset[str]:
        """Configured rules, including invalid patterns retained for diagnostics."""
        return self._rules.patterns

    @property
    def compiled_patterns(self) -> tuple[re.Pattern[str], ...]:
        """A reader always sees one complete version, even during a reload."""
        return self._rules.compiled

    def _defaults(self) -> frozenset[str]:
        return frozenset(
            pattern for category in self.categories for pattern in self.DEFAULT_BLACKLIST.get(category, ())
        )

    def _compile_patterns(self, patterns: Iterable[str]) -> _Rules:
        configured = frozenset(patterns)
        compiled = []
        for pattern in sorted(configured):
            if not pattern.strip() or "\n" in pattern or "\r" in pattern or not self._is_safe_pattern(pattern):
                logger.warning("Skipped invalid or unsafe blacklist pattern")
                continue
            try:
                compiled.append(re.compile(pattern, re.IGNORECASE))
            except (re.error, OverflowError, RecursionError):
                logger.warning("Skipped invalid blacklist expression")
        return _Rules(configured, tuple(compiled))

    def _is_safe_pattern(self, pattern: str) -> bool:
        """
        Basic safety checks to reduce ReDoS risk in user-supplied regex.
        This is a heuristic, not a full regex safety validator.
        """
        return (
            len(pattern) <= 200
            and not _NESTED_QUANTIFIER_RE.search(pattern)
            and not _BACKREFERENCE_RE.search(pattern)
        )

    def _read_patterns(self, filepath: str, *, replace: bool) -> bool:
        """Stage a file before publishing it. Failed reloads keep all active rules."""
        try:
            with open(filepath, encoding="utf-8-sig") as stream:
                incoming = {
                    pattern for line in stream
                    if (pattern := line.strip()) and not pattern.startswith("#")
                }
        except (OSError, UnicodeError, ValueError) as exc:
            logger.warning("Blacklist read failed (%s)", type(exc).__name__)
            return False

        with self._lock:
            base = self._defaults() if replace else self.patterns
            candidate = self._compile_patterns(base.union(incoming))
            if replace and len(candidate.compiled) != len(candidate.patterns):
                logger.warning("Rejected blacklist reload containing invalid patterns")
                return False
            self._rules = candidate
        return True

    def load_from_file(self, filepath: str) -> bool:
        """Merge a UTF-8 rules file with the currently configured patterns."""
        return self._read_patterns(filepath, replace=False)

    def save_to_file(self, filepath: str) -> bool:
        """Publish a complete snapshot, preserving the previous file on failure."""
        path = Path(filepath)
        patterns = self.patterns
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with private_file_writer(path) as stream:
                stream.write("# Domain Blacklist\n# One pattern per line (supports regex)\n\n")
                for pattern in sorted(patterns):
                    if "\n" in pattern or "\r" in pattern:
                        raise ValueError("Expected one pattern per line")
                    stream.write(f"{pattern}\n")
        except (OSError, ValueError) as exc:
            logger.error("Blacklist save failed (%s)", type(exc).__name__)
            return False
        return True

    def add_pattern(self, pattern: str) -> None:
        self.update_from_list([pattern])

    def remove_pattern(self, pattern: str) -> None:
        with self._lock:
            if pattern in self.patterns:
                self._rules = self._compile_patterns(self.patterns.difference([pattern]))

    def reload_from_file(self, filepath: str) -> bool:
        """Replace non-default patterns only when the complete file is valid."""
        return self._read_patterns(filepath, replace=True)

    def reload(self) -> bool:
        """Leave in-memory rules intact if no file was configured."""
        if not self.blacklist_file:
            return False
        return self.reload_from_file(self.blacklist_file)

    def update_from_list(self, patterns: list[str], replace: bool = False) -> None:
        """Apply a batch in one step, retaining enabled defaults on replacement."""
        with self._lock:
            base = self._defaults() if replace else self.patterns
            updated = base.union(patterns)
            if updated != self.patterns:
                self._rules = self._compile_patterns(updated)

    def is_blacklisted(self, url: str) -> bool:
        """
        Check if URL is blacklisted.

        Args:
            url: URL to check

        Returns:
            True if URL matches any blacklist pattern
        """
        return self._matches(url, self.compiled_patterns)

    @staticmethod
    def _matches(url: str, patterns: tuple[re.Pattern[str], ...]) -> bool:
        try:
            url = url.strip()
            # Only a scheme at the START makes this a URL: "evil.tk/?r=http://x"
            # is a schemeless address whose query merely contains "://".
            has_scheme = _SCHEME_RE.match(url) is not None
            parsed = urlparse(url if has_scheme or url.startswith("//") else "//" + url)
            # Hostname only: a port, userinfo or trailing dot must not let a
            # domain slip past anchored patterns such as r"\.tk$"
            domain = (parsed.hostname or "").rstrip(".")
            # host + path, without scheme/userinfo/port, for path patterns
            host_path = domain + (parsed.path or "/")
            # Patterns naming a scheme ("https://evil.example/") see
            # scheme://host/path; a schemeless input is tried with both.
            schemes = [parsed.scheme.lower()] if has_scheme else ["http", "https"]
            full_urls = [f"{scheme}://{host_path}" for scheme in schemes]

            # Patterns without "/" are DOMAIN patterns and see only the host:
            # matched against the whole URL, ".*pharma.*" or ".*phishing.*"
            # blocked every article ABOUT pharmacy or phishing on any site
            # (wikipedia.org/wiki/Pharmazie). Patterns with "/" target a path.
            for pattern in patterns:
                if "://" in pattern.pattern:
                    targets = full_urls
                else:
                    targets = [host_path if "/" in pattern.pattern else domain]
                if any(pattern.search(target) for target in targets):
                    logger.warning("URL blocked by blacklist")  # lgtm[py/clear-text-logging-sensitive-data] - URL content not logged to avoid leaking data
                    return True

            return False

        except (ValueError, AttributeError, TypeError) as exc:
            logger.warning("Blacklist URL parsing failed (%s)", type(exc).__name__)
            return False

    def filter_urls(self, urls: list[str]) -> list[str]:
        """Use the same snapshot for every URL in the batch."""
        patterns = self.compiled_patterns
        return [url for url in urls if not self._matches(url, patterns)]

    def get_stats(self) -> dict:
        """
        Get blacklist statistics.

        Returns:
            Dictionary with statistics
        """
        return {
            "total_patterns": len(self.patterns),
            "categories": list(self.DEFAULT_BLACKLIST.keys())
        }


# Global blacklist instance
blacklist = DomainBlacklist(
    categories=["malware", "spam", "tracking"]
)


def is_url_not_blacklisted(url: str) -> bool:
    """
    Check if URL is NOT blacklisted (i.e., safe to access from blacklist perspective).
    
    NOTE: This only checks the blacklist patterns. For full URL validation
    (schema, private IPs, whitelisting), use utils.validators.is_safe_url() instead.

    Args:
        url: URL to check

    Returns:
        True if URL is NOT blacklisted (safe from blacklist perspective)
    """
    return not blacklist.is_blacklisted(url)


def filter_safe_urls(urls: list[str]) -> list[str]:
    """
    Filter list of URLs to only safe ones.

    Args:
        urls: List of URLs

    Returns:
        List of safe URLs
    """
    return blacklist.filter_urls(urls)
