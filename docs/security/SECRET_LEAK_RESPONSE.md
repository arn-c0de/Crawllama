# Emergency Plan for Secret Leaks

> **Status:** Current | **Version:** v1.4.12 | **Last Updated:** 2027-01-01 | **Last Reviewed:** 2027-01-01

**Navigation:** [Home](../../README.md) | [Docs](../README.md) | [Security](../../.github/SECURITY.md)

---

What to do when a secret or API key was committed by accident. Contact for active leaks: [crawllama.support@protonmail.com](mailto:crawllama.support@protonmail.com) or a [GitHub Security Advisory](https://github.com/arn-c0de/Crawllama/security/advisories).

## Immediate Actions (within 1 hour)

### 1. Identify what was leaked

Provider API keys, CrawlLama secrets, database or Redis credentials, private keys (SSH, GPG), tokens (GitHub, OAuth), passwords, or other sensitive data. Note the commit and the time of exposure.

### 2. Revoke it immediately

Revoke first and clean up later: a pushed secret must be treated as compromised, even if the commit is removed.

| Secret | Action |
|--------|--------|
| Brave Search key | Revoke at <https://brave.com/search/api> |
| Serper key | Delete at <https://serper.dev/dashboard> |
| GitHub token | Delete at <https://github.com/settings/tokens> |
| Other provider keys (OpenAI, Anthropic, Groq, HIBP, ...) | Revoke in the provider's dashboard |
| CrawlLama managed API key | `DELETE /admin/api-keys/revoke/{key_id}` |
| `CRAWLLAMA_API_KEY` | Set a new value in `.env` and restart the API |
| `RATE_LIMIT_SECRET` | Set a new value and restart. All managed API keys become invalid and must be issued again. Check the role assignments afterwards |
| `HMAC_KEY` | Set a new value and restart. Stored session and memory files of API users are no longer found, because their names depend on this key |
| `.encryption_key` | Decrypt what you still need (encrypted `.env` values, exported reports), then create a new key and encrypt again. If `HMAC_KEY` is not set, the effect described for `HMAC_KEY` applies as well |
| Passwords | Change them and end all sessions |

### 3. Clean the Git history

**Warning:** this rewrites the history permanently, and everyone must clone again or reset their copy. Make a separate backup first.

**Option A: BFG Repo-Cleaner (recommended).** `passwords.txt` lists the leaked values, one per line.

```bash
git clone --mirror https://github.com/arn-c0de/Crawllama.git crawllama-clean.git
bfg --replace-text passwords.txt crawllama-clean.git
cd crawllama-clean.git
git reflog expire --expire=now --all
git gc --prune=now --aggressive
git push --force
```

**Option B: git-filter-repo.** Run it in a fresh clone. It removes the `origin` remote, so add it again before pushing.

```bash
pip install git-filter-repo
git filter-repo --replace-text passwords.txt
git remote add origin https://github.com/arn-c0de/Crawllama.git
git push --force --all
git push --force --tags
```

**Option C: only the latest commits are affected.** `git reset --hard HEAD~1` drops the last commit including its changes; `git rebase -i HEAD~10` lets you drop individual commits. Then run `git push --force`.

Delete the file with the leaked values afterwards. Forks and cached views on GitHub can still contain the old commits.

### 4. Create new secrets

Replace the old values in `.env` instead of appending new lines. `git check-ignore .env` must print `.env`; if it does not, add the file to `.gitignore`.

### 5. Inform all collaborators

Use a GitHub Security Advisory or a private channel, and state:

- which secret was affected, in which commit, and since when
- what has been done (revoked, history cleaned, new secret created)
- what others must do: get the cleaned history, update `.env`, delete local copies of the old key

---

## Detect Leaks

### Built-in scanner

`scripts/secret_scanner.py` scans the files in the working directory, not the Git history. Matches are shown only as fingerprints (`<redacted len=N sha256:...>`). It exits with code 1 if it finds something.

```bash
# Print findings
uv run python scripts/secret_scanner.py

# Also write a report, readable only by you (0o600)
uv run python scripts/secret_scanner.py --report secret_scan_report.txt
```

### Git history

```bash
gitleaks git --verbose .                                  # before v8.19: gitleaks detect --source . --verbose
gitleaks git --report-path gitleaks-report.json .
git log -S "BRAVE_API_KEY" --all
```

### GitHub Secret Scanning

GitHub reports known patterns automatically and notifies partner providers. Enable it under Settings → Security → Secret scanning.

---

## Prevention

- **Keep secrets in `.env`.** The repository's `.gitignore` already covers `.env`, `*.key`, `*.pem`, `*.crt`, `.encryption_key`, the API key store, `*.bak` and log files. Add `*.p12`, `*.pfx`, `secrets/` or `credentials/` if you use them.
- **Keep `.env.example` current**, with placeholders only.
- **Scan before committing.** The hooks from `scripts/install-hooks.sh` run CodeQL, not a secret scan. For secrets, you can use [pre-commit](https://pre-commit.com/) with [detect-secrets](https://github.com/Yelp/detect-secrets). Both install a hook in `.git/hooks/pre-commit`, so combine them deliberately.

  ```yaml
  # .pre-commit-config.yaml
  repos:
    - repo: https://github.com/pre-commit/pre-commit-hooks
      rev: v4.4.0
      hooks:
        - id: detect-private-key
        - id: check-added-large-files
          args: ['--maxkb=1000']
    - repo: https://github.com/Yelp/detect-secrets
      rev: v1.4.0
      hooks:
        - id: detect-secrets
          args: ['--baseline', '.secrets.baseline']
  ```

  ```bash
  pip install pre-commit detect-secrets
  detect-secrets scan > .secrets.baseline
  pre-commit install
  ```

- **Scan in CI.** The repository has no secret-scan workflow yet. A Gitleaks job could look like this; pin the actions to a full commit SHA as in the other workflows:

  ```yaml
  # .github/workflows/secret-scan.yml
  name: Secret Scan
  on: [push, pull_request]
  permissions:
    contents: read
  jobs:
    scan:
      runs-on: ubuntu-latest
      steps:
        - uses: actions/checkout@v4
          with:
            fetch-depth: 0
        - uses: gitleaks/gitleaks-action@v2
          env:
            GITHUB_TOKEN: ${{ secrets.GITHUB_TOKEN }}
  ```

---

## Post-Incident Review

Responsibilities: the security lead coordinates, DevOps cleans the history (both via [crawllama.support@protonmail.com](mailto:crawllama.support@protonmail.com)), and the API owner rotates the keys with the provider.

Write a short incident report with date, severity, status, summary, timeline (pushed, detected, revoked, history cleaned, new secret deployed), root cause, actions taken and preventive measures. Record what went well, what went poorly and what will change.

## Further Resources

- Tools: [BFG Repo-Cleaner](https://rtyley.github.io/bfg-repo-cleaner/), [git-filter-repo](https://github.com/newren/git-filter-repo), [Gitleaks](https://github.com/gitleaks/gitleaks), [TruffleHog](https://github.com/trufflesecurity/trufflehog)
- [GitHub Secret Scanning](https://docs.github.com/en/code-security/secret-scanning)
- [OWASP Secrets Management](https://cheatsheetseries.owasp.org/cheatsheets/Secrets_Management_CheatSheet.html)
- [Git history rewriting](https://git-scm.com/book/en/v2/Git-Tools-Rewriting-History)
