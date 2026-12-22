"""Clean up hallucinated email variations from memory store."""
from core.memory_store import get_memory_store

# Only these emails should be kept
VALID_EMAILS = frozenset({'redacted@example.com'})


def main() -> None:
    memory = get_memory_store()
    all_emails = memory.get_all_emails()

    print(f"Total emails before cleanup: {len(all_emails)}")
    print("\nEmails to remove:")

    removed_count = 0
    for email_entry in all_emails:
        email = email_entry['value']
        if email not in VALID_EMAILS:
            print(f"  - {email}")
            if memory.forget_email(email):
                removed_count += 1

    remaining = memory.get_all_emails()
    print(f"\n✅ Removed {removed_count} hallucinated email variations")
    print(f"Remaining emails: {len(remaining)}")
    print("\nRemaining emails:")
    for email_entry in remaining:
        print(f"  • {email_entry['value']}")


if __name__ == "__main__":
    main()
