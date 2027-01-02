"""Import breach combo lists into a SQLite FTS5 database."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from sqlite3 import Connection

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from utils.patterns import EMAIL_RE  # noqa: E402
from utils.private_files import open_private_regular, open_private_sqlite  # noqa: E402


def parse_line(line: str):
    line = line.strip()
    if not line or "@" not in line:
        return None, None, line

    # Split at the first separator AFTER the address: "user@x.com;pa:ss" has
    # the password "pa:ss", not the email "user@x.com;pa".
    at = line.index("@")
    positions = [pos for pos in (line.find(sep, at) for sep in (":", "|", ";", ",")) if pos != -1]
    if positions:
        cut = min(positions)
        return line[:cut].strip(), line[cut + 1:].strip(), line

    return line, None, line


COMMIT_EVERY = 5000


def import_file(path: Path, db_path: Path):
    with open(db_path, "ab", opener=open_private_regular):
        pass
    with open_private_sqlite(db_path) as conn:
        return _import_file(path, conn)


def _import_file(path: Path, conn: Connection) -> tuple[int, int]:
    conn.execute(
        "CREATE VIRTUAL TABLE IF NOT EXISTS breaches USING fts5(email, password, raw, source)"
    )
    conn.commit()

    try:
        from rich.progress import Progress
        use_rich = True
    except Exception:
        use_rich = False

    total = 0
    inserted = 0
    # Repeating an import, or resuming an interrupted one, adds only what is missing
    seen = {email for email, in conn.execute("SELECT email FROM breaches WHERE source = ?", (path.name,))}

    def handle_line(line: str, source: str):
        nonlocal inserted
        email, _, _ = parse_line(line)
        if not email or not EMAIL_RE.fullmatch(email):
            return
        email = email.lower()
        if email in seen:
            return
        seen.add(email)
        # Preserve the legacy columns for existing readers. Only the address
        # and source are needed to report whether a list contained the address.
        conn.execute(
            "INSERT INTO breaches (email, password, raw, source) VALUES (?, NULL, ?, ?)",
            (email, email, source),
        )
        inserted += 1

    def import_lines(on_batch) -> None:
        nonlocal total
        with open(path, encoding="utf-8-sig", errors="ignore") as f:
            for line in f:
                total += 1
                handle_line(line, path.name)
                if total % COMMIT_EVERY == 0:
                    conn.commit()
                    on_batch()
        conn.commit()

    if use_rich:
        with Progress() as progress:
            task = progress.add_task("Importing", total=None)
            import_lines(lambda: progress.advance(task, COMMIT_EVERY))
    else:
        import_lines(lambda: print(f"Processed {total} lines...", file=sys.stderr))

    return total, inserted


def main():
    parser = argparse.ArgumentParser(description="Import breach combo list into SQLite FTS5 database")
    parser.add_argument("input", help="Path to combo list file (txt)")
    parser.add_argument(
        "--db",
        default="data/breaches/breach_index.db",
        help="Path to output SQLite DB (default: data/breaches/breach_index.db)"
    )
    args = parser.parse_args()

    input_path = Path(args.input)
    if not input_path.is_file():
        raise SystemExit(f"Input file not found: {input_path}")

    db_path = Path(args.db)
    db_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)

    total, inserted = import_file(input_path, db_path)
    print(f"Imported {inserted} of {total} lines into {db_path}")


if __name__ == "__main__":
    main()
