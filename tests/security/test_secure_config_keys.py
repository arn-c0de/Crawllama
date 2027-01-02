"""API key storage: which form is stored, what a damaged key does, the interactive setup."""
import logging
import os

import pytest
from cryptography.fernet import Fernet
from dotenv import dotenv_values

from utils.secure_config import MANAGED_API_KEYS, SecureConfig, load_encrypted_api_keys


@pytest.fixture
def secure(tmp_path, monkeypatch):
    for key in MANAGED_API_KEYS:
        for name in (key, f"{key}_ENCRYPTED"):
            monkeypatch.setenv(name, "")  # registers the restore
            monkeypatch.delenv(name)
    return SecureConfig(tmp_path / ".env", tmp_path / ".encryption_key")


def _answers(monkeypatch, prompts=(), confirms=()):
    prompt_answers, confirm_answers = iter(prompts), iter(confirms)
    monkeypatch.setattr("rich.prompt.Prompt.ask", lambda *a, **k: next(prompt_answers))
    monkeypatch.setattr("rich.prompt.Confirm.ask", lambda *a, **k: next(confirm_answers))


def test_plain_variable_wins_over_the_encrypted_one(secure, monkeypatch):
    secure.set_api_key("BRAVE_API_KEY", "stored", encrypt=True)
    monkeypatch.setenv("BRAVE_API_KEY", "from-shell")
    load_encrypted_api_keys(secure.encryption_key_path)
    assert os.environ["BRAVE_API_KEY"] == "from-shell"


@pytest.mark.parametrize("damage", ["missing key file", "other key", "garbled token"])
def test_undecryptable_key_is_left_unset_and_startup_continues(secure, monkeypatch, caplog, damage):
    secure.set_api_key("SERPER_API_KEY", "stored", encrypt=True)
    monkeypatch.delenv("SERPER_API_KEY")
    if damage == "missing key file":
        secure.encryption_key_path.unlink()
    elif damage == "other key":
        secure.encryption_key_path.write_text(Fernet.generate_key().decode("ascii"))
    else:
        monkeypatch.setenv("SERPER_API_KEY_ENCRYPTED", "gAAAA-not-a-token")

    load_encrypted_api_keys(secure.encryption_key_path)
    assert caplog.record_tuples == [
        ("crawllama", logging.WARNING, "An encrypted API key could not be decrypted. Run --setup-keys again."),
    ]
    assert caplog.records[0].exc_info is None
    assert "SERPER_API_KEY" not in os.environ
    assert secure.get_api_key("SERPER_API_KEY", encrypted=True) is None
    assert secure.validate_keys()["SERPER_API_KEY"] is False


def test_key_validation_accepts_either_stored_form(secure):
    assert secure.validate_keys() == dict.fromkeys(MANAGED_API_KEYS, False)
    secure.set_api_key("BRAVE_API_KEY", "plain-value")
    secure.set_api_key("OPENAI_API_KEY", "secret-value", encrypt=True)
    assert secure.validate_keys() == {"SERPER_API_KEY": False, "BRAVE_API_KEY": True, "OPENAI_API_KEY": True}
    assert secure.get_api_key("OPENAI_API_KEY", encrypted=True) == "secret-value"
    assert secure.get_api_key("SERPER_API_KEY") is None


@pytest.mark.skipif(os.name != "posix", reason="POSIX file modes")
def test_env_and_key_files_are_owner_only(secure):
    secure.set_api_key("BRAVE_API_KEY", "value", encrypt=True)
    assert secure.env_path.stat().st_mode & 0o777 == 0o600
    assert secure.encryption_key_path.stat().st_mode & 0o777 == 0o600


def test_encryption_key_is_created_once_and_reused(secure):
    first = secure.encrypt_value("one")
    key = secure.encryption_key_path.read_text()
    second = SecureConfig(secure.env_path, secure.encryption_key_path).encrypt_value("two")
    assert secure.encryption_key_path.read_text() == key
    assert (secure.decrypt_value(first), secure.decrypt_value(second)) == ("one", "two")


def test_decrypting_without_a_key_file_never_creates_one(secure):
    with pytest.raises(Exception):  # noqa: B017, PT011 - any failure is fine, a new key is not
        secure.decrypt_value("gAAAA-token-of-a-lost-key")
    assert not secure.encryption_key_path.exists()


def test_interactive_setup_stores_an_entered_key_encrypted_and_skips_the_rest(secure, monkeypatch, capsys):
    _answers(monkeypatch, prompts=["serper-secret", "skip", ""], confirms=[True])
    secure.setup_interactive()

    stored = dotenv_values(secure.env_path)
    assert set(stored) == {"SERPER_API_KEY_ENCRYPTED"}
    assert "serper-secret" not in secure.env_path.read_text()
    assert secure.get_api_key("SERPER_API_KEY", encrypted=True) == "serper-secret"
    out = capsys.readouterr().out
    assert "serper-secret" not in out
    assert "✓ SERPER_API_KEY" in out and "✗ BRAVE_API_KEY" in out and "✗ OPENAI_API_KEY" in out


def test_interactive_setup_keeps_a_configured_key_unless_an_update_is_confirmed(secure, monkeypatch):
    secure.set_api_key("SERPER_API_KEY", "old-value")
    # Serper: "Update?" no. Brave: plain key. OpenAI: skipped.
    _answers(monkeypatch, prompts=["brave-value", "skip"], confirms=[False, False])
    secure.setup_interactive()
    assert dotenv_values(secure.env_path) == {"SERPER_API_KEY": "old-value", "BRAVE_API_KEY": "brave-value"}

    # Serper: update confirmed, stored encrypted: the plain form must go. Others kept.
    _answers(monkeypatch, prompts=["new-value", "skip"], confirms=[True, True, False])
    secure.setup_interactive()
    stored = dotenv_values(secure.env_path)
    assert "SERPER_API_KEY" not in stored and stored["BRAVE_API_KEY"] == "brave-value"
    assert secure.decrypt_value(stored["SERPER_API_KEY_ENCRYPTED"]) == "new-value"
    assert os.environ["SERPER_API_KEY"] == "new-value"  # usable without a restart
