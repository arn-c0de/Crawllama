# CrawlLama Documentation Overview

> **Status:** Current | **Version:** v1.5.0 | **Last Updated:** 2027-01-01 | **Last Reviewed:** 2027-01-01

Every document in `docs/` carries a standardized metadata header right below its title showing:

- **Status:** `Current` (verified against the codebase), `Planned (Not Implemented)`, or `Historical (...)` (point-in-time plan/audit snapshot)
- **Version:** Release version the document applies to
- **Last Updated:** Date of the last content edit
- **Last Reviewed:** Date the document was last audited for accuracy

Automated verification (also enforced in CI):
```bash
uv run python scripts/check_docs.py               # validate headers, links, tables, fences & CLI flags
uv run python scripts/check_docs.py --print-table # regenerate the status table below
```

<details>
<summary><strong>Documentation Status Overview (42 documents)</strong></summary>

| Document | Status | Version | Last Reviewed |
|----------|--------|---------|---------------|
| [LICENSE_INFO.md](LICENSE_INFO.md) | Current | v1.5.0 | 2027-01-02 |
| [SECURITY_AUDIT_2026-07-23.md](SECURITY_AUDIT_2026-07-23.md) | Historical (Partially Resolved) | v1.4.11 (reviewed on v1.4.12) | 2027-01-01 |
| [development/1.4.11-doc-audit-code-findings.md](development/1.4.11-doc-audit-code-findings.md) | Historical (All Resolved) | v1.4.11 (all resolved in v1.4.12) | 2027-01-01 |
| [development/1.4.12-autonomous-eval-loop-plan.md](development/1.4.12-autonomous-eval-loop-plan.md) | Umgesetzt (Reste unter „Offen") | v1.4.12 | 2027-01-01 |
| [development/1.4.7-Breachdata-update-plan.md](development/1.4.7-Breachdata-update-plan.md) | Historical (Implemented) | v1.4.7 (reviewed on v1.4.12) | 2027-01-01 |
| [development/MODEL_ARENA_PLAN.md](development/MODEL_ARENA_PLAN.md) | Implemented in part (open items in §24) | v1.4.12 | 2027-01-01 |
| [development/PROJECT_STRUCTURE.md](development/PROJECT_STRUCTURE.md) | Current | v1.5.0 | 2027-01-01 |
| [development/REFACTORING_IDEAS.md](development/REFACTORING_IDEAS.md) | Teilweise umgesetzt | v1.4.12 | 2027-01-02 |
| [development/TRANSLATIONS.md](development/TRANSLATIONS.md) | Current | v1.5.0 | 2027-01-02 |
| [development/bugs/delete_null_file.md](development/bugs/delete_null_file.md) | Current | v1.5.0 | 2027-01-01 |
| [getting-started/ADAPTIVE_HOPS_QUICKSTART.md](getting-started/ADAPTIVE_HOPS_QUICKSTART.md) | Current | v1.5.0 | 2027-01-01 |
| [getting-started/CONFIG_SETUP.md](getting-started/CONFIG_SETUP.md) | Current | v1.5.0 | 2027-01-01 |
| [getting-started/INSTALLATION.md](getting-started/INSTALLATION.md) | Current | v1.5.0 | 2027-01-01 |
| [getting-started/QUICKSTART.md](getting-started/QUICKSTART.md) | Current | v1.5.0 | 2027-01-01 |
| [guides/ADAPTIVE_HOPS.md](guides/ADAPTIVE_HOPS.md) | Current | v1.5.0 | 2027-01-01 |
| [guides/API_USAGE.md](guides/API_USAGE.md) | Current | v1.5.0 | 2027-01-01 |
| [guides/ARENA.md](guides/ARENA.md) | Current | v1.5.0 | 2027-01-01 |
| [guides/CLI_PROVIDER_SELECTION.md](guides/CLI_PROVIDER_SELECTION.md) | Current | v1.5.0 | 2027-01-01 |
| [guides/CLOUD_LLM_INTEGRATION.md](guides/CLOUD_LLM_INTEGRATION.md) | Current | v1.5.0 | 2027-01-01 |
| [guides/CONFIG_REFERENCE.md](guides/CONFIG_REFERENCE.md) | Current | v1.5.0 | 2027-01-01 |
| [guides/EXPORT_REPORT.md](guides/EXPORT_REPORT.md) | Current | v1.5.0 | 2027-01-01 |
| [guides/HALLUCINATION_DETECTION.md](guides/HALLUCINATION_DETECTION.md) | Current | v1.5.0 | 2027-01-01 |
| [guides/LANGGRAPH_GUIDE.md](guides/LANGGRAPH_GUIDE.md) | Current | v1.5.0 | 2027-01-01 |
| [guides/MCP_SERVER.md](guides/MCP_SERVER.md) | Current | v1.5.0 | 2027-01-02 |
| [guides/PLUGIN_TUTORIAL.md](guides/PLUGIN_TUTORIAL.md) | Current | v1.5.0 | 2027-01-01 |
| [guides/RAG_ANALYSIS.md](guides/RAG_ANALYSIS.md) | Current | v1.5.0 | 2027-01-01 |
| [guides/SEARCH_IMPROVEMENTS.md](guides/SEARCH_IMPROVEMENTS.md) | Current | v1.5.0 | 2027-01-01 |
| [guides/SEARCH_LIMITATIONS.md](guides/SEARCH_LIMITATIONS.md) | Current | v1.5.0 | 2027-01-01 |
| [guides/TOR_MODE.md](guides/TOR_MODE.md) | Current | v1.5.0 | 2027-01-01 |
| [health/DASHBOARD_STARTER.md](health/DASHBOARD_STARTER.md) | Current | v1.5.0 | 2027-01-01 |
| [health/HEALTH_DASHBOARD.md](health/HEALTH_DASHBOARD.md) | Current | v1.5.0 | 2027-01-01 |
| [health/HEALTH_FEATURES.md](health/HEALTH_FEATURES.md) | Current | v1.5.0 | 2027-01-01 |
| [health/HEALTH_MONITORING.md](health/HEALTH_MONITORING.md) | Current | v1.5.0 | 2027-01-01 |
| [osint/COMPANY_HISTORY.md](osint/COMPANY_HISTORY.md) | Current | v1.5.0 | 2027-01-02 |
| [osint/COMPANY_INTELLIGENCE.md](osint/COMPANY_INTELLIGENCE.md) | Current | v1.5.0 | 2027-01-01 |
| [osint/OSINT_CONTEXT_USAGE.md](osint/OSINT_CONTEXT_USAGE.md) | Current | v1.5.0 | 2027-01-01 |
| [osint/OSINT_USAGE.md](osint/OSINT_USAGE.md) | Current | v1.5.0 | 2027-01-01 |
| [osint/PHONE_INTELLIGENCE.md](osint/PHONE_INTELLIGENCE.md) | Current | v1.5.0 | 2027-01-01 |
| [osint/SOCIAL_INTELLIGENCE.md](osint/SOCIAL_INTELLIGENCE.md) | Current | v1.5.0 | 2027-01-01 |
| [security/1.4.7-security_analysis_report.md](security/1.4.7-security_analysis_report.md) | Historical (Snapshot) | v1.4.7 (reviewed on v1.4.12) | 2027-01-01 |
| [security/SECRET_LEAK_RESPONSE.md](security/SECRET_LEAK_RESPONSE.md) | Current | v1.5.0 | 2027-01-01 |
| [security/api-security-guide.md](security/api-security-guide.md) | Current | v1.5.0 | 2027-01-01 |

</details>

---

## Categories

### [Getting Started](getting-started/)
First steps with CrawlLama:
- **[INSTALLATION.md](getting-started/INSTALLATION.md)** – Complete first-time installation (Ollama, setup prompts, remote Ollama / Docker / WSL, model choice, troubleshooting)
- **[QUICKSTART.md](getting-started/QUICKSTART.md)** – First steps after installation (interactive mode, commands, configuration)
- **[CONFIG_SETUP.md](getting-started/CONFIG_SETUP.md)** – `config.json` vs `.env` setup
- **[ADAPTIVE_HOPS_QUICKSTART.md](getting-started/ADAPTIVE_HOPS_QUICKSTART.md)** – Adaptive Hops quick start (CLI & REST API)

### [Guides & Tutorials](guides/)
Feature-specific guides:
- **[ADAPTIVE_HOPS.md](guides/ADAPTIVE_HOPS.md)** – Adaptive Agent Hopping architecture & configuration
- **[API_USAGE.md](guides/API_USAGE.md)** – FastAPI REST API reference, RBAC, CSRF & examples
- **[ARENA.md](guides/ARENA.md)** – Model Arena, regression harness & live answer A/B (`python -m arena`)
- **[CLI_PROVIDER_SELECTION.md](guides/CLI_PROVIDER_SELECTION.md)** – Switching local & cloud LLM providers via `/settings`
- **[CLOUD_LLM_INTEGRATION.md](guides/CLOUD_LLM_INTEGRATION.md)** – OpenAI, Anthropic, Groq & Ollama integration
- **[CONFIG_REFERENCE.md](guides/CONFIG_REFERENCE.md)** – Complete `config.json` & `.env` schema reference
- **[EXPORT_REPORT.md](guides/EXPORT_REPORT.md)** – Encrypted report export (`/export-report md|txt`)
- **[HALLUCINATION_DETECTION.md](guides/HALLUCINATION_DETECTION.md)** – Hallucination detection & quality control (`core/hallu/`)
- **[LANGGRAPH_GUIDE.md](guides/LANGGRAPH_GUIDE.md)** – Multi-hop reasoning with LangGraph
- **[MCP_SERVER.md](guides/MCP_SERVER.md)** – Use the tools in Claude Code and other MCP clients
- **[PLUGIN_TUTORIAL.md](guides/PLUGIN_TUTORIAL.md)** – Developing and securing plugins
- **[RAG_ANALYSIS.md](guides/RAG_ANALYSIS.md)** – Local SQLite RAG implementation and architecture
- **[SEARCH_IMPROVEMENTS.md](guides/SEARCH_IMPROVEMENTS.md)** – Search provider fallback, regional targeting & ranking profiles
- **[SEARCH_LIMITATIONS.md](guides/SEARCH_LIMITATIONS.md)** – DuckDuckGo result limits & alternatives
- **[TOR_MODE.md](guides/TOR_MODE.md)** – Global Tor SOCKS5 routing, DNS-leak prevention & troubleshooting

### [OSINT Features](osint/)
Open Source Intelligence modules:
- **[OSINT_USAGE.md](osint/OSINT_USAGE.md)** – OSINT quick guide & search operators reference
- **[OSINT_CONTEXT_USAGE.md](osint/OSINT_CONTEXT_USAGE.md)** – Using OSINT results as session context
- **[SOCIAL_INTELLIGENCE.md](osint/SOCIAL_INTELLIGENCE.md)** – 12-platform social media intelligence & optional LinkedIn API
- **[PHONE_INTELLIGENCE.md](osint/PHONE_INTELLIGENCE.md)** – Phone parsing, auto-region detection & E.164 normalization
- **[COMPANY_INTELLIGENCE.md](osint/COMPANY_INTELLIGENCE.md)** – Natural-language company intelligence
- **[COMPANY_HISTORY.md](osint/COMPANY_HISTORY.md)** – Changes of a company website from archived versions

### [Health Monitoring](health/)
System monitoring and test dashboard:
- **[HEALTH_MONITORING.md](health/HEALTH_MONITORING.md)** – Health monitoring system guide
- **[HEALTH_DASHBOARD.md](health/HEALTH_DASHBOARD.md)** – Tkinter GUI test dashboard guide
- **[HEALTH_FEATURES.md](health/HEALTH_FEATURES.md)** – Health monitoring feature overview
- **[DASHBOARD_STARTER.md](health/DASHBOARD_STARTER.md)** – Quick start via starter scripts

### [Development](development/)
Architecture, maintenance & audit notes:
- **[PROJECT_STRUCTURE.md](development/PROJECT_STRUCTURE.md)** – Complete repository & module overview
- **[TRANSLATIONS.md](development/TRANSLATIONS.md)** – How the web UI is translated and how to add a language
- **[bugs/delete_null_file.md](development/bugs/delete_null_file.md)** – Deleting reserved `NUL` files on Windows
- **[1.4.7-Breachdata-update-plan.md](development/1.4.7-Breachdata-update-plan.md)** – *(Historical / Implemented)* Modular breach detection architecture plan
- **[1.4.11-doc-audit-code-findings.md](development/1.4.11-doc-audit-code-findings.md)** – *(Historical / All Resolved)* Code-side findings from the v1.4.11 doc audit

### [Security](security/)
Hardening, incident response & audit reports:
- **[api-security-guide.md](security/api-security-guide.md)** – API security hardening guide (CSRF, RBAC, audit logging, key rotation)
- **[SECRET_LEAK_RESPONSE.md](security/SECRET_LEAK_RESPONSE.md)** – Emergency plan for accidental secret leaks
- **[SECURITY_AUDIT_2026-07-23.md](SECURITY_AUDIT_2026-07-23.md)** – *(Historical / Partially Resolved)* Multi-domain static security audit report
- **[1.4.7-security_analysis_report.md](security/1.4.7-security_analysis_report.md)** – *(Historical / Snapshot)* Security analysis report for v1.4.7

---

## Community & Project Root

- **[README.md](../README.md)** – Main project documentation
- **[CONTRIBUTING.md](../.github/CONTRIBUTING.md)** – How to contribute
- **[CODE_OF_CONDUCT.md](../.github/CODE_OF_CONDUCT.md)** – Community code of conduct
- **[SECURITY.md](../.github/SECURITY.md)** – Vulnerability reporting policy
- **[CHANGELOG.md](../CHANGELOG.md)** – Release history
- **[MODEL_ARENA_PLAN.md](development/MODEL_ARENA_PLAN.md)** – Model Arena design decisions and open items
- **[config/config.json.example](../config/config.json.example)** – Configuration template
- **[.env.example](../.env.example)** – Environment variables template
- **[pytest.ini](../pytest.ini)** – Test configuration

---

## Suggested Reading Order

1. **Start:** [Installation](getting-started/INSTALLATION.md) → [First steps](getting-started/QUICKSTART.md) → [Configuration](getting-started/CONFIG_SETUP.md)
2. **Core features:** [Adaptive Hops](guides/ADAPTIVE_HOPS.md), [REST API](guides/API_USAGE.md), [OSINT](osint/OSINT_USAGE.md), [Health monitoring](health/HEALTH_MONITORING.md)
3. **Development:** [Project structure](development/PROJECT_STRUCTURE.md), [Plugins](guides/PLUGIN_TUTORIAL.md), [Model Arena](guides/ARENA.md), [API security](security/api-security-guide.md)

---

## Need Help?

- **Found a bug?** → [Bug Report](https://github.com/arn-c0de/Crawllama/issues/new?template=bug_report.yml)
- **Feature request?** → [Feature Request](https://github.com/arn-c0de/Crawllama/issues/new?template=feature_request.yml)
- **Documentation issue?** → [Documentation Issue](https://github.com/arn-c0de/Crawllama/issues/new?template=documentation.yml)
