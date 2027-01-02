"""Clean up hallucinated email variations from the memory store.

Usage:
    python scripts/cleanup_memory.py --keep a@example.com --keep b@example.com
    python scripts/cleanup_memory.py --keep a@example.com --yes

Every remembered email that is not named with ``--keep`` is removed. Without
``--yes`` the script only lists what it would remove (dry run).
"""
import argparse
import sys
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--keep", action="append", default=[], metavar="EMAIL",
                        help="email to keep (repeatable); at least one is required")
    parser.add_argument("--yes", action="store_true", help="actually delete (default: dry run)")
    args = parser.parse_args(argv)

    keep = {email.strip().lower() for email in args.keep if email.strip()}
    if not keep:
        # an empty keep-list would wipe every remembered email
        parser.error("pass at least one --keep EMAIL")

    # "python scripts/cleanup_memory.py" puts scripts/ on sys.path, not the project.
    if not __package__:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from core.memory_store import get_memory_store

    memory = get_memory_store()
    all_emails = memory.get_all_emails()
    to_remove = [e["value"] for e in all_emails if str(e["value"]).strip().lower() not in keep]

    print(f"Total emails before cleanup: {len(all_emails)}")
    print("\nEmails to remove:")
    for email in to_remove:
        print(f"  - {email}")

    if not args.yes:
        print(f"\nDry run: {len(to_remove)} email(s) would be removed. Re-run with --yes to delete.")
        return 0

    removed_count = sum(1 for email in to_remove if memory.forget_email(email))
    remaining = memory.get_all_emails()
    print(f"\nRemoved {removed_count} hallucinated email variations")
    print(f"Remaining emails: {len(remaining)}")
    print("\nRemaining emails:")
    for email_entry in remaining:
        print(f"  • {email_entry['value']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
