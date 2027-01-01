# CodeQL Git Hooks

The `pre-commit` and `pre-push` hooks run a CodeQL security scan of the Python code before each commit and each push. They abort on findings of level `error`, when CodeQL fails, or when there is no readable report (`scripts/check_sarif.py`, needs Python), and write the details to `codeql-results.sarif` in the repository root.

If the CodeQL CLI is not on your PATH, the hooks print a warning and let the commit or push through. Download it from the [CodeQL releases](https://github.com/github/codeql-cli-binaries/releases).

## Installation

- **Linux/macOS:** `./scripts/install-hooks.sh`
- **Windows:** `.\scripts\install-hooks.bat`

The scripts overwrite existing `pre-commit` and `pre-push` hooks in `.git/hooks/`. To install manually:

```bash
cp .git-hooks/pre-commit .git-hooks/pre-push .git/hooks/
chmod +x .git/hooks/pre-commit .git/hooks/pre-push
```

On Windows, run the `cp` command in Git Bash. The `.bat` files are native variants that the install scripts copy alongside.

## Bypassing

Use `git commit --no-verify` or `git push --no-verify` to skip the scan.
