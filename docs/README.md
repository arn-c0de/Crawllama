# CrawlLama Documentation Overview

> **Status:** Current | **Version:** v1.4.12 | **Last Updated:** 2026-12-04 | **Last Reviewed:** 2026-12-04

Welcome to the CrawlLama documentation! Every document in `docs/` carries a standardized metadata header right below its title showing:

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
<summary><strong>Documentation Status Overview (36 documents)</strong></summary>

| Document | Status | Version | Last Reviewed |
|----------|--------|---------|---------------|
| [SECURITY_AUDIT_2026-07-23.md](SECURITY_AUDIT_2026-07-23.md) | Historical (Partially Resolved) | v1.4.11 (reviewed on v1.4.12) | 2026-12-04 |
| [development/1.4.11-doc-audit-code-findings.md](development/1.4.11-doc-audit-code-findings.md) | Historical (All Resolved) | v1.4.11 (all resolved in v1.4.12) | 2026-12-04 |
| [development/1.4.7-Breachdata-update-plan.md](development/1.4.7-Breachdata-update-plan.md) | Historical (Implemented) | v1.4.7 (reviewed on v1.4.12) | 2026-12-04 |
| [development/PROJECT_STRUCTURE.md](development/PROJECT_STRUCTURE.md) | Current | v1.4.12 | 2026-12-04 |
| [development/bugs/delete_null_file.md](development/bugs/delete_null_file.md) | Current | v1.4.12 | 2026-12-04 |
| [getting-started/ADAPTIVE_HOPS_QUICKSTART.md](getting-started/ADAPTIVE_HOPS_QUICKSTART.md) | Current | v1.4.12 | 2026-12-04 |
| [getting-started/CONFIG_SETUP.md](getting-started/CONFIG_SETUP.md) | Current | v1.4.12 | 2026-12-04 |
| [getting-started/INSTALLATION.md](getting-started/INSTALLATION.md) | Current | v1.4.12 | 2026-12-06 |
| [getting-started/QUICKSTART.md](getting-started/QUICKSTART.md) | Current | v1.4.12 | 2026-12-06 |
| [guides/ADAPTIVE_HOPS.md](guides/ADAPTIVE_HOPS.md) | Current | v1.4.12 | 2026-12-04 |
| [guides/API_USAGE.md](guides/API_USAGE.md) | Current | v1.4.12 | 2026-12-04 |
| [guides/ARENA.md](guides/ARENA.md) | Current | v1.4.12 | 2026-12-04 |
| [guides/CLI_PROVIDER_SELECTION.md](guides/CLI_PROVIDER_SELECTION.md) | Current | v1.4.12 | 2026-12-04 |
| [guides/CLOUD_LLM_INTEGRATION.md](guides/CLOUD_LLM_INTEGRATION.md) | Current | v1.4.12 | 2026-12-04 |
| [guides/CONFIG_REFERENCE.md](guides/CONFIG_REFERENCE.md) | Current | v1.4.12 | 2026-12-04 |
| [guides/EXPORT_REPORT.md](guides/EXPORT_REPORT.md) | Current | v1.4.12 | 2026-12-04 |
| [guides/HALLUCINATION_DETECTION.md](guides/HALLUCINATION_DETECTION.md) | Current | v1.4.12 | 2026-12-04 |
| [guides/LANGGRAPH_GUIDE.md](guides/LANGGRAPH_GUIDE.md) | Current | v1.4.12 | 2026-12-04 |
| [guides/PLUGIN_TUTORIAL.md](guides/PLUGIN_TUTORIAL.md) | Current | v1.4.12 | 2026-12-04 |
| [guides/RAG_ANALYSIS.md](guides/RAG_ANALYSIS.md) | Current | v1.4.12 | 2026-12-04 |
| [guides/SEARCH_IMPROVEMENTS.md](guides/SEARCH_IMPROVEMENTS.md) | Current | v1.4.12 | 2026-12-04 |
| [guides/SEARCH_LIMITATIONS.md](guides/SEARCH_LIMITATIONS.md) | Current | v1.4.12 | 2026-12-04 |
| [guides/TOR_MODE.md](guides/TOR_MODE.md) | Current | v1.4.12 | 2026-12-04 |
| [health/DASHBOARD_STARTER.md](health/DASHBOARD_STARTER.md) | Current | v1.4.12 | 2026-12-04 |
| [health/HEALTH_DASHBOARD.md](health/HEALTH_DASHBOARD.md) | Current | v1.4.12 | 2026-12-04 |
| [health/HEALTH_FEATURES.md](health/HEALTH_FEATURES.md) | Current | v1.4.12 | 2026-12-04 |
| [health/HEALTH_MONITORING.md](health/HEALTH_MONITORING.md) | Current | v1.4.12 | 2026-12-04 |
| [osint/COMPANY_HISTORY_PLAN.md](osint/COMPANY_HISTORY_PLAN.md) | Planned (Not Implemented) | v1.4.12 | 2026-12-04 |
| [osint/COMPANY_INTELLIGENCE.md](osint/COMPANY_INTELLIGENCE.md) | Current | v1.4.12 | 2026-12-04 |
| [osint/OSINT_CONTEXT_USAGE.md](osint/OSINT_CONTEXT_USAGE.md) | Current | v1.4.12 | 2026-12-04 |
| [osint/OSINT_USAGE.md](osint/OSINT_USAGE.md) | Current | v1.4.12 | 2026-12-04 |
| [osint/PHONE_INTELLIGENCE.md](osint/PHONE_INTELLIGENCE.md) | Current | v1.4.12 | 2026-12-04 |
| [osint/SOCIAL_INTELLIGENCE.md](osint/SOCIAL_INTELLIGENCE.md) | Current | v1.4.12 | 2026-12-04 |
| [security/1.4.7-security_analysis_report.md](security/1.4.7-security_analysis_report.md) | Historical (Snapshot) | v1.4.7 (reviewed on v1.4.12) | 2026-12-04 |
| [security/SECRET_LEAK_RESPONSE.md](security/SECRET_LEAK_RESPONSE.md) | Current | v1.4.12 | 2026-12-04 |
| [security/api-security-guide.md](security/api-security-guide.md) | Current | v1.4.12 | 2026-12-04 |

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
- **[PLUGIN_TUTORIAL.md](guides/PLUGIN_TUTORIAL.md)** – Developing and securing plugins
- **[RAG_ANALYSIS.md](guides/RAG_ANALYSIS.md)** – ChromaDB RAG implementation and architecture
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
- **[COMPANY_HISTORY_PLAN.md](osint/COMPANY_HISTORY_PLAN.md)** – *(Planned)* Wayback Machine company history implementation plan

### [Health Monitoring](health/)
System monitoring and test dashboard:
- **[HEALTH_MONITORING.md](health/HEALTH_MONITORING.md)** – Health monitoring system guide
- **[HEALTH_DASHBOARD.md](health/HEALTH_DASHBOARD.md)** – Tkinter GUI test dashboard guide
- **[HEALTH_FEATURES.md](health/HEALTH_FEATURES.md)** – Health monitoring feature overview
- **[DASHBOARD_STARTER.md](health/DASHBOARD_STARTER.md)** – Quick start via starter scripts

### [Development](development/)
Architecture, maintenance & audit notes:
- **[PROJECT_STRUCTURE.md](development/PROJECT_STRUCTURE.md)** – Complete repository & module overview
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
- **[CONTRIBUTING.md](../CONTRIBUTING.md)** – How to contribute
- **[CODE_OF_CONDUCT.md](../CODE_OF_CONDUCT.md)** – Community code of conduct
- **[SECURITY.md](../SECURITY.md)** – Vulnerability reporting policy
- **[CHANGELOG.md](../CHANGELOG.md)** – Release history
- **[MODEL_ARENA_PLAN.md](../MODEL_ARENA_PLAN.md)** – Full Model Arena design specification
- **[config/config.json.example](../config/config.json.example)** – Configuration template
- **[.env.example](../.env.example)** – Environment variables template
- **[pytest.ini](../pytest.ini)** – Test configuration

---

## Directory Structure

```
docs/
├── README.md
├── SECURITY_AUDIT_2026-07-23.md
├── getting-started/
│   ├── INSTALLATION.md
│   ├── QUICKSTART.md
│   ├── CONFIG_SETUP.md
│   └── ADAPTIVE_HOPS_QUICKSTART.md
├── guides/
│   ├── ADAPTIVE_HOPS.md
│   ├── API_USAGE.md
│   ├── ARENA.md
│   ├── CLI_PROVIDER_SELECTION.md
│   ├── CLOUD_LLM_INTEGRATION.md
│   ├── CONFIG_REFERENCE.md
│   ├── EXPORT_REPORT.md
│   ├── HALLUCINATION_DETECTION.md
│   ├── LANGGRAPH_GUIDE.md
│   ├── PLUGIN_TUTORIAL.md
│   ├── RAG_ANALYSIS.md
│   ├── SEARCH_IMPROVEMENTS.md
│   ├── SEARCH_LIMITATIONS.md
│   └── TOR_MODE.md
├── osint/
│   ├── OSINT_USAGE.md
│   ├── OSINT_CONTEXT_USAGE.md
│   ├── SOCIAL_INTELLIGENCE.md
│   ├── PHONE_INTELLIGENCE.md
│   ├── COMPANY_INTELLIGENCE.md
│   └── COMPANY_HISTORY_PLAN.md
├── health/
│   ├── HEALTH_MONITORING.md
│   ├── HEALTH_DASHBOARD.md
│   ├── HEALTH_FEATURES.md
│   └── DASHBOARD_STARTER.md
├── development/
│   ├── PROJECT_STRUCTURE.md
│   ├── 1.4.7-Breachdata-update-plan.md
│   ├── 1.4.11-doc-audit-code-findings.md
│   └── bugs/
│       └── delete_null_file.md
└── security/
    ├── api-security-guide.md
    ├── SECRET_LEAK_RESPONSE.md
    └── 1.4.7-security_analysis_report.md
```

---

## Recommended Learning Path

### 1. Getting Started
1. [README.md](../README.md) – Project overview
2. [INSTALLATION.md](getting-started/INSTALLATION.md) – Detailed installation
3. [QUICKSTART.md](getting-started/QUICKSTART.md) – Quick start
4. [CONFIG_SETUP.md](getting-started/CONFIG_SETUP.md) – Configuration & secrets

### 2. Core Features
1. [ADAPTIVE_HOPS.md](guides/ADAPTIVE_HOPS.md) – Adaptive routing
2. [LANGGRAPH_GUIDE.md](guides/LANGGRAPH_GUIDE.md) – Multi-hop reasoning
3. [API_USAGE.md](guides/API_USAGE.md) – REST API usage
4. [EXPORT_REPORT.md](guides/EXPORT_REPORT.md) – Encrypted report export
5. [HEALTH_MONITORING.md](health/HEALTH_MONITORING.md) – Health monitoring & test dashboard

### 3. Advanced Features
1. [OSINT_USAGE.md](osint/OSINT_USAGE.md) – OSINT operators & modules
2. [COMPANY_INTELLIGENCE.md](osint/COMPANY_INTELLIGENCE.md) – Company intelligence
3. [HALLUCINATION_DETECTION.md](guides/HALLUCINATION_DETECTION.md) – Quality control
4. [ARENA.md](guides/ARENA.md) – Model Arena & regression gating

### 4. Development & Security
1. [PROJECT_STRUCTURE.md](development/PROJECT_STRUCTURE.md) – Codebase structure
2. [api-security-guide.md](security/api-security-guide.md) – API security hardening
3. [SECRET_LEAK_RESPONSE.md](security/SECRET_LEAK_RESPONSE.md) – Incident response

---

## Need Help?

- **Found a bug?** → [Bug Report](https://github.com/arn-c0de/Crawllama/issues/new?template=bug_report.yml)
- **Feature request?** → [Feature Request](https://github.com/arn-c0de/Crawllama/issues/new?template=feature_request.yml)
- **Documentation issue?** → [Documentation Issue](https://github.com/arn-c0de/Crawllama/issues/new?template=documentation.yml)

---

**Back to [Main Page](../README.md)** | **[License](../LICENSE)** | **[Contributing](../CONTRIBUTING.md)** | **[RAG Analysis](guides/RAG_ANALYSIS.md)**
