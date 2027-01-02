# Configuration Files

> **Status:** Current | **Version:** v1.4.12 | **Last Updated:** 2027-01-01 | **Last Reviewed:** 2027-01-01

**Navigation:**
[Home](../../README.md) | [Docs](../README.md) | [Installation](INSTALLATION.md) | [Quickstart](QUICKSTART.md)

---

| File | Purpose | In Git? |
|------|---------|---------|
| `config.json` | Your runtime settings (models, search, RAG, cache, plugins, OSINT, Tor, paths, UI, ...) | No |
| `config/config.json.example` | Template with the default settings | Yes |
| `.env` | Your API keys, secrets, server settings and Tor overrides | No |
| `.env.example` | Template for `.env` | Yes |

`setup.sh` and `setup.bat` create both files on the first installation and never overwrite existing ones. `.env` gets a generated `CRAWLLAMA_API_KEY` and `RATE_LIMIT_SECRET`. On Linux and macOS, both files are readable only by their owner.

- **Change settings:** Edit `config.json`, use `/settings` in the CLI, or `PATCH /config` in the REST API (admin role).
- **Change secrets:** Keep API keys in `.env`, not in `config.json`. `./run.sh --setup-keys` asks for the Serper, Brave and OpenAI keys; enter all others directly in `.env`.

> Keys saved with "Encrypt this key?" are stored as `<NAME>_ENCRYPTED` and decrypted in memory at startup. This needs the local `.encryption_key` file. A plain `<NAME>` variable takes precedence.

All settings and variables are listed in the [Configuration Reference](../guides/CONFIG_REFERENCE.md).
