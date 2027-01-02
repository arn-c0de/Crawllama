"""Secure configuration management for API keys and sensitive data."""
import logging
import os
from pathlib import Path

from cryptography.fernet import Fernet
from dotenv import dotenv_values, load_dotenv, set_key, unset_key
from filelock import FileLock

from utils.private_files import chmod_quietly, private_file_writer, read_private_secret, regular_file_revision

# API keys this module manages: validated by validate_keys() and asked for,
# in this order, by setup_interactive().
_API_KEY_INFO = {
    "SERPER_API_KEY": {
        "description": "Serper API (for Google Search)",
        "url": "https://serper.dev",
        "optional": True,
    },
    "BRAVE_API_KEY": {
        "description": "Brave Search API",
        "url": "https://brave.com/search/api/",
        "optional": True,
    },
    "OPENAI_API_KEY": {
        "description": "OpenAI API (for embeddings)",
        "url": "https://platform.openai.com",
        "optional": True,
    },
}
MANAGED_API_KEYS = tuple(_API_KEY_INFO)
_ENCRYPTED_SUFFIX = "_ENCRYPTED"

logger = logging.getLogger("crawllama")


def load_encrypted_api_keys(encryption_key_path: str | Path = ".encryption_key") -> None:
    """Decrypt ``<NAME>_ENCRYPTED`` variables so clients find them under ``<NAME>``.

    Call it after ``load_dotenv()``. The search and LLM clients read only the
    plain variable, and only in this process' environment is the key decrypted.
    A plain variable that is already set wins.
    """
    for name in MANAGED_API_KEYS:
        token = os.getenv(f"{name}{_ENCRYPTED_SUFFIX}")
        if not token or os.getenv(name):
            continue
        try:
            key = read_private_secret(Path(encryption_key_path))
            os.environ[name] = Fernet(key).decrypt(token.encode()).decode()
        except Exception as error:
            logger.warning("%s could not be decrypted (%s). Run --setup-keys again.", name, type(error).__name__)


class SecureConfig:
    """Manage API keys and sensitive configuration securely."""

    def __init__(
        self,
        env_path: str = ".env",
        encryption_key_path: str | Path = ".encryption_key",
    ):
        """
        Initialize secure config manager.

        Args:
            env_path: Path to .env file
            encryption_key_path: Path to the local Fernet key file.
        """
        self.env_path = Path(env_path)
        self.encryption_key_path = Path(encryption_key_path)
        load_dotenv(self.env_path)

    def _read_encryption_key(self) -> bytes:
        return read_private_secret(self.encryption_key_path)

    def _get_or_create_encryption_key(self) -> bytes:
        """Publish the first Fernet key atomically and reuse it across CLI processes."""
        path = self.encryption_key_path
        if regular_file_revision(path) is not None:
            return self._read_encryption_key()

        with FileLock(f"{path}.lock", timeout=10, mode=0o600):
            if regular_file_revision(path) is not None:
                return self._read_encryption_key()
            key = Fernet.generate_key()
            with private_file_writer(path) as stream:
                stream.write(key.decode("ascii"))
            self._restrict_permissions(path)
            # Make file hidden on Windows
            if os.name == 'nt':
                import ctypes
                # Windows only: typeshed declares windll just for win32.
                ctypes.windll.kernel32.SetFileAttributesW(  # type: ignore[attr-defined]
                    str(self.encryption_key_path), 2
                )
            return key

    @staticmethod
    def _restrict_permissions(path: Path) -> None:
        """Restrict a secret file to owner read/write only (POSIX)."""
        if os.name == 'nt':
            return
        chmod_quietly(path)

    def encrypt_value(self, value: str) -> str:
        """
        Encrypt a value.

        Args:
            value: Value to encrypt

        Returns:
            Encrypted value as string
        """
        key = self._get_or_create_encryption_key()
        f = Fernet(key)
        return f.encrypt(value.encode()).decode()

    def decrypt_value(self, encrypted_value: str) -> str:
        """
        Decrypt a value.

        Args:
            encrypted_value: Encrypted value

        Returns:
            Decrypted value
        """
        key = self._read_encryption_key()
        f = Fernet(key)
        return f.decrypt(encrypted_value.encode()).decode()

    def set_api_key(self, key_name: str, key_value: str, encrypt: bool = False):
        """
        Set an API key in .env file.

        Args:
            key_name: Name of the key (e.g., 'SERPER_API_KEY')
            key_value: Value of the key
            encrypt: Whether to encrypt the value
        """
        plain_name, plain_value = key_name, key_value
        encrypted_name = f"{key_name}{_ENCRYPTED_SUFFIX}"
        if encrypt:
            key_value = self.encrypt_value(key_value)
            key_name = encrypted_name
        replaced_name = plain_name if encrypt else encrypted_name

        # Create .env if it doesn't exist, with owner-only permissions.
        if not self.env_path.exists():
            self.env_path.touch(mode=0o600)
        self._restrict_permissions(self.env_path)

        set_key(self.env_path, key_name, key_value)
        # Keep one form only: an old plain value would win over the new encrypted one.
        if replaced_name in dotenv_values(self.env_path):
            unset_key(self.env_path, replaced_name)
        # set_key may recreate the file; re-assert restrictive permissions.
        self._restrict_permissions(self.env_path)
        # Make the new key visible to this process too (get_api_key and
        # validate_keys read os.environ, which .env changes don't update).
        os.environ.pop(replaced_name, None)
        os.environ[key_name] = key_value
        os.environ[plain_name] = plain_value

    def get_api_key(self, key_name: str, encrypted: bool = False) -> str | None:
        """
        Get an API key from environment.

        Args:
            key_name: Name of the key
            encrypted: Whether the key is encrypted

        Returns:
            API key value or None
        """
        if encrypted:
            key_name = f"{key_name}{_ENCRYPTED_SUFFIX}"

        value = os.getenv(key_name)
        if value and encrypted:
            try:
                return self.decrypt_value(value)
            except Exception:
                return None
        return value

    def validate_keys(self) -> dict[str, bool]:
        """
        Validate all configured API keys.

        Returns:
            Dictionary with key names and validation status
        """
        results = {}
        for key in MANAGED_API_KEYS:
            value = self.get_api_key(key)
            encrypted_value = self.get_api_key(key, encrypted=True)
            results[key] = bool(value or encrypted_value)

        return results

    def setup_interactive(self):
        """Run interactive setup for API keys."""
        from rich.console import Console
        from rich.prompt import Confirm, Prompt

        console = Console()
        console.print("\n[bold cyan]API Key Setup[/bold cyan]")
        console.print("Configure your API keys for external services.\n")

        for key_name, config in _API_KEY_INFO.items():
            console.print(f"\n[yellow]{config['description']}[/yellow]")
            console.print(f"[dim]Get your key at: {config['url']}[/dim]")

            current_value = self.get_api_key(key_name) or self.get_api_key(key_name, encrypted=True)
            if current_value:
                console.print("[green]✓ Already configured[/green]")
                if not Confirm.ask("Update?", default=False):
                    continue

            key_value = Prompt.ask(
                f"Enter {key_name}",
                default="skip" if config['optional'] else None,
                password=True
            )

            if key_value and key_value != "skip":
                encrypt = Confirm.ask("Encrypt this key?", default=True)
                self.set_api_key(key_name, key_value, encrypt=encrypt)
                console.print("[green]✓ Saved[/green]")
            elif config['optional']:
                console.print("[dim]Skipped (optional)[/dim]")

        console.print("\n[green]Setup complete![/green]")

        # Show validation results
        console.print("\n[bold]Validation:[/bold]")
        results = self.validate_keys()
        for key, valid in results.items():
            status = "[green]✓[/green]" if valid else "[red]✗[/red]"
            console.print(f"{status} {key}")
