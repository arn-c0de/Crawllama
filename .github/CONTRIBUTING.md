# Contributing to CrawlLama

> **Status:** Current | **Version:** v1.5.0 | **Last Updated:** 2027-01-01 | **Last Reviewed:** 2027-01-01

**Navigation:** [README](../README.md) | [Docs](../docs/README.md) | [Security](SECURITY.md) | [Changelog](../CHANGELOG.md) | [Code of Conduct](CODE_OF_CONDUCT.md)

---

Thank you for your interest in contributing. You don't need to code: documentation, translations, design and bug reports are equally valuable.

| Area | Ideas |
|------|-------|
| Testing | Add unit or integration tests (`core/`, `tools/`, `utils/`), test on macOS, Linux and Windows, report bugs or performance issues |
| Documentation | Improve guides, examples and docstrings, translate documentation (German, Spanish, French, Chinese, ...) — see [TRANSLATIONS.md](../docs/development/TRANSLATIONS.md) |
| Design | Logo, GitHub banner, UI mockups, architecture diagrams, tutorial graphics |
| Development | Review pull requests, refactor, fix bugs or add features ([open issues](https://github.com/arn-c0de/Crawllama/issues)) |
| Community | Answer questions on GitHub, share use cases and tutorials |

This project follows the [Contributor Covenant Code of Conduct](CODE_OF_CONDUCT.md). Contributions are published under the project's [non-commercial license](../docs/LICENSE_INFO.md).

## How to Contribute

**Bug reports:** check whether the [issue](https://github.com/arn-c0de/Crawllama/issues) already exists. If not, open one with a description, steps to reproduce, expected and actual behavior, your environment (Python, OS and CrawlLama version), and logs or code examples. Report vulnerabilities privately, see [SECURITY.md](SECURITY.md).

**Feature requests:** open an issue with the feature, the use case and, if you have them, mockups or implementation ideas. Wait for maintainer approval before you start.

**Code:**

1. Fork the repo and create a branch: `git checkout -b feature/awesome-feature`
2. Implement the change and write tests
3. Commit using [Conventional Commits](#commit-guidelines)
4. Push your branch and open a pull request

## Development Setup

Prerequisites:

- [uv](https://docs.astral.sh/uv/getting-started/installation/) 0.9.8 or newer (it also manages Python: 3.11.5+, recommended 3.12)
- Git
- Ollama for local LLM inference

```bash
git clone https://github.com/arn-c0de/Crawllama.git
cd Crawllama

# Install dependencies into .venv (single extras: api, osint, testing, ...)
uv sync --extra all --extra testing

# Pull the default model
ollama pull qwen3:8b

# Create .env with a generated API key and rate-limit secret, and config.json
uv run --no-sync python scripts/init_env.py
cp config/config.json.example config.json
```

Alternatively, run the interactive setup: `./setup.sh` (Linux/macOS) or `setup.bat` (Windows). It requires `uv` on your PATH, installs the features you select, creates `.env` and `config.json`, installs the `crawllama` launcher and checks Ollama. See [INSTALLATION.md](../docs/getting-started/INSTALLATION.md) for details and troubleshooting.

### Checks

CI runs these on every push and pull request:

```bash
uv run --with ruff ruff check .          # lint
uv run python scripts/check_docs.py      # documentation headers, links and CLI flags
uv run python -m pytest tests/ -q        # test suite
```

After changing dependencies, also run `uv lock` and refresh the review list with `python scripts/check_packages.py --output config/packages_to_check.txt`. `./scripts/full-screening.sh` runs pytest plus the deterministic [Model Arena](../docs/guides/ARENA.md) checks.

### Running the API

Start the server with `./run_api.sh` (Linux/macOS), `run_api.bat` (Windows) or `uv run --extra api python app.py`. It listens on `127.0.0.1:8000`:

- Web console: <http://localhost:8000>
- Interactive docs: <http://localhost:8000/docs>
- ReDoc: <http://localhost:8000/redoc>

## Pull Request Workflow

**Branch names:** `feature/`, `fix/`, `docs/`, `test/`, `refactor/` or `chore/` followed by a short description.

**Checklist:**

- Code follows PEP 8 and has type hints and docstrings
- Tests added and passing
- Documentation updated
- No secrets in code

## Commit Guidelines

We use **Conventional Commits**:

```
<type>(<scope>): <subject>

<body>
<footer>
```

| Type | Use |
|------|-----|
| `feat` | New feature |
| `fix` | Bug fix |
| `docs` | Documentation |
| `style` | Formatting |
| `refactor` | Code refactoring |
| `test` | Add or modify tests |
| `chore` | Maintenance |
| `perf` | Performance improvement |

Example:

```
feat(search): add Google search provider

- Implement new search logic
- Add tests

Closes #123
```

## Questions?

- [GitHub Discussions](https://github.com/arn-c0de/Crawllama/discussions)
- [GitHub Issues](https://github.com/arn-c0de/Crawllama/issues)
- Email: [crawllama.support@protonmail.com](mailto:crawllama.support@protonmail.com)
