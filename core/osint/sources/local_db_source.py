"""Local breach database source."""
from __future__ import annotations

import logging
import re
from collections.abc import Callable
from pathlib import Path

from utils.private_files import open_private_regular, open_private_sqlite

from .base import BreachResult, BreachSource, SourceType

# Relative on purpose: resolved against the working directory at call time.
# tools/import_breaches.py writes to the same locations.
BREACH_DIR = Path("data/breaches")
BREACH_INDEX_DB = BREACH_DIR / "breach_index.db"

# Separators of "email:password" / CSV-style breach lines
_FIELD_SPLIT = re.compile(r"[\s:;,|\"']+")


def _line_contains_email(line: str, email: str) -> bool:
    """Exact field match: "bob@x.com" must not match "jimbob@x.com"."""
    target = email.lower()
    line = line.lower()
    # The substring test skips the costly split for nearly every line of a list
    return target in line and target in _FIELD_SPLIT.split(line)


def first_matching_line(file_path: str | Path, matches: Callable[[str], bool]) -> int | None:
    """1-based number of the first line of a breach list that *matches*, else None.

    Reads line by line (lists can be large) and ignores undecodable bytes.
    """
    with open(file_path, encoding="utf-8", errors="ignore", opener=open_private_regular) as f:
        for line_num, line in enumerate(f, 1):
            if matches(line):
                return line_num
    return None

logger = logging.getLogger("crawllama")


class LocalDBBreachSource(BreachSource):
    name = "local_db"
    source_type = SourceType.LOCAL_DB
    rate_limit_delay = 0.0

    def is_configured(self) -> bool:
        if not BREACH_DIR.exists():
            return False
        if BREACH_INDEX_DB.exists() or BREACH_INDEX_DB.is_symlink():
            return True
        return any(BREACH_DIR.glob("*.txt"))

    def _query(self, email: str) -> list[BreachResult]:
        if BREACH_INDEX_DB.exists() or BREACH_INDEX_DB.is_symlink():
            return self._query_sqlite(BREACH_INDEX_DB, email)
        return self._scan_files(BREACH_DIR, email)

    @staticmethod
    def _fts_quote(term: str) -> str:
        """Quote a term as an FTS5 string literal.

        Without quoting, FTS5 interprets characters such as ``"``, ``*``,
        ``:``, ``-`` and keywords like ``OR``/``NEAR`` as query syntax, which
        raises OperationalError (swallowed -> false "not found") or matches
        unintended rows. Wrapping in double quotes (escaping embedded quotes)
        forces an exact phrase match.
        """
        return '"' + term.replace('"', '""') + '"'

    def _query_sqlite(self, db_path: Path, email: str) -> list[BreachResult]:
        hits: dict[str, BreachResult] = {}
        try:
            with open_private_sqlite(db_path, read_only=True) as conn:
                has_email = any(column[1] == "email" for column in conn.execute("PRAGMA table_info(breaches)"))
                if has_email:
                    statement = "SELECT source, email FROM breaches WHERE email MATCH ?"
                else:
                    statement = "SELECT source, raw FROM breaches WHERE breaches MATCH ?"
                # No LIMIT: similar addresses or repeated entries of one list
                # could use it up and hide the address or the other lists.
                for source_name, indexed in conn.execute(statement, (self._fts_quote(email),)):
                    # FTS5 tokenises on "@" and ".": the phrase "doe@x.com" also
                    # matches john.doe@x.com and doe@x.com.au. Keep exact hits only,
                    # otherwise a third party's address is reported as this one.
                    if source_name in hits or not _line_contains_email(str(indexed or ""), email):
                        continue
                    hits[source_name] = BreachResult.email_hit(
                        source_name or "Local DB",
                        source="LocalDB",
                        description=f"Email found in local breach database ({source_name}).",
                        metadata={"raw": f"{email}:***"},
                    )
        except Exception as exc:
            self._record_failure(exc)
            logger.debug("Local DB SQLite query failed (%s)", type(exc).__name__)

        return list(hits.values())

    def _scan_files(self, breach_dir: Path, email: str) -> list[BreachResult]:
        breaches: list[BreachResult] = []
        try:
            for file_path in breach_dir.glob("*.txt"):
                try:
                    line_num = first_matching_line(file_path, lambda line: _line_contains_email(line, email))
                    if line_num is not None:
                        breaches.append(
                            BreachResult.email_hit(
                                f"Local List: {file_path.name}",
                                source="LocalDB",
                                title=file_path.name,
                                description=f"Found in local breach file {file_path.name}",
                                metadata={"line": line_num},
                            )
                        )
                except Exception as exc:
                    self._record_failure(exc)
                    logger.error(f"Error scanning {file_path.name}: {exc}")
        except Exception as exc:
            self._record_failure(exc)
            logger.error(f"Error accessing breach directory: {exc}")

        return breaches
