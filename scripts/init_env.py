"""Create a fresh .env from the project's template with independent secrets."""
import os
import secrets
from pathlib import Path


def main() -> None:
    template = Path(".env.example").read_text(encoding="utf-8")
    values = {
        "CRAWLLAMA_API_KEY": secrets.token_urlsafe(32),
        "RATE_LIMIT_SECRET": secrets.token_urlsafe(32),
    }
    lines = []
    for line in template.splitlines():
        name, _, _ = line.partition("=")
        lines.append(f"{name}={values[name]}" if name in values else line)

    fd = os.open(".env", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as file:
        file.write("\n".join(lines) + "\n")


if __name__ == "__main__":
    main()
