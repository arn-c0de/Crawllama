# CrawlLama – Refactoring-Ideen

> **Status:** Teilweise umgesetzt | **Version:** v1.4.12 | **Last Updated:** 2027-01-02 | **Last Reviewed:** 2027-01-02

Ergebnis einer Analyse der gesamten Codebasis vom 2026-07-23 (rund 52.000 Zeilen
Python), seitdem in mehreren Durchläufen umgesetzt. Am 2027-01-01 wurde jede Idee
gegen den aktuellen Code geprüft: Erledigtes steht nur noch in der Kurzfassung am
Ende, Offenes mit aktuellen Fundstellen in den Abschnitten davor.

Format: **Ort** · **Problem** · **Vorschlag** · **Aufwand** (S/M/L) · **Impact** (low/med/high).

## Inhalt

- [Übersicht der offenen Ideen](#übersicht-der-offenen-ideen)
- [Übergreifende Muster](#übergreifende-muster)
- [1. Entry-Points](#1-entry-points)
- [2. Agent-Core](#2-agent-core)
- [3. OSINT-Subsystem](#3-osint-subsystem)
- [4. Tools und Utils](#4-tools-und-utils)
- [5. Core-Services](#5-core-services)
- [Entscheidung nötig: ungenutzte API](#entscheidung-nötig-ungenutzte-api)
- [Erledigt](#erledigt)

## Übersicht der offenen Ideen

| Thema | Aufwand | Impact | Warum noch offen |
|---|---|---|---|
| `SearchAgent`: Rückrufe der Flows | S | low | Verbleibende Rückrufe sind echte Agent-Logik |
| Component-State als `Services` | M | med | rund 80 Test-Stellen setzen `api.runtime` direkt |

---

## Übergreifende Muster

Keine offenen Punkte. Am 2027-01-02 geprüft und bewusst verworfen:

- **C1, naive `datetime.now()`:** Die verbliebenen Werte (Memory-Einträge, Session, Exporte, Health-Anzeige) werden nur angezeigt oder als Dateiname genutzt, nie mit aware-Zeiten verglichen. UTC würde gespeicherte Dateien mischen und dem Nutzer `+00:00` statt Ortszeit zeigen. Der Festplatten-Cache vergleicht naiv mit naiv; eine Umstellung würde bestehende Einträge um den UTC-Versatz falsch altern lassen.
- **C6, `netloc` in `extract_links`** (`tools/page_reader.py`): Der Port gehört dort zur Herkunft; Links auf andere Ports desselben Hosts sollen nicht als dieselbe Seite gelten.
- **C7, gemeinsame LRU-Klasse:** Die vier Stellen sind je etwa fünf Zeilen auf `OrderedDict` mit eigener Semantik (Sperre, Kapazität null, `touch`). Die verbliebenen `global`-Singletons haben Reset- oder Umschaltfunktionen, die `lazy_singleton` nicht abdeckt.

---

## 1. Entry-Points

Entschieden (2027-01-02): Die zwei Rate-Limiter je Request bleiben. Das Limit je Principal gilt ohne Redis und bei Redis-Ausfall, das Redis-Limit je Endpoint begrenzt teure Endpoints über alle Worker; so steht es auch in `docs/guides/API_USAGE.md`.

### Globaler Component-State
- **Ort:** `api/runtime.py`
- **Problem:** Agenten, Limiter und Monitore sind Modulattribute, die Endpoints direkt lesen.
- **Vorschlag:** `Services`-Dataclass auf `app.state`, Zugriff über eine Dependency, die Tests überschreiben können.
- **Aufwand:** M · **Impact:** med

---

## 2. Agent-Core

### `SearchAgent`: verbleibende Rückrufe der Flows
- **Ort:** `core/agent/agent.py` (568 Zeilen, ursprünglich rund 1960), `core/agent/answers.py`
- **Problem:** Die Weiterleitungen sind entfernt, die Flows rufen einander direkt über öffentliche Methoden. Es bleiben zwei Rückrufe in den Agenten: `agent.query_direct` (`ToolsFlow`, wenn kein Tool passt) und `depends_on_conversation` (inzwischen öffentlich), das `conversation_args` per `getattr` liest. Beides ist Agent-Logik (Prompt, Retry, Follow-up-Erkennung), keine Weiterleitung. Zustand (`session`, `llm`, `config`, `context_manager`, Limits) lesen die Flows weiter über `self.agent`.
- **Vorschlag:** Direktantwort und Follow-up-Erkennung in einen eigenen Kollaborator ziehen. Sechs Tests in drei Dateien setzen `depends_on_conversation`, auch auf Agent-Attrappen außerhalb von `core/agent`.
- **Aufwand:** S · **Impact:** low

Verworfen: `_web_search_tool` in `core/langgraph_agent.py` cachen. Die Auflösung kostet Mikrosekunden vor einer Websuche, ein Cache könnte nach einem Registry-Wechsel ein altes Tool halten.

---

## 3. OSINT-Subsystem

Keine offenen Punkte. Außerhalb des `IntelModule`-Protocols bleiben bewusst: der kurze Social-Abschnitt des Tools (`format()` ist der lange Report), die `region` der Telefonanalyse und `analyze_social_username(platforms=…)`.

---

## 4. Tools und Utils

Keine offenen Punkte. Verworfen: ein einziger External-Content-Marker je Seite in `read_page`. Das spart rund vier Zeilen Prompt, verschiebt aber die Längengrenze je Block an der Prompt-Injection-Grenze.

---

## 5. Core-Services

Keine offenen Punkte. `OllamaClient.chat` steht unter „ungenutzte API".

---

## Entscheidung nötig: ungenutzte API

Am 2027-01-02 bereinigt: was keinen Aufrufer im Produktivcode hatte, ist entfernt.
Bewusst behalten, weiterhin ohne Aufrufer im Produktivcode:

| Ort | Behalten | Grund |
|---|---|---|
| `core/llm_client.py` | `OllamaClient.chat` | `docs/guides/CLOUD_LLM_INTEGRATION.md` zeigt `client.chat(...)` für jeden Client aus `get_llm_client`, auch `"ollama"` |
| `core/hallu/` | `fact_checker.web_search_check`, `fact_checker.min_claim_length` | Weiter ohne Wirkung und so dokumentiert |

Entfernt wurden auch `ENDPOINT_PERMISSIONS` samt `get_endpoint_required_role` (nirgends durchgesetzt und abweichend von den Routen und von `docs/guides/API_USAGE.md`) und `sanitize_llm_output` (nirgends angewendet; die Web-UI escapt im Markdown-Renderer). Was jede Route verlangt, hält jetzt `tests/security/test_route_authorization.py` fest.

---

## Erledigt

- **2027-01-02:** Storage-Backends der Security-Manager (`core/security_storage.py`, C2); `IntelModule`-Protocol mit Registry und tabellengesteuertem `_collect_intelligence`; OSINT-Tool sammelt und formatiert über `analyze()`/`format()` (`OSINTTool._analyze`, Tabellenzeilen nur noch Daten; der kurze Social-Abschnitt und `region` bei Telefonnummern bleiben Tool-eigen); Settings-Editor als Schema (`SETTINGS`); `LLMClient`-Protocol (`core/llm_protocol.py`); `/query-adaptive` nutzt `route_query` (`core/agent/routing.py`), Unterschiede zur CLI sind Parameter; Circuit-Breaker-Schlüssel normalisiert (C6); Redis-Limiter trennt Ausfälle von Programmierfehlern; Query-Muster in `utils/sanitize.py` bauen aufeinander auf; Social-Report als Zeilenliste; 14 Weiterleitungen im `SearchAgent` entfernt, Flows rufen einander über öffentliche Methoden (`handle_result_reference`, `memory_store_context`, …), `is_connection_analysis` und `stream_enabled(config)` sind Funktionen. Bereits vorher erledigt und nur noch als offen geführt: Cloud-Erkennung über AS-Nummern, `get_stats` über rotierte Audit-Logs, `wiki_lookup` mit einem Request je Treffer.
- **2027-01-02, Durchsicht je Bereich:** gemeinsames `_collect_reply` für gestreamte Ollama-Antworten; `command_arguments` für Plugin-Befehle in CLI und Web-UI; `compare_runs`, `_run_one`, `_cmd_judge_calibrate`, `_cmd_model` und die Redirect-Schleife in `safe_fetch` zerlegt; vorkompilierte Muster in `content_sanitizer`, `text_cleaner`, `api/validation.py` und im Health-`TestRunner`; ungenutzte Parameter entfernt; ungenutzte API entfernt (OSINT-Platzhalter und Reports ohne Aufrufer, `health_check` der Breach-Quellen, `stream_generate`, `get_embeddings`, wirkungslose Hallucination-Schlüssel samt Editor-Einträgen, `detect(metadata=)`, `performance_tracker` des Adaptive-Systems, `chat(stream=)`).
- **Entry-Points:** `app.py` ist in das Package `api/` aufgeteilt (110 statt 2734 Zeilen); `http_errors` und `require_available` ersetzen die Fehler-Boilerplate; Memory-Kategorien kommen aus einer Registry; `build_adaptive_system`, atomarer Config-Write (`utils/config_file.py`), Provider-Registry (`cli/providers.py`) und `derive_key_identity` sind geteilt; `validate_url`-Duplikat und `refresh_session`-Stub sind entfernt.
- **Agent-Core:** verwaister SQLite-`SessionManager` entfernt; Retry umschließt nur noch die Generierung; Token-Budget in `core/prompt_budget.py` (C5); `OSINTComponents` statt 8-Tupel; geteilte Helfer für Ergebnis-Kompaktierung, Seitenladen und Suchbegriffe; Forget-Befehl und Tool-Entscheidung zerlegt; wirkungsloser LLM-Aufruf im Router entfernt; Konstanten ausgelagert.
- **OSINT:** zentraler Tor-DNS-Guard, `reverse_dns`, `ip_api_geo`, `weighted_confidence`, `classify_severity`, `section_header`; geteilte Firmensignale, Leerergebnisse, Compliance-Prüfung und Batch-Schleife.
- **Tools:** gemeinsame Such-Pipeline mit einmaliger Auflösung der Einstellungen, die nur bereinigte Felder weitergibt; echtes `hybrid_search`; `_run_tool` in der Registry und `_chroma_guarded` in RAG (C3); `read_page` lädt die Hauptseite nur einmal.
- **Utils:** geteilte Token-Bucket-Mathematik; `ResponseTooLargeError`, `_handle_fetch_failure` und `_fetch_result`; Sanitizer aus `validators.py` nach `utils/sanitize.py` ausgelagert; `mb_to_bytes`, `lazy_singleton`, ein `run_async`; `cli_helper.py` und `core/lazy_loader.py` entfernt.
- **Core-Services:** generisches Speichern und Löschen im Memory-Store; wirksame Retry-Parameter im `OllamaClient`; persistiertes API-Key-Secret; atomarer, gesperrter Key-Speicher; Audit-Suche über alle rotierten Dateien; benannte Scoring-Konstanten (C4); `get_detector` verändert keine übergebene Config mehr; LRU im `unified_loader`; `threshold_color`.
