 **Navigation:** [README](README.md) | [Contributing](.github/CONTRIBUTING.md) | [Security](.github/SECURITY.md) | [Docs](docs/README.md)

---

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Changed
- **Web UI translations as files**: the texts of a language live in `static/locales/<code>.js`, and `static/locales/index.js` lists the languages that the settings offer. A new language is a copied file plus one line there, without a change in the code; `tests/frontend/i18n.test.cjs` fails when a language misses an entry, adds one or has other placeholders. See [Translations](docs/development/TRANSLATIONS.md).

### Planned
- GraphQL API
- Redis cache for production
- Voice interface

## [1.5.0] — 2027-01-02

### Added
- **Company history** (#46): `company-history:"Example Corp" from:2015 to:2026` compares archived versions of a company website from the Wayback Machine and lists dated changes with sources and confidence, observed changes apart from inferred ones. `archive-coverage:` shows the archived years. API: `POST /osint/company/history` and `GET /osint/company/history/coverage`. See [Company History](docs/osint/COMPANY_HISTORY.md).
- **MCP server** (`mcp_server.py`, extra `mcp`): web search, page reading, Wikipedia, local documents and OSINT lookups as tools for Claude Code and other MCP clients. Settings, Tor mode, OSINT terms and hourly limits apply as in the CLI. See the [MCP guide](docs/guides/MCP_SERVER.md).
- **PDF files on the web**: the page reader reads PDF files with text, in the agents and the MCP server. Parsing runs in a separate process with time and memory limits. Scanned PDFs need OCR first.
- **SearXNG** as search provider: set `SEARXNG_URL` and `search.provider`. In Tor mode a local instance is used only if `SEARXNG_USES_TOR=true` confirms that it uses Tor. See [Search limitations](docs/guides/SEARCH_LIMITATIONS.md#searxng).
- **Web UI**: the page at `/` is now a full chat app. It keeps many chats (full-text search, rename, pin, delete, export), shows the answer while an Ollama model writes it, with a stop button that takes effect at once, sources, answer details and report export, and lets you edit or repeat questions. Model switch, settings, memory, plugins, status, cache and restart are available from menus and `Ctrl+K`; the CLI's `/commands` work in the message box. Open tabs stay in sync, and the tab title shows answers finished in the background. English and German, light and dark, desktop and phone.
- **Model picker in the message box**: the model in use is shown next to the send button. Its menu, like the one in the top bar, has a search field and lists all installed Ollama models and the models of the cloud providers. Providers without an API key are folded.
- **Model labels**: the model lists show with small icons what a model is good for: OSINT (uncensored models), code, reasoning, images, fast or all-round. They come from the model's name and from what Ollama reports, can be searched and work as filters. Installed models show their size, and *Slow here* marks those that probably do not fit into the graphics memory. The button with the model in use shows the icon too.
- **Day and night mode**: a sun or moon button in the top bar of the web UI switches the theme, as does `/theme` or `Ctrl+K`. The choice is kept; *System* under Settings > Appearance follows the system again.
- **Livelier web UI**: the llama of a new chat moves next to the answer when a question is sent and nods when it is done. Finished steps show the symbol of their tool, and pages appear while they are being found (new `sources` event of the chat API) before they move to the source panel. Pointing at a citation marks its source, and the other way round. The llama opens the research menu, can be stroked, eats dropped files, shows the answer mode in its visor and gives at most one tip a visit; for an uncertain answer it offers a thorough search. Suggestions of a new chat start with the latest chat and the most used tools. Settings > Appearance has *Animations* (full, subtle, off) and a switch for the tips.
- **Web UI, next steps and versions**: buttons below the latest answer search more thoroughly, shorten it, search only its first website or, after an OSINT lookup, check the addresses it found. An edited or repeated question keeps up to five versions with everything that followed, to switch between with ‹ 2/3 ›; if the chat storage is full, earlier versions go first. The steps of an answer can be opened below it.
- **Web UI, sources**: pointing at a citation shows title, website and excerpt, a click marks the source in the panel (Ctrl+click still opens the page). Each source has a coloured letter for its website; no icons are loaded from elsewhere.
- **Web UI, OSINT reports**: reports are laid out as sheets of facts. IP addresses, emails and domains in them put the matching lookup into the message box.
- **Web UI, chats**: chats can be moved to folders. Deleting one takes effect after eight seconds and can be undone until then. The top bar shows the title, and a click renames the chat. The sidebar has one row of buttons, the rest is under *More*.
- **Web UI, reading**: text size, a wide conversation and colours in code blocks.
- **Stay signed in**: an option at sign-in keeps the browser signed in for 30 days with an encrypted HttpOnly cookie. Revoking the key or changing `CRAWLLAMA_API_KEY` ends it.
- **PDF and Word files as local documents**: the server converts PDF and `.docx` files up to 25 MB to text in a separate process with a time limit. Scanned pages without text are refused with an explanation. New dependency of the `api` extra: `pypdf`.
- **API for the web UI**: `/chats` (saved chats per principal, answers streamed as progress events) and `/webui` (state, models, settings, restart, plugin commands; changes need the admin role). See the [API guide](docs/guides/API_USAGE.md#web-ui-and-chats).
- **Local documents in the web UI**: add text files by file picker or drag and drop, list and delete them, and ask about them with + > *My documents*. Until now documents could only be added from Python. API: `/documents` (admin role). Document hits now reach the model with up to 800 characters instead of 300, the passages behind an answer can be opened below it, and the search also works in *Without web* mode. Document questions have their own prompt, so small models no longer turn file names into web links
- **`/model [name]`** in the interactive CLI: lists installed Ollama models (active one marked) or switches to `<name>`, saves it to `config.json` and restarts the agent. Refuses models that are not installed.
- **`/` and `/help <command>`**: a bare `/` lists all commands (it used to send an empty query to the agent); `/help model` describes one command. Tab completion shows each command's description.
- **Slash-command completion and hints**: Tab completes `/commands` (built-ins and plugins, prompt_toolkit and readline); an unknown single-word command such as `/hlep` suggests the closest match instead of being searched. `/help` and the banner list `/status`, `/model`, `/memory-clear` and `/export-memory`.
- **`--stop`**: `crawllama --stop` unloads the configured Ollama model from RAM/VRAM right away instead of waiting for `llm.keep_alive` (default 10 minutes). Ollama keeps running. Reports when the model is not loaded or Ollama is unreachable (exit code 1); respects `--model`.
- **Ollama URL at startup**: when Ollama is unreachable, the new `url` option asks for another server address (other host, port, Docker, WSL), tests it and can save it. Only `llm.base_url` is written to `config.json`.
- **Tor mode** (#42): optional global toggle (`TOR_MODE=1` or `"tor"` section in `config.json`) that routes all outbound web fetching — crawler, web/news search, OSINT lookups, robots.txt checks and cloud LLM calls — through a Tor SOCKS5 proxy (default `socks5h://127.0.0.1:9050`, host/port configurable). The Tor circuit is verified on startup via `check.torproject.org` and the application fails fast when Tor is unreachable. Hostnames resolve at the Tor exit (remote DNS) and local DNS lookups are skipped while active, preventing DNS leaks; loopback/LAN targets (e.g. local Ollama) stay direct. With Tor mode off, behavior is unchanged.
- **Arena answer A/B** — measure how agent *answers* change after a code, prompt or model change:
  - `live_agent` driver: runs the production agents with the profile's real model and routes queries exactly like the CLI (OSINT bypass, Adaptive System with escalation). Session, memory store and embeddings are isolated per scenario; cache is off; `config.json` is read, never written.
  - `answers` suite: 12 real questions (knowledge, reasoning, hallucination traps, web/wiki, multi-hop, analysis, code, search operators, IP OSINT) with case-insensitive keyword groups, forbidden strings and reference answers. Live and stochastic — not for CI.
  - `arena judge --before <run> --after <run>`: blind A/B + B/A pairwise preference and reference-based pointwise scores from an OpenAI-compatible judge (default: local B1G server), win/tie/loss, paired bootstrap CI and a `--gate` for regressions. Judges stored runs, so the agent model and the judge never share the GPU.
  - Judge prompt `v2`: pointwise rubric scores correctness first and caps fabricated content at 0.2. Regression gate needs a net loss of `--min-margin` (default 2) - an A/A run showed single flips on live-web scenarios.
  - Profiles now reach drivers (`DriverContext.profile`); new `ollama-qwen3-4b` profile; `ollama-llama31-8b` uses `num_ctx` 16384 / `max_tokens` 4096.
- **`arena judge-calibrate`**: label stored answers as good or bad and measure how often the judge agrees. `--gate` warns while the judge is not calibrated.
- **Autonomous eval loop** (`arena eval`): run a live suite → compare with the stored baseline → frontier judge (Claude) → per-area report → optional `--promote`/`--gate`. Docs: `docs/guides/ARENA.md` §2b.
  - Judge backends `claude-cli` (default; `claude -p` with the Claude Code login, no tools/MCP/session) and `anthropic` (Messages API), plus an on-disk judge cache, parallel judge calls and cost/call counters. Answers are redacted (emails, international phones, secret tokens) before going to a cloud judge.
  - Judge rubric `v3`: correctness, completeness, sources, tool use and language scored separately and weighted. Hallucination caps the score at 0.2. The judge sees the reference answer and the tool trace.
  - Tool trace: `tool.started` / `tool.selected` events for web search, page read, wiki, RAG and every OSINT module. New scenario gates `expect.tools` (`must_use`, `any_of`, `must_not_use`, `none`, `max_calls`).
  - `answers-full` suite (76 questions in 18 areas) and `answers-quick` (one per area), generated from `arena/scenarios/build_answers_full.py`. OSINT cases use placeholder data only.
  - New drivers `live_session` (multi-turn through one session) and `live_api` (REST API in-process).
  - New commands `arena baseline`, `arena evals` (score history) and `arena tune` (rank profiles by judge score per area). `./full-screening.sh --eval` adds the eval as a regression gate.
- **`--no-ui`**: `./run_api.sh --no-ui` (Windows: `run_api.bat --no-ui`) or `CRAWLLAMA_NO_UI=true` serves only the REST API, without the web UI.
- **Source panel in the web UI**: search results are listed on the right, cited ones first, with a filter and the search terms used. Select results to ask about these pages only, summarize them or compare two; single websites can be searched from there. On small screens the panel slides in. `/sources` shows or hides it.
- **Questions about chosen sources** (CLI, API and web UI): `sources 1, 3: who runs the company?` answers the question from these pages. Before, the question was ignored and the pages were only summarized.

### Changed
- **Fewer files in the project root**: the health dashboard and `full-screening.sh` are now in `scripts/` (`./scripts/health-dashboard.sh`, `./scripts/full-screening.sh`), the contributing guide, code of conduct and security policy in `.github/`, and the plans and license summary in `docs/`.
- **Faster answers**: a web search asks all engines at once and no longer waits for one that never answers (over Tor every search took 10 to 15 seconds because of it). The Wikipedia fact check looks up all claims of an answer together, with one request per term instead of two. The Ollama request limit lets the few calls of one question start back to back instead of one second apart; sustained load is still spaced by `llm.max_requests_per_minute`.
- **Context window follows the model**: an Ollama model never gets a larger context window than it supports, and the answer length is lowered to fit. Before, Ollama silently cut off the start of long prompts, for example with `wizardlm-uncensored:13b` (4096 tokens) and a configured window of 32768.
- **Fact check for German answers**: German sentences are compared with the German Wikipedia, names are looked up instead of the longest words, and articles about something else are ignored. A sentence counts as confirmed if the article contains its words and numbers; the former text similarity practically never confirmed one.
- **Web UI colours**: the page follows the lighter blue of the new logo's speech bubble. By day the sidebar and panels are light cyan instead of navy, by night the surfaces are a brighter blue, and dialogs have a cyan head.
- **Web UI look**: the logo's llama stands behind the message box of a new chat, navy, orange and cyan are the logo's exact colours in both themes, questions read as headings of their answers instead of chat bubbles, and search results are a ruled list. The start page shows the search syntax behind each entry (`domain:`, `email:`, `site:`). The llama shows what the agent does: it thinks, scans, writes or waits with visor, ears and head, and a badge next to it carries the symbol of the tool in use or chosen. The logo nods when an answer is ready and shakes its head when one failed. In a new chat it looks at the pointer or the text being typed, shows the symbol of a suggestion under the pointer and falls asleep after three minutes without input. With reduced motion it only changes its look. The logo itself (`llama.svg`, `logo.png`, `logo.ico`) now has a speech bubble instead of the circle, a transparent background and a simpler version for small icons. Finished steps line up on a wire. Dialogs carry the same navy, and the llama looks over the sign-in form. The API reference at `/docs` uses the same colours.
- `/model` lists the context limits of the installed models, and switching to a model below 8192 tokens shows a warning.
- Questions about local documents find passages with the exact file name, setting or version in the question (`breach_index.db`, `TOR_MODE`, `3.14`).
- **Document search in other languages**: `rag.ollama_embedding_model` uses an installed Ollama model such as `qwen3-embedding:0.6b` instead of the built-in English one. `/settings` asks for it and tests it before storing it. If the model does not answer, searches and uploads say so instead of blaming the index. `llm.unload_on_exit` also unloads this model. See the [RAG guide](docs/guides/RAG_ANALYSIS.md#search-in-other-languages).
- Tables, code and link lists in newly uploaded documents are stored in smaller passages, because the model did not read the end of long ones. Documents uploaded earlier keep working; upload them again to benefit.
- IP lookups no longer ask whois.net, which is offline and could delay each address by five seconds.
- Reading an imprint or contact page with e-mail address and phone number no longer loads further contact pages.
- Searching local documents starts about ten times faster for short questions, because the encoder no longer pads them to full length. Adding documents that are already stored no longer encodes them again.
- The web UI loads and redraws faster: the browser keeps its files and only asks whether they changed, finished messages are no longer rebuilt, and opened source lists stay open. The sidebar has more room for chats, tables scroll sideways on phones instead of breaking words, and a new chat can be started from the top bar while the sidebar is hidden. Websites behind an answer show without opening the source list, and typing anywhere goes into the message box.
- The `/` menu and `Ctrl+K` list commands that start with the typed text first; `/e` and Enter used to start a new chat. The status dialog is readable on phones.
- Web UI: a question asked while another chat was being answered was lost. It now waits for its turn, and can be stopped while it waits. If the server does not accept a question, its text returns to the message box. Other chats can be deleted while an answer is written.
- Web UI: *My documents* stays chosen after a question, so follow-up questions search the documents as well. The status dialog opens at once while an answer is in progress; values of the agent follow when it is finished.
- Multi-hop answers (*Thorough* in the web UI) keep their sources: numbers are the same across all searches, can be opened, and follow-ups such as *read result 2* work.
- Web UI: saving a memory entry shows that it is waiting for an answer in progress.
- Web UI: sources and details opened below the last answer scroll into view.
- Web UI: after a lost connection (standby, WLAN) the page reconnects to the answer in progress instead of calling the question unanswered. A chat that could not be opened can be clicked again.
- Web UI: an answer says so when a busy computer turned *Thorough* into a quick search, and can repeat it.
- Web UI: progress no longer repeats *Loading the model* for every step, and the remaining OSINT lookups are folded in below an answer.
- Web UI: the context window can be changed under Settings > Model. A model that no longer fits into the graphics memory because of a large window answers several times slower.
- Web search no longer looks for invented websites: a compound such as "Python-Version" started a second search on python-version.de, which could take half a minute. A domain guessed from a name is searched only if the first results contain a site of that name.
- The web UI shortens long questions until *Show all* is chosen, returns to where you stopped reading when you switch chats, and has enough contrast on its orange buttons in the light theme.
- Answers from local documents are no longer cached, and adding, replacing or deleting a document in the web UI clears the response cache. The old content could come back before.
- The `Content-Security-Policy` header no longer ends in a space. With h11 0.16 the server dropped every response because of it.
- Claude 5 models (Opus, Sonnet, Haiku, Fable, Mythos) use their 1M-token context window instead of the 200K fallback, and requests no longer send `temperature` to Claude models that reject it (HTTP 400). Unknown Claude models are treated the same way.
- Claude 5 models reason before answering, and that counts against `max_tokens`. Internal decisions (routing, tool choice, search terms) now run with low effort and the full token budget instead of 8-200 tokens, and an answer whose budget was used up by reasoning is requested once more with a larger one.
- The Wikipedia fact check caches every page it compared, not only matching ones, finds search terms with umlauts and accents, and picks the same terms on every run.
- The hallucination detector no longer splits sentences at decimal points, so "3.7 million" stays one claim.
- The hallucination detector no longer reports phrases such as "not the" as contradictions, and "5%" or "$10" no longer counts as supported by "15%" or "$100".
- Contact details of a page keep their order, and a phone number is listed once instead of also as fragments.
- One GPU value that nvidia-smi does not report no longer hides all GPUs in the health dashboard.
- Phone numbers on a page keep an area code in front of a slash ("0201/1234567"). Removed the unused `extract_text_from_pdf` and `extract_text_from_docx`.
- Role lists and RBAC statistics read Redis in batches instead of once per role.
- Username checks use the crawler's robots.txt rules: a platform whose `robots.txt` cannot be fetched (network error, 5xx) is skipped for an hour instead of being queried. A missing file (404) still allows access.
- The phone lookup tables (`phonenumbers` geocoder and carrier) load with the first phone analysis instead of at startup.
- Removed modules without any caller: `core/lazy_loader.py` (deprecated, use `core.unified_loader`), `core/registry.py` and the alias `core/plugin_verification.py` (use `core.plugins.verification`).
- **Less waiting and repeated work:**
  - Stalled DNS lookups no longer report healthy hosts as blocked: URL checks wait up to 6 s instead of 2 s, and stalled lookups no longer hold up others. Email and domain lookups ask again after 2 s, so one lost DNS packet no longer fails them, and mail servers are checked in parallel.
  - The local breach index finds an address even when more than 20 similar addresses or repeated entries match first, and reports every list that contains it. Scanning text lists is several times faster.
  - Phone searches use the common spellings of a number (`030 90120000`, `+49 30 90120000`, `+493090120000`) in a fixed order. Before, three random variants were searched, some with a wrongly split area code. Lower-case region codes are accepted.
  - Company reports name an official domain only if it contains the company name, and prefer the main site (`siemens.com`) to subdomains. Before, a news site could be reported as the company's domain. Words such as "define" or "factory" no longer count as risk (`fine`) or leadership (`CTO`) hits.
  - Reading a page loads its contact page and legal notice first. Before, anchors and duplicate links could use up the three pages it loads. Phone numbers and email addresses keep their page order; before, a random selection was shown. Links to the same site with and without `www.` both count.
  - German answers that only report a failure ("Leider konnte ich ...") get a low confidence like English ones, so adaptive mode tries a stronger strategy.
  - Breach reports no longer show CLEAN when some sources did not answer: they name those sources and report "no hits, but incomplete". Such a check also no longer replaces a stored COMPROMISED result.
  - `email:a@x.com, b@y.com` and several numbers after `phone:` are all analyzed, not only the first. Each one counts towards the hourly limit. This includes lists of international numbers (`phone:+49..., +49...`) and of IP addresses, domains and usernames.
  - `email:o'neil@x.com` no longer looks up neil@x.com. Addresses with an apostrophe or an umlaut domain are accepted, two dots in a row are not. Phone reports show the country and, separately, the area (Germany, Berlin).
  - OSINT operators accept quotes, a leading `@`, a port after an IPv4 address and a space after the colon (`ip: 192.0.2.1`). `remember phone:` and `forget phone:` sent to the API take the whole number, not only the part before the first space.
  - References to results work as the list shows them (`source [2]`, `quelle [1] und [3]`), with `#2` or `no. 2`, and as "open the second result". "Google CEO" searches for Google's CEO instead of "CEO". Questions with he, his, they or it keep the context of the conversation.
  - Scanning a stored domain, IP address or username again updates its saved details. Before, the results of the first scan stayed in memory. Lookups that fail keep the earlier details.
  - Username scans list platforms that refused the request or did not answer, instead of reporting "not found". A redirect to a login page no longer counts as a profile.
  - Company names are recognized in quotes and in questions: `company:"Acme GmbH"` and "Was macht die Siemens AG?" no longer search for the quote mark or the whole question. Sections whose search returned nothing say "not assessed" instead of "no risk signals".
  - Username checks probe up to 5 platforms in parallel; breach sources are queried in parallel. Requests to one platform or source stay sequential, and results keep their order.
  - Company discovery, phone mentions, `site:` follow-up searches and DNS lookups run in parallel (at most 3 searches or 4 DNS lookups). Company searches stay sequential when a Brave or Serper key is set, because those providers limit the request rate.
  - `read_page` parses each page once instead of four times. A malformed link no longer discards the whole page.
  - Cache writes no longer scan the whole cache directory. Usage is measured again after 60 s, after writing 5 % of the quota, or when the limit is reached; eviction then frees space down to 90 %. Several processes sharing a cache can exceed the limit briefly.
  - The CLI loads LangChain only when the agent's tools are built.
- The agent, memory, OSINT and health packages load public exports on demand. The agent initializes optional analyzers only after the query passes compliance checks.
- CLI configuration, Ollama commands and startup checks now live in separate modules. Agent, tool and API memory operations share one category list and keep their existing permissions.
- Removed `SocialIntelligence.monitor_social_activity`, which returned fixed values, and the unread `config/social_intel_config.json`.
- Documentation checked against the code, corrected and shortened. Changelog entries up to 1.4.5 are condensed; the full text is in the git history.
- First-time installation docs: `INSTALLATION.md` is now the single complete guide (Ollama install and service check, setup prompts, verification, `llm.base_url` for remote/Docker/WSL, model choice with RAM needs, web search and RAG, troubleshooting). `QUICKSTART.md` became "First Steps" and documents picking search results by number (`source 2`, `sources 1-3`, `compare source 1 and 2`).
- Ollama unavailable at startup: pressing Enter now exits instead of starting the cloud provider setup.
- `/settings` no longer asks for `rag.embedding_model`; the setting is unused (RAG uses ChromaDB's built-in `all-MiniLM-L6-v2`) and is documented as such.
- Replaced the vulnerable `orjson` dependency with `meteorjson` for ChromaDB, LangSmith and LangGraph SDK (#168–#170). Use uv 0.9.8 or newer and run `uv sync` with your usual extras to update existing installations.
- GitHub workflows reference every action by full commit SHA instead of a movable version tag (`actions/checkout`, `actions/configure-pages`, `actions/jekyll-build-pages`, `actions/upload-pages-artifact`, `actions/deploy-pages`, `astral-sh/setup-uv`); the versions are the ones the tags pointed to, so the runs do not change.
- **Refactoring pass** (no intended behavior change unless listed): duplicated logic moved into shared helpers and magic numbers into named constants across agent core, OSINT, tools/utils, core services, API, CLI and arena.
  - New shared helpers: `utils/units.py` (`mb_to_bytes`, `bytes_to_mb`), `cli/providers.py` (`PROVIDERS` registry used by setup and `/settings`), `core/osint/_common.py` (`classify_severity`, `EMAIL_SYNTAX_RE`), `core.agent.constants.is_result_reference` (CLI, API and agent), `arena.statistics.mean`, `HallucinationResult.disabled()`, `DEFAULT_OLLAMA_BASE_URL` / `DEFAULT_OLLAMA_MODEL` in `core/model_registry.py`.
  - `utils.safe_fetch.ResponseTooLargeError` (a `ValueError`) replaces matching on the error text for oversized responses.
  - `OllamaClient` now honors `max_retries`, `retry_min_wait` and `retry_max_wait` (they were ignored; the effective defaults of 3 attempts and 2-10 s stay the same, so the `retry_min_wait` default is now 2).
  - `UnifiedLoader.get_tool` raises `ValueError` for a tool config with neither `class` nor `func` instead of returning `None`.
  - `AsyncFetcher` error results now always include `headers` (empty dict).
  - `/settings` shows the same provider descriptions as the startup setup.
  - `scripts/cleanup_memory.py` and `scripts/debug_ddgs.py` no longer run on import.

- **Refactoring pass, round 2** (output, stored formats, API and CLI surface unchanged): long functions split and repeated blocks moved into helpers or lookup tables in `core/health/`, `arena/`, the OSINT modules, `core/agent/`, `api/`, `cli/` and `scripts/`.
  - Notable helpers: `arena.compare.compare_stored_runs`, shared JSONL read/write in `arena/store.py`, `ComponentHealth` result factory in `core/health/component_checker.py`, `cli.providers.configured_provider`, `_bad_request` in `api/validation.py`.
  - Health widgets import the theme relatively (`from ..theme import ...`); importing them as a package no longer puts `core/health` on `sys.path`.
  - `scripts/check_issues.py` no longer runs on import and lists an error finding without a location instead of crashing.
- **Refactoring pass, round 3** (output, stored formats, API and CLI surface unchanged): more shared helpers and single definitions instead of copies.
  - New shared modules: `utils/content_sanitizer.py` (crawled-content sanitizers, moved out of `tools/page_reader.py`, which re-exports them), `core/agent/intents.py`, `core/plugins/lifecycle.py` (plugin startup/shutdown for API and CLI), `core/health/palette.py`.
  - New shared helpers: `unique_by_url`, `keyword_regex`, `truncate_at_word`, `chmod_quietly`/`create_owner_only`, `security_store_errors`, `create_budgeted_llm_client`, `default_response_reserve`, route guard sets (`ADMIN_WRITE`, `USER_WRITE`, ...) and `DEFAULT_REGION`/`DEFAULT_RANKING_PROFILE`/`DEFAULT_USER_AGENT`.
  - OSINT breach sources share the request, failure guard and result factory; arena shares the secure-write primitive, judge retry loop and run labels; health singletons use `lazy_singleton`.
  - Removed code without any caller, e.g. `utils/resource_monitor.py`, `web_search_news`, `wiki_search`, `safe_post`, deprecated `text_cleaner` wrappers and the unused loader shims in `core/unified_loader.py`.
- **Refactoring pass, round 4** (output, stored formats and routes unchanged; removed settings and functions are listed under *Removed*):
  - New modules: `core/security_storage.py` (Redis, memory and file backends of the API-key, role and CSRF managers), `core/osint/module.py` (`IntelModule` protocol and registry; every OSINT module has `analyze()` and `format()`), `core/llm_protocol.py` (`LLMClient`, the interface shared by the Ollama and cloud clients), `static/js/answers.js` and `static/js/palette.js` (split out of `app.js`).
  - Web UI split by area: `static/js/chat/` (state, sidebar, conversation, sources, message box, answering), `static/js/dialogs/` (one module per dialog, replaces `panels.js`), shared `widgets.js`, `overlays.js`, `icons.js` and `storage.js`, and `static/css/` instead of `app.css`.
  - `POST /query-adaptive` routes through `route_query` in `core/agent/routing.py`, the function the CLI and the web chat use. As before, it runs no memory commands and needs the Adaptive System.
  - `SearchAgent` no longer forwards to its flows. They call each other through public methods (`result_flow.handle_result_reference`, `context_builder.build_conversation_context`, `intel_flow.memory_store_context`); `query_direct` and `depends_on_conversation` are public, and `stream_enabled(config)` is a function in `core/agent/answers.py`.
  - The `/settings` editor is built from one table (`SETTINGS` in `cli/settings_editor.py`). `api.runtime.agent_session` switches the shared agent to a chat's session and back.
  - `tests/security/test_route_authorization.py` records what every API route requires (key, role, CSRF token). A new or changed route fails there until its access level is stated.
- A Redis outage in the rate limiter and an unexpected error are logged separately, the second with its traceback. Both still fall back to the limit kept in the process.
- The circuit breaker counts failures per host regardless of spelling (upper case, trailing dot, credentials in the URL). Different ports of one host stay separate.
- `AuditLogger.get_stats` reads a rotated log file once and parses it again only when it changes. The current file is read on every call.
- The system monitor samples the CPU once per reading instead of twice.
- `deployment/crawllama.service` sets more systemd restrictions (`ProtectKernelLogs`, `ProtectHostname`, `RestrictRealtime`, `RestrictNamespaces`, `RestrictAddressFamilies`, `LockPersonality`, `SystemCallArchitectures=native`) and does not load the project's `.env`. Put all secrets into `/etc/crawllama/crawllama.env`.
- OSINT lookups write one kind of info line to the log (`Analyzing <type>: <redacted value>`).
- The application code (`api`, `cli`, `core`, `tools`, `utils`, `arena`) passes mypy with `check_untyped_defs` against Python 3.11, the lowest supported version.
- Cached answers follow the hallucination check settings of the running Ollama client. The API launcher uses one worker so live chats can reconnect and stop reliably.
- `ruff` also checks builtin shadowing, async pitfalls, comprehensions, logging, pytest style, returns and simplifications (rule families `A`, `ASYNC`, `C4`, `FLY`, `FURB`, `LOG`, `PERF`, `PGH`, `PIE`, `PT`, `RET`, `SIM`).

### Removed
- `utils/cli_helper.py`: not imported anywhere.
- Hallucination settings that never had an effect: `detection_level`, `fact_confidence_threshold`, `max_processing_time`, `cache_enabled`, `batch_size`, `context_analyzer.min_context_overlap` and `context_analyzer.contradiction_threshold`. They are gone from `config/config.json.example`, and `/settings` no longer asks for the detection level and the processing time. An existing `config.json` may keep them; they are ignored.
- Python functions that nothing in the application called:
  - OSINT: `EmailIntelligence.search_email_online`, `find_company_pattern` and `generate_breach_report`, `EmailVulnerabilityIntel.generate_vulnerability_report`, `PhoneIntelligence.search_phone_online`, `QueryEnhancer.expand_context` and `suggest_sources`, `OSINTTool.enhance_query` and `OSINTTool.discover_social_profiles_by_email`, and the breach sources' `health_check`, `BreachManager.health_check_all` and `SourceHealth`.
  - LLM client: `OllamaClient.stream_generate` and `OllamaClient.get_embeddings`.
  - Security: `sanitize_llm_output` with `DANGEROUS_PATTERNS` (applied nowhere; the web UI escapes answers in its Markdown renderer), and `ENDPOINT_PERMISSIONS` with `RBACManager.get_endpoint_required_role` (never enforced and different from the routes; the roles are checked on the routes themselves).
  - Parameters without effect: `performance_tracker` of `AdaptiveHopManager` and `metadata` of the hallucination detector's `detect()`.
- `scripts/1.4.5_all_functions_complete.txt` and `scripts/check_issues.ps1`.

### Fixed
- **Web UI reacts again in an open chat**: choosing a source or sending a question failed in the script while no research tool was active, so the message box, the source panel and the stop button were not updated. Long answers now appear in shorter steps while they are written.
- **Web UI waits less for the server**: returning to one of the last ten chats shows it at once and loads it again only if it changed. The model menu and the settings open immediately and fill in what the server sends.
- **Links keep ordinary parameters**: URLs shown to the model and the user had `author=`, `keyword=`, `passage=` or `sidebar=` replaced by `***REDACTED***`, because secret names were matched as letters inside a name. Whole words of the name count now (`auth`, `api_key`, `apikey`, `authToken`, `X-Amz-Signature`, `sid` are still redacted).
- **IP report**: organization and AS number are shown when the lookup service reports no ISP, and a private address no longer prints empty "Geolocation" and "Network Information" headings.
- **Web UI composer**: a redraw (answer finished, mode changed, chats synced) keeps the website or file type typed into a research tool, the caret and the focus. A question sent right as an answer ends keeps its spinner and stop button, and a second answer running in another chat no longer redraws the open one.
- **Settings**: the CLI editor refuses negative OSINT limits per hour, like the web UI. Both editors no longer offer `memory.enabled`, `memory.max_entries` and `memory.max_file_size_mb`, which have no effect, and the CLI editor no longer writes `memory.file_path` and `rag.embedding_model` into a new `config.json`.
- **Plain-text pages** are cut to the reading limit before the prompt-injection patterns run; a text file of several megabytes took seconds of CPU.
- **Windows scripts**: `setup.bat` stops when `config.json` cannot be created and cleans up in the project directory, and `health-dashboard.bat` returns the dashboard's exit code.
- `deployment/crawllama.service` no longer sets `ProtectClock`: it turns on the device allow-list, which hides `/dev/nvidia*` and with it the GPU figures of the system monitor. The unit cannot set the clock anyway (no capabilities).
- A role check against a value that is no role is refused instead of passing for everyone (no caller did this).
- Web pages whose server names no character set are decoded correctly: "Über München" became "Ãber MÃ¼nchen". Plain text and Markdown files can be read, and `<base href>` is respected for links.
- Wikipedia: questions such as "Wann wurde die Berliner Mauer gebaut?" find the article about their subject instead of an unrelated one.
- Wikipedia: a busy server is asked a second time after one second.
- Wikipedia: when the German site fails, the English one is asked, and an outage is no longer reported as "No Wikipedia article found". Invalid search settings in a hand-edited `config.json` fall back to the defaults, and quoted phrases count as exact matches in the ranking.
- Web search: Brave and Serper now use the configured region, and Brave the safe search level. File names, dates and parts of e-mail addresses (`node.js`, `2026-12-31`, `bob.smith@...`) no longer trigger extra searches on made-up domains. `lang:python` and other values that name no region stay in the query.
- OSINT: a list of domains no longer crashes when the hourly limit denies one of them, and denied values show the reason. Years and versions are not looked up as usernames.
- Importing the same breach list again adds only missing addresses. Contact pages such as `/%C3%BCber-uns` are found, `/steam` is no longer taken for one.
- API keys saved encrypted with `--setup-keys` are decrypted at startup. The search and LLM clients never saw them before. Saving a key removes its other (plain or encrypted) form from `.env`.
- The `hallucination_detection` section of `config.json` now takes effect for Ollama answers in the CLI and the API, including `warning_mode`. It was ignored before; check `enabled` if you set it earlier.
- The answer check warns far less often about correct answers: dates, named sources, long texts and facts that one Wikipedia introduction does not confirm are no longer strong evidence, and each kind of finding counts once.
- Web searches for follow-up questions keep both the subject and what was asked: "Wie alt ist er?" searches for "Friedrich Merz Alter" instead of "er" or only the name.
- Small local models no longer refuse to answer from local documents because the prompt called them untrusted; the ban on following instructions in sources stays.
- IP lookups read ipinfo.io's JSON address again instead of its web page.
- Searches for versions and ages no longer get the current year appended, which hid official pages and biographies; answers work out an age from the birth date.
- Questions about the current state no longer use search hits dated more than a year ago when enough others exist.
- When a search returns nothing, the agent says so instead of letting the model invent an answer with sources.
- The injection filter also removes "forget the instructions above".
- Memory commands from `/help` work in the CLI without an LLM call: `remember type:value` for all types, `recall [category] [search:...]`, `forget category:...` and `forget all:true`.
- A `max_tokens` value chosen by the user is no longer replaced because it equals the other provider type's default.
- `config.json.example` contains the correct SHA-256 of `example_plugin`.
- CodeQL git hooks no longer pass when CodeQL fails, and recognize error-level findings by rule level.
- Rejected API keys and missing roles are written to the audit log as `authentication` and `authorization` events.
- Multi-hop prompts mark web content as untrusted, and the prompt-injection filter covers German, French and Spanish phrasings.
- `qwen3:4b` and `phi3:14b` use a 32768-token context window instead of the 4096 fallback for unknown models.
- `POST /memory/remember` answers HTTP 400 instead of 500 for invalid values and reached limits. `/security-info` reports the real limit of 100 entries per category and user.
- Audit statistics include rotated log files. Brave searches request at most 20 results. Searching inside a source also understands English wording such as `find ... in source 1`.
- Arena: `timeout_s` is enforced, `params.seed` reaches Ollama models, and `context_utilisation` and `cost_usd` are measured (cost needs prices in the profile).
- IP lookups label an address as cloud hosting by its network (AS number) instead of its first octet.
- `POST /query-adaptive` sends OSINT operators, company lookups and references to earlier results to the search agent, as the CLI does.
- `osint.enabled: false` in `config.json` switches off all OSINT lookups, not only those of the standalone OSINT tool.
- OSINT debug logs no longer contain the looked-up domains, addresses and profile URLs.
- The Jekyll workflow runs on pushes to `main` instead of a branch that no longer exists.
- URL matching and memory query detection avoid backtracking on repeated URL prefixes and long whitespace runs (#733).
- Company reports and numbered follow-ups use the same visible sources. Empty operator and phone searches clear previous results and cached pages.
- Cached answers are scoped to the running provider and model. A pending settings edit leaves that identity intact until the client restarts.
- Standard and multi-hop web searches read the same current options. Empty or fully filtered Brave results now fall through to Serper.
- The CLI detects conflicting additions to the settings file and keeps search settings in sync across tools after a save.
- The web console confirms memory changes only when the API reports success. The agent handles unsupported individual note and domain deletions locally.
- `core.health.create_monitored_rag` and `create_monitored_llm_client` imported classes that do not exist (`tools.rag.RAG`, `core.llm_client.LLMClient`) and raised `ImportError`. They now build a `RAGManager` (wrapping `search`) and the configured LLM client from `config.json`.
- Health dashboard: the current-test label turned near-black on the dark background after a reset; it now returns to the normal text color.
- `scripts/extract_all_functions.py` writes the current date instead of a fixed one and also scans `api/`, `cli/` and `arena/`.
- `--clear-cache` crashed with a `TypeError` before clearing anything; it now clears the configured cache directory.
- Live arena drivers swap the process-wide `MemoryStore` for one in the scenario workdir; OSINT lookups and `remember` previously wrote to the real `data/memory.json` during arena runs.
- Arena verdicts:
  - Repeats of one question no longer fail the regression gate alone, and a tiny score change on fewer than 5 questions is no longer called significant.
  - Score means compare only answers graded on both sides. A judge reply with only some criteria no longer gets an inflated score.
  - A run in which more than 20 % of the questions got no answer (for example because Ollama was down) is inconclusive and never becomes the baseline. `arena judge --gate` also returns 2 for inconclusive reports.
  - A crashed scenario without a `success` expectation fails, and so does a `pure` scenario whose code swallows the blocked network access. DNS lookups and UDP are blocked as well.
  - Token counts that the provider did not report stay unmeasured instead of 0.
  - Number keywords match whole numbers only: "71" no longer matches a part of a URL such as `/154971/`.
  - In session questions the judge and the tool gates see the tools of the scored turn, not those of earlier turns.
- Arena runs record a hash of uncommitted code, so two different uncommitted states of one commit no longer count as the same code. `arena compare` warns when profile parameters, overrides or seeds differ. Gate rules changed (scoring policy 2): comparing with older runs needs `--allow-mismatch scorer`.
- The live `rag_search` scenario uses its own document instead of the user's index, and fails when the document is not found.
- Arena runs: a missing judge or invalid profile is reported before the suite runs, not after. One failed judge request is repeated instead of ending the evaluation. `compare-sha` uses the same profile file for both commits. The worker survives invalid requests.
- The private-person check also covers the search term the model writes. "Where does she live?" passed it, and the agent then searched for the home address of the person named before.
- Follow-up questions such as "Wie alt ist er?" may use the web. They were rated as simple, and simple questions are answered without a search.
- If Wikipedia has no article or cannot be reached, the agent searches the web. Before, the failure message was given to the model as if it were a source.
- The multi-hop agent answers in the language of the question.
- A follow-up question keeps its topic when the model returns no search term, and the final answer knows who "he" or "it" is.
- The multi-hop agent answers from the pages it found when a thinking model returns an empty reply to one of its helper questions. Before, the whole run was thrown away and the question was asked again with a single search.
- The multi-hop agent understands follow-up questions. "Vergleiche seine Politik mit der von Scholz" was searched word for word, because it never saw the conversation. Names from the previous turn are now filled in before the first search, and the private-person check runs again on the result.
- "das Brandenburger Tor" and "gibt es" no longer mark a question as a follow-up. Such questions got the old conversation as context and were never answered from the cache.
- Questions about what the user said before ("Wie viele Haustiere habe ich?", "What did I say?") see the conversation. Before, only pronouns such as "he" or "it" and very short questions did.
- Ollama no longer reloads the model when a new client checks whether reasoning can be switched off. The check used the default context window, so the model was loaded twice more per client. OSINT tool calls use the configured window too.
- With `llm.stream: true`, an answer whose token budget was used up by reasoning is requested once more with a larger one, as without streaming. Before, the user got "Sorry, an error occurred while generating the answer".
- Arena: the agent's "could not generate an answer" notices count as a missing answer, and the progress line names the failed checks. The judge is told when a live agent called no tool.
- Arena: Ctrl+C during a run keeps the finished questions as a partial run instead of losing them. `arena run` has `--area` and `--repeats` and shows progress, as does `arena tune`. Questions whose wording changed since the baseline are not compared. Reports name hard gates that newly fail.
- Arena: identical answers are no longer sent to the judge for comparison, and local judges are counted in the call statistics.
- Web UI: typing in the chat search of the sidebar redraws only the chat list, not the search field.
- Web UI: an answer with a long row of backticks or underscores no longer freezes the page or stops it from being drawn.
- Web UI: code blocks inside a list item no longer start every line with the spaces that indent the block.
- Windows: `run.bat`, `run_api.bat`, `health-dashboard.bat` and `setup.bat` change to the project directory first, so they work when called from elsewhere. `run.bat`, `run_api.bat` and `setup.bat` no longer close the terminal they were called from; `run.bat` and `run_api.bat` return the program's exit code.
- The API server uses the next free port (up to 19 above) when the configured one is in use, instead of stopping after the full startup. The addresses it prints at startup show the port really used, including one set in `.env`.
- `python scripts/cleanup_memory.py` starts again. It could not import the project's modules when run as a script.
- Health test dashboard: when pytest output has no summary line, colored `PASSED`/`FAILED` results are counted as well.
- Roles compare by level in every direction. Only `>=` did; `>`, `<` and `<=` compared the names, so `Role.ADMIN > Role.USER` was false.
- Health test dashboard: the widgets no longer replace Tk's own `update()`. Their methods are now `show_summary`, `record_result` and `advance`.
- `list_sources()` and `remove_source()` on a closed or failed local index raise a `RuntimeError` ("Local index not available") instead of an `AttributeError`.
- Redis rate limiter: a bucket that does not refill reports a reset time. Before, the check failed internally and fell back to the limit kept in the process.
- IP lookups that overlap on one `IPIntelligence` (as the OSINT tool shares it) each use their own connection. Before, the second could borrow the first's session and fail with `AttributeError` or a closed session when the first finished.
- `POST /session/save`, `/session/load` and `/session/clear` answer 503 when the agent is released while the request waits for it (shutdown), instead of 500.
- IP addresses and numbers inside links are no longer stored as phone numbers by auto-store.
- Auto-store no longer takes IBANs, order and invoice numbers, versions and ticket IDs for phone numbers, and keeps the last group of a dotted number such as `030.123.456.78`.
- Email lookups still show the breach and leak results when the social platform lookup fails; the platforms are then reported as unknown. Before, the whole section became "Could not complete analysis".
- `osint.general_osint_limit` also applies to IP and username lookups. They were limited to 100 per hour whatever was configured.
- A single word such as `node.js`, `covid-19`, `python3`, `gpt-4` or `e.g.` is no longer scanned as a username on social platforms. Names joined by `_` and names ending in two or more digits (`john_doe`, `jdoe92`) still are; use `username:` or `@` for all others.
- IP reports show coordinates on the equator or the prime meridian and coordinates a service sends as text, and label `127.0.0.1` and `::1` as loopback instead of private.
- `/status`: when the conversation exceeds the budget, "Available" shows 0 instead of a negative number and the usage bar stays at its full width. "Last Search" and short notes in the memory context end in `...` only when they were cut.
- Log lines show only the country code of a phone number written without separators: `+493090120000` appeared as `+493`.
- A domain with spaces around it is recognized without asking the model.
- An invalid number of zeros such as `0000000` no longer gets the search spelling `+00000`.
- Tests with coverage (`pytest --cov`) no longer run into the timeout while loading the phone number data.

---

## [1.4.12] — 2026-10-26

> **Logic-fix & refactor release.** A codebase-wide review for logic errors, followed by fixes, deduplication into shared helpers and API modernization.

### Fixed

- **Managed API keys** now act for the principal they were issued to. Roles, key listing and revocation follow the owner, so a managed key can list and revoke its owner's keys.
- **Middleware order:** 429 and CSRF 403 responses are now audited and carry the security and CORS headers.
- **Redis rate limiter:** the token-bucket update is atomic (WATCH/MULTI), so concurrent requests can no longer overspend.
- **OSINT batches:** the first e-mail address or phone number is no longer analyzed twice, and both batch types share one batch loop.
- **API sessions per user:** every API principal now has its own conversation session (history, search results, loaded pages). Clients can no longer see or continue each other's results, and follow-up answers are no longer shared through the response cache.
- **Third review round:**
  - **OSINT:**
    - `username:` queries are routed to social intelligence again.
    - A single plain word no longer starts a scan across 12 platforms.
    - The compliance blacklist matches whole words, so "Spyder" and "hackathon" are no longer blocked.
    - Company intent is no longer triggered by words like "ab", "se" or "spa".
    - File names are no longer taken as domains, and short subdomains no longer count as company matches.
  - **Utilities:**
    - Cache writes are atomic in the async path too.
    - Tor mode can be activated twice and still restores the original environment.
    - API keys saved through SecureConfig take effect immediately.
    - Wikipedia summaries come from the page that was actually found.
  - **Deduplication:** one shared query validator, shared CLI routing, an alert-rule base class, one OSINT compliance helper and one Tor-guarded reverse-DNS helper.
- **Second review round:**
  - **Agent and routing:** "ergebnis 2" is recognized as a result reference again, a normal question such as "connection between Einstein and Bohr" no longer triggers a connection analysis, an adaptive escalation really uses tools now (separate caches), the hop limits are applied, and the complexity heuristics match whole words only.
  - **LLM client:** one retry layer instead of up to 27 connection attempts, a cheap health ping, rate limiting for streaming, and context windows chosen by the longest model prefix.
  - **API:**
    - GET /config no longer leaks secrets from lists or credentials in URLs, and `max_tokens` is no longer hidden.
    - PATCH /config refuses to overwrite a `config.json` that failed to load and checks value types.
    - One shared memory store for the whole process.
    - Access to the shared agent session is serialized.
  - **Crawler:** a missing robots.txt (404) no longer blocks the whole site, and rate limiting per domain no longer stalls other domains.
  - **OSINT sources:**
    - Failed sources are reported instead of counting as "not pwned".
    - DeHashed no longer reports a breach when there are 0 hits.
    - Local breach files match the email exactly.
    - HIBP encodes the email correctly in the URL path.
    - Audit hashes are keyed with a secret (HMAC).
  - **Plugins:** the code that runs is exactly the file whose SHA-256 was checked. A plugin is only cached after its initialization succeeded.
  - **Other:**
    - The cache commands clear the configured cache.
    - Prompt-injection detection catches common filler-word variants.
    - Proxy and NO_PROXY checks are fixed.
    - RAG no longer switches itself off permanently.
    - `forget domain:` and `forget note:` work.
    - Arena run deletion and dataset redaction are hardened.
    - The /settings restart uses the same config path as startup.
    - The health dashboard counts errors and timeouts as failures.
- **Security / API:** write endpoints for memory, session and cache now require the `user` role and `GET /config` requires `admin`, matching `ENDPOINT_PERMISSIONS`. The performance tracker and adaptive processor are now stored on the runtime, so `/query-adaptive` stops returning 503. `forget` with a value but no category returns 400 instead of 500. Notes can be stored through `/memory/remember`. A non-ASCII API-key header no longer causes a 500.
- **safe_fetch:** the original error is re-raised after retries, so the typed handlers and the circuit breaker run again. 4xx responses are not retried and no longer block the whole domain. Redirect targets are checked against the blacklist and robots.txt. Credential headers are dropped when a redirect goes to a different host. Fixed the redirect off-by-one and the consecutive-failure counting.
- **Domain blacklist:** patterns loaded from a file are compiled. Matching uses the hostname, so a port or a trailing dot no longer bypasses it.
- **Memory store:** a corrupt `memory.json` is moved to `*.corrupt` instead of being overwritten with empty data. Entry counts no longer include timestamp strings. Notes render correctly. A merge import deduplicates entries within the imported file. The page cache keeps its integer keys after a session reload.
- **OSINT:**
  - Query parser: phone numbers no longer swallow the operators after them, notes keep their full text, `recall` only works at the start of a query, and operators no longer match inside other words.
  - Social profiles are no longer all marked "verified".
  - IP intel: an existing session is reused instead of leaked, cloud ranges are matched by prefix, the fake "0/100" reputation is gone, and the VPN hint works.
  - Phone and email intel: the `00` dialing prefix is handled, malformed local parts are handled, the LeakCheck query is URL-encoded, and in Tor mode a domain no longer counts as existing when the DNS check was skipped.
- **Agent:**
  - Harmless questions are no longer refused as prompt injections ("coffee filter", "security news").
  - Tool use is decided from the first word of the model's answer.
  - The LangGraph confidence and quality scores are parsed correctly (`85`, `85/100`, `8.5/10`).
- **Hallucination detector:** removed contradiction patterns that matched almost every answer. Fixed patterns that could never match. Proper names are matched case-sensitively. The Wikipedia timeout now takes effect. Each config gets its own detector with deep-copied defaults.
- **Utilities:** `run_async` passes coroutine errors through unchanged and works inside a running event loop. The audit-log search returns the newest events first. `clean_html` no longer repeats nested text. ANSI sequences are fully stripped from logs. The prompt-injection filter keeps "+" in normal text such as "C++". Multi-label domains such as `www.example.com` are recognized as search candidates.

### Changed

- New shared helpers replace duplicated code:
  - `core.prompt_budget` replaces four copies of the pre-flight LLM truncation. It now counts the system prompt and keeps the trailing question.
  - `utils.redis_utils.connect_redis` replaces three copies of the Redis setup and redacts credentials in logs.
  - `api.security_config.client_ip` replaces five inline client-IP lookups.
  - `utils.secure_hash.pii_log_id`, the breach name/date helpers, the token-bucket refill, `ResultFlow._get_result` and the memory API's method resolution each replace copied code.
- Modernized APIs: explicit `X | None` parameters, no `asyncio.get_event_loop()` pattern, `asyncio.to_thread`, and `dict.get` idioms.
- Added regression tests for the fixes above.

---

## [1.4.11] — 2026-06-12

> **Refactor & code-quality release.** Large functions across the CLI, agent, FastAPI server, OSINT, RAG, memory, rate limiter and health dashboard are split into smaller focused helpers. No behaviour changes — the runtime trees are identical to 1.4.10.

### Changed

- Split oversized functions (CLI, agent, FastAPI startup/query, OSINT, hallucination detection, session manager, memory export, rate limiter, page reader, health dashboard) into smaller helpers for readability.
- Added a single shared LLM-client factory and shared OSINT report formatters to remove duplicated logic.
- Translated remaining German strings to English.
- Modernized deprecated APIs and brought the repository into full `ruff` compliance.
- Updated current model defaults and added a tests + lint GitHub Actions workflow.

### Fixed

- Deferred-lambda `NameError`, escalation clamp, and test/import hygiene issues.

---

## [1.4.10] — 2026-05-29

> **Security-hardening release.** Addresses findings from a full-surface security & code-quality audit (web/API auth, OSINT data layer, LLM/agent core, secrets/crypto, architecture). Authentication, authorization, prompt-injection handling and rate-limiting now fail securely by default.

---

### Security

#### Critical

- **Real multi-key authentication (C1).** `verify_api_key` now validates credentials against the rotation-capable `APIKeyManager` (multi-key, expiry, revocation) in addition to the bootstrap key. Previously every request authenticated against a single shared static key and all issued/rotated keys were non-functional.
- **Constant-time key comparison (H6).** The bootstrap API key is compared with `hmac.compare_digest`, removing a timing side-channel that could leak the shared secret.
- **Secure-by-default role (C5).** The default RBAC role for unmapped principals is now `READ_ONLY` (was `USER`, which granted write access). The operator's bootstrap key is explicitly elevated to `ADMIN` on startup.
- **Leaked encryption key & file permissions (C2/C3).** `.env`, `.encryption_key` and `config.json` are tightened to `0600`; `SecureConfig` and `setup.sh` now create secret files with owner-only permissions. **Action required:** the historical `.encryption_key` is still reachable in git history (commit on the `1.4.7` branch) — purge it with `git filter-repo` per `docs/security/SECRET_LEAK_RESPONSE.md` and rotate any data encrypted before the key was rotated.
- **DEV_MODE hardening (C4).** The API refuses to start outside DEV_MODE without a persistent `RATE_LIMIT_SECRET` (H9); the `/dev/api-key` endpoint is restricted to loopback clients even in DEV_MODE.

#### High

- **IDOR on API-key revocation (H5).** `DELETE /admin/api-keys/revoke/{key_id}` now verifies key ownership (or `ADMIN` role) and returns `404` for keys the caller does not own, preventing enumeration/lockout of other users' keys.
- **Rate limiter fails closed (H8).** On a Redis outage the limiter now degrades to a process-local token bucket that keeps enforcing limits, instead of allowing all requests (which turned an outage into a DoS amplifier).
- **`RATE_LIMIT_SECRET` no longer silently ephemeral (H9).** A missing secret regenerated on each restart silently invalidated stored key hashes; this is now a fatal startup error outside DEV_MODE.
- **Missing import / error-detail leak (H10).** `sanitize_exception_message` is now imported (the OSINT error handlers no longer raise `NameError`), and the global exception handler no longer returns the exception class name to clients.
- **Prompt-injection coverage for search results (H3).** Search snippets and titles now pass through the same prompt-injection filter as full page reads (they were previously only HTML-stripped) before reaching the LLM.
- **Trust-boundary markers preserved (H3).** `[EXTERNAL_WEB_CONTENT_*]` delimiters around untrusted page content are no longer stripped before generation; content is re-wrapped exactly once so the model can distinguish data from instructions.
- **Multi-hop cost bounding (H4).** `max_hops` is clamped to a hard ceiling (10) regardless of caller input, and an unparseable completion signal now fails safe toward stopping instead of consuming another search+synthesis hop.
- **PII / breach data no longer logged or stored in cleartext (H7).** HIBP responses are no longer logged with bodies; OSINT compliance audit logs store a SHA-256 hash of the query instead of the raw email/phone/IP; local-DB results mask the password portion of `email:password` lines; email/IP/phone are redacted in OSINT operational logs.
- **SSRF parity for `is_safe_url` (H3-validators).** The lightweight `is_safe_url` now delegates to the full SSRF validator, so it also blocks cloud-metadata (`169.254.169.254`), link-local, reserved, multicast and IPv6 ranges.

#### Medium / Low

- **Query parameter injection (H1).** Email/identifier values interpolated into IntelX, LeakCheck, DeHashed and HIBP URLs are now URL-encoded (via `params=`/`quote`), preventing query/path manipulation from crafted inputs.
- **FTS5 query safety (M2).** Local breach-DB lookups quote the search term as an FTS5 string literal, fixing crashes/false negatives on emails containing FTS operators.
- **Proxy credential leakage (M3).** Proxy validation errors log a redacted proxy URL and the error type instead of the raw exception text (which could contain `user:password`).
- **Hardened host/recon surface.** `0.0.0.0` removed from default trusted hosts; `testserver` is only trusted under an explicit test environment; `/security-info` now requires authentication.
- **Session state validation.** Restored session JSON is type-checked and size-capped on load to prevent state poisoning and context bloat.
- **LLM backend URL validation.** The Ollama `base_url` is validated to be an `http(s)` URL at client init.

---

### Changed

- **Non-blocking request handling.** Blocking agent/LLM calls in the async `/query`, `/query-adaptive` and OSINT endpoints are offloaded with `asyncio.to_thread`, so a single slow request no longer stalls the event loop.
- **Headless-safe health module.** `core.health` no longer imports Tkinter at package import time (lazy `HealthDashboard`/`DarkTheme`), so the API and test suite run in headless/server environments without a GUI toolkit.
- **Tooling.** Added `pyproject.toml` with `ruff` and `mypy` configuration (2026 best practices); `bandit-report.json` is no longer tracked.

---

### Fixed

- **Test isolation.** A leaked `CRAWLLAMA_DEV_MODE=true` from the integration suite previously disabled auth/CSRF/RBAC enforcement during the security tests; per-suite `conftest.py` fixtures now scope the development bypass correctly, so the security suite verifies enforcement as intended.
- Duplicate `GET /memory/stats` route definition removed.

---

### Known limitations / planned hardening

- **Full SSRF IP-pinning (H2).** Outbound fetches still re-resolve DNS at connect time (TOCTOU/DNS-rebinding window). Pinning the validated IP via a custom HTTPS adapter is planned; the existing per-redirect re-validation and metadata/private-range blocking remain in place.
- **Unified hardened HTTP client (H1).** Routing every OSINT source through a single client (size caps, redirect policy, IP-pinning) is planned; this release hardens the highest-risk call sites individually.
- **Architecture (non-security).** Splitting the `main.py`/`app.py`/`agent.py` monoliths, an `create_app()` factory with dependency injection, and typed configuration (`pydantic-settings`) are tracked as follow-up refactors.

---

## [1.4.9] — 2026-04-16

> **Company Intelligence overhaul, settings UX improvements, and two security dependency fixes.**

---

### Added

| Feature | Description |
|---|---|
| `FINANCIAL_NEWS_DOMAINS` | Curated set of financial & market news domains for richer company coverage |
| Export Report | Company OSINT results exportable as structured report via `/osint/company` |
| Business Search Query | Additional search strategy in company intel for broader entity discovery |
| Ollama Model Listing | LLM settings now lists locally available Ollama models for quick selection |

---

### Changed

- **`_extract_leadership()`** — Improved executive and leadership extraction from company pages
- **Company intelligence relevance** — Better result ranking and noise filtering
- **Session analysis persistence** — Company OSINT analysis persists across the session for follow-up queries
- **Requirements** — Bumped package versions for compatibility and security

---

### Fixed

- **Company search result format** — Corrected JSON output structure from `/osint/company`
- **Search stability** — Resolved edge cases causing failures under certain query patterns
- **CLI readline prompt wrapping** — Fixed broken prompt display caused by ANSI escape sequences

---

### Security

> Two dependency pins addressing active vulnerability alerts.

## [1.4.8] - 2026-02-12

### Added
- **Company OSINT workflow (MVP)**: Added `CompanyIntelligence` for company-focused discovery (profile, leadership, structure, risk signals) with source aggregation.
- **Natural company routing**: Queries with company intent can trigger OSINT flow without requiring explicit operators.
- **API endpoint**: Added `POST /osint/company` with optional `country`, `region`, and `language` hints.

### Changed
- **OSINT detection consistency**: Unified CLI OSINT detection to include advanced operators and company intent checks.
- **Rate limiting**: Added dedicated rate limit configuration for `/osint/company` (aligned with OSINT limits).
- **Search query extraction**: Added heuristic extraction for explicit web-search intents (e.g. "suche nach ...") and normalization safeguards to reduce malformed search terms.
- **Search ranking behavior**: Added domain-aware supplemental lookup (`site:<domain>`) and domain-match promotion so primary websites appear in top source references.
- **Model context handling**: Added `gpt-oss` context-window registry entry and model-aware token capping to prevent overly aggressive prompt truncation.

### Fixed
- **Company intent false positives**: Tightened detection rules to avoid routing generic non-company questions into OSINT.
- **Input hardening**: Added strict validation/sanitization for company endpoint hints (`country`, `region`, `language`).
- **Query robustness**: Improved company name extraction and search-term escaping for safer query construction.
- **Test reliability**: Prevented integration test fixture side effects by restoring FastAPI lifecycle hooks after tests.
- **Git hygiene**: Ignored `data/.cli_history` to prevent accidental commits of local CLI history.
- **Context budget collapse**: Prevented `prompt_budget=0` scenarios caused by unsafe response token reservation versus model window.
- **Direct LLM fallback stability**: Hardened `_query_direct` handling for empty-string LLM responses to avoid retry/error loops.

## [1.4.7-part3] - 2026-02-12

### Added
- **Model context registry**: Centralized model window lookup with provider fallbacks.
- **Context budget manager**: Token budgeting with response reservation and prioritized context sections.
- **CLI line editing**: Arrow-key navigation and persistent history via `prompt_toolkit`/`readline`.
- **Plugin security**: Allowlist + mandatory `sha256` verification for plugin loading.

### Changed
- **SearchAgent context**: Prioritized conversation context to prevent overflow and preserve relevance.
- **LangGraph agent**: Model-aware context budgeting with token-based truncation.
- **Web fetching**: Config-driven SafeFetcher (allowlist, robots, rate limits, user agent) and stricter robots fallback.
- **Search logging**: Sanitized query logging to reduce sensitive data exposure.

### Fixed
- **Context overflow**: Pre-flight truncation and reserved response budget across LLM clients.
- **Cache eviction**: Loaded page cache now evicts by age using `cached_at` metadata.

### Documentation
- **Plugin tutorial**: Added mandatory allowlist + sha256 steps and examples.

## [1.4.7-part2] - 2026-02-10

### Refactored
- **Modular memory store**: Split monolithic `core/memory_store.py` (1,094 lines) into `core/memory/` package with 9 modules (constants, persistence, quotas, sanitization, operations, breach, export, store). Follows existing `core/health/` and `core/osint/` patterns. Backward-compatible shim keeps all existing imports working.
- **Async web fetching hardening**: `AsyncFetcher` now defaults to `SafeFetcher` to inherit SSRF protection, blacklist/robots checks, rate limiting, and size limits. Redirects are disabled by default.
- **SearchAgent modularization**: Refactored `core/agent.py` into `core/agent/` package with `constants.py`, `session.py`, `tools_flow.py`, and `osint_flow.py` while preserving `SearchAgent` API.

### Fixed
- **`export_memory_snapshot` crash**: Called non-existent `self.get_stats()` — fixed to `self.get_summary()`
- **`memory_store.get_all()` missing**: Added `get_all()` method returning full data dict (used by API endpoints)
- **`memory.remember_note()` missing**: Fixed call in `core/agent.py` to use existing `add_note()`, added `metadata` parameter
- **Redact sensitive info from logs**: Sanitize PII in log output (CodeQL findings)
- **Proxy credential logging**: Redact credentials from proxy URL logs
- **Safe fetch response handling**: Ensure responses are closed reliably and handle missing responses defensively
- **Text extractor limits**: Add size/page limits to PDF/DOCX extraction to prevent memory spikes
- **Agent import compatibility**: `core.agent` now re-exports `OllamaClient` for test and integration compatibility

### Security
- **Websearch escalation fix**: Prevent unauthorized escalation in web search module
- **Modular breach detection architecture** (#22): Restructured breach detection into composable modules
- **Robots.txt fetch hardening**: Add SSRF validation and timeouts when fetching `robots.txt`
- **Redirect control**: Allow redirect handling to be explicitly disabled in `SafeFetcher` and `AsyncFetcher`
- **Allowlist boundary check**: Harden hostname allowlist matching to prevent suffix bypass
- **DNS resolution timeout**: Prevent hangs during SSRF hostname validation
- **Blacklist regex safety**: Skip potentially unsafe user-supplied blacklist patterns
- **Search input validation**: Validate/sanitize parallel search queries to reduce injection and abuse risks

## [1.4.7] - 2026-02-07

### Dependency updates
- **Removed `sentence-transformers`** from the core requirements, which saves about 3-4 GB of PyTorch and CUDA packages. RAG uses ChromaDB's ONNX embedding model instead.
- **`langchain`, `langchain-core`, `langchain-community` and `langgraph` are core requirements**, because the tool registry and the LangGraph agent need them at startup with every provider. This fixes crashes when only the OpenAI provider was selected. Run `./setup.sh` again to install them.

### Security Issue Fixes
- **Pinned protobuf**: Added `protobuf>=6.33.5` to the security overrides section. This pins the transitive dependency (pulled in by `chromadb`) to the patched version that fixes the ParseDict() recursion depth bypass (CVE-2026-0994, Dependabot alert #37).

### Optional LinkedIn API Integration (#19)
- **LinkedIn API as Optional Dependency**: Added `linkedin-api` as a truly optional package that enriches LinkedIn OSINT lookups without breaking core dependencies (ddgs, etc.)
- **Graceful Fallback**: Web scraping remains the default for LinkedIn profile detection; LinkedIn API is only used when `linkedin-api` is installed and credentials are configured
- **New Module**: `core/osint/linkedin_api_intel.py` with try/except import pattern (follows existing ChromaDB pattern in `tools/rag.py`)
- **Setup Scripts Updated**: `setup.sh` and `setup.bat` now offer interactive prompt for optional LinkedIn API installation
- **Requirements Updated**: New `OSINT_LINKEDIN_API` commented section in `requirements.txt` with `linkedin-api==2.3.1` and `lxml==5.3.0`
- **Documentation**: Updated `SOCIAL_INTELLIGENCE.md` with LinkedIn API setup, security warnings, and ToS implications
- **Tests**: Added `tests/osint/test_linkedin_optional.py` covering availability checks, graceful degradation, mocked API integration, and social_intel.py integration

## [1.4.6] - 2025-11-03
### Prevent Prompt-Injection / Tests
- **Fixed Working Prompt Injects** 
- Implemented **Blacklist** in agent.py

## [1.4.5] - 2025-10-29

### Added
- **Cloud LLM support** for OpenAI, Anthropic and Groq alongside local Ollama models.
- **Provider-based token limits:** 16,000 output tokens and 4k-12k context for local models; 2,048 output tokens and 1.5k-5k context for cloud providers. The multi-hop agent truncates web content for cloud providers, which prevents `context_length_exceeded` and `rate_limit_exceeded` errors.
- **Provider setup at startup** when Ollama is unreachable; the application no longer exits.
- Setup lets you choose optional features and creates `config.json` from `config.json.example`.
- **Phone intelligence:** automatic region detection for 11 countries (DE, GB, US, PL, FR, IT, ES, AT, CH, NL, BE), `phone:` with or without quotes, query suggestions and normalized storage without duplicates.

### Changed
- Fewer retry messages and clearer errors for connection failures. Remaining German UI text translated to English.

## [1.4.4] - 2025-10-28

### Added
- **Adaptive agent hopping:** queries are classified as LOW, MID or HIGH by the LLM, query length, multi-part and sequence indicators (heuristics only if the LLM fails).
  - LOW: `SearchAgent` without tools. MID: `SearchAgent` with web search. HIGH: `MultiHopReasoningAgent` with 1-5 hops.
  - Answers with confidence below 0.5 escalate LOW → MID → HIGH, at most twice per query. Thresholds are configurable (0.5/0.7/0.85).
  - Under high load (CPU 80 %, memory 85 %) complexity is lowered and hops are limited to 2.
  - API parameter `force_complexity` (`low`/`mid`/`high`) skips detection. Responses report strategy, resource status, escalation history and elapsed time.
- **Cloud LLM providers** OpenAI, Anthropic and Groq next to Ollama, created through `get_llm_client()`. Startup checks validate the API key for cloud providers.
- **`clear-all`** clears session, cache and memory, regardless of `auto_clear_on_clear`.
- `ui` settings category to show or hide the Adaptive Intelligence Report.
- Unit and integration tests for adaptive hopping.

### Changed
- All CLI queries go through `AdaptiveQueryProcessor`.
- UI text, settings dialogs, error messages and command-line help translated to English.
- Memory load/save messages are logged at DEBUG instead of INFO.

### Fixed
- Windows: CLI output uses ASCII symbols and forces UTF-8 for stdout and stderr.
- `MultiHopReasoningAgent` called `ToolRegistry._web_search_wrapper()` with an invalid `max_results` parameter.

## [1.4.3] - 2025-10-27

### Changed
- System prompts, UI messages, GitHub templates, docstrings and comments translated to English. German text stays where it is needed: name-detection patterns, multilingual test data and locale formats.

## [1.4.2] - 2025-10-26

### Security
- **Prompt injection:** Unicode normalization (NFKC), dangerous-pattern detection, 5000-character limit and marking of external content.
- **SSRF:** DNS-rebinding check, blocking of localhost, private ranges, cloud metadata (169.254.169.254) and IPv6 link-local/unique-local addresses, and only HTTP(S) URLs.
- **Redirects:** followed manually with SSRF validation per hop, at most 5.
- **XSS:** HTML escaping, removal of script tags and event handlers, blocking of `javascript:`, `data:` and `vbscript:` URLs.
- **Path traversal:** plugin names are restricted to safe characters, reserved names are blocked and files must stay in `plugins/`.
- **Rate limiting:** Redis token bucket per user and endpoint (`/query` 10/min, `/osint/query` 5/min, default 60/min) with `X-RateLimit-*` and `Retry-After` headers. Falls back to in-memory without Redis (`REDIS_URL`).
- **Security headers:** CSP, X-Frame-Options, X-Content-Type-Options, X-XSS-Protection, Referrer-Policy, Permissions-Policy, and HSTS for HTTPS.
- **API keys** are logged only as truncated HMAC-SHA256 hashes.
- **Memory quotas:** 100 entries per category and user, 1000 in total.
- `urllib3>=2.5.0` fixes CVE-2025-50181 and CVE-2025-50182.
- 225+ security tests in `tests/security/`.

### Added
- **Memory store** (`core/memory_store.py`) that survives `clear`: `remember`, `recall` and `forget` for emails, phones, IPs, usernames, domains and notes, with search, export/import, `settings memory` and a health dashboard panel.
- **Email breach lookup** (`EmailVulnerabilityIntel`): local breach lists (TXT/CSV), LeakCheck.io, DeHashed web search and GitHub (with `GITHUB_TOKEN`), with a severity level.
- Breach results are saved automatically in `data/memory.json` (`update_email_breach_info()`, `get_email_with_breach_info()`, `format_email_breach_report()`).

### Changed
- Memory operators are parsed before the other OSINT operators.
- Tests moved into category subdirectories; the health dashboard discovers them there.

### Fixed
- `forget email:...` was treated as an email lookup.
- Phone extensions such as `040 822268-0` were parsed as an exclude term.
- The memory panel of the health dashboard showed stale data.

## [1.4.1] - 2025-10-26

### Added
- **IP intelligence** (`core/osint/ip_intel.py`): IPv4/IPv6 geolocation through several services, ISP, reputation and VPN/proxy detection, reverse DNS, WHOIS and network range. No API keys needed.
- **Social intelligence** covers 12 platforms with several check URLs each, robots.txt checks and rate limiting.
- **Batch analysis** for several `email:` or `phone:` targets with summary statistics.
- Automatic detection of IP addresses and usernames, plus the `ip:` operator.

### Changed
- Documentation sorted into categories with a central index in `docs/README.md`.
- Reorganized settings menu, status command and health dashboard layout.

### Fixed
- Memory persistence across sessions, batch processing of several OSINT targets and batch summary statistics.

### Security
- `data/memory.json` is ignored by git, and memory operations are written to the audit log.

## [1.4.0] - 2025-10-25

### Added
- The agent can use all five OSINT types (email, phone, domain, social, IP), for example `osint_search('ip:8.8.8.8')`, and detects IP queries without an operator.
- LICENSE (MIT), CONTRIBUTING, CODE_OF_CONDUCT, SECURITY and CHANGELOG, issue and pull request templates, CODEOWNERS, and a secret-leak response plan.

### Changed
- Documentation moved from the repository root to `docs/`. The README shows highlights instead of the full version history.

### Security
- Dependency audit with pip-audit and secret scanning. 95 of 97 tests passed, 2 integration tests skipped.

## [1.3.0] - 2025-01-24

### Added
- Token counting with tiktoken instead of the chars/4 estimate.
- LLM retries with tenacity (3 attempts, exponential backoff 1-10 s).
- Cache size limit `max_size_mb` (default 500 MB) with LRU eviction, and `cache.clear_on_startup` (default `false`, only expired entries are removed).

### Changed
- `_query_with_tools()` split into 11 focused methods (246 → 37 lines).

### Fixed
- Cache overflow with large embeddings, LLM timeouts without retry, and context overflow caused by inaccurate token estimates.

## [1.2.0] - 2025-01-24

### Added
- **OSINT module** (`core/osint/`): search operators (`site:`, `inurl:`, `intext:`, `filetype:`, `email:`, `phone:`), email and phone intelligence, AI query enhancement, and compliance (rate limits, terms of use, audit log).
- **Health monitoring** (`core/health/`): system monitor, component checks, performance tracking, alerts and a live terminal UI.
- Interactive settings menu by category, `restart` command and context usage tracker.

### Changed
- Higher default `max_tokens`, configurable OSINT result and rate limits, and a safesearch filter (off/moderate/strict).

### Fixed
- OSINT cache references (`source` commands), session persistence with OSINT queries, and errors on empty email/phone results.

## [1.1.0] - 2025-01-23

### Added
- **Multi-hop reasoning** with LangGraph (`core/langgraph_agent.py`): router, initial search, analysis, follow-up, synthesis and critique, with configurable confidence threshold and hop limit.
- **REST API** with FastAPI (`app.py`), including Swagger UI and ReDoc, and SQLite session management.
- **Plugin system** (`core/plugin_manager.py`) with discovery, metadata and dynamic loading.
- Parallel search, lazy loading, async HTTP requests and resource monitoring.
- RAG batch processing, multi-query search, hybrid search and relevance filtering.
- Setup and run scripts for Windows and Unix, and a systemd service.

## [1.0.0] - 2025-01-22

### Added
- Local LLMs through Ollama with streaming and retries.
- Web search with DuckDuckGo and the fallbacks Brave and Serper. Wikipedia lookup in German and English.
- RAG with ChromaDB and Sentence Transformers.
- Automatic tool selection by the LLM, context management and session persistence.
- Fallback manager, rate limiting, robots.txt checks, domain blacklist, safe fetching and TTL cache.
- Interactive CLI with `clear`, `stats`, `save`, `load`, `exit` and `quit`.
- Configuration through `config.json` and `.env`, unit and integration tests.

## [0.1.0] - 2025-01-20

### Added
- Initial beta: Ollama integration, DuckDuckGo search, basic CLI and caching.
