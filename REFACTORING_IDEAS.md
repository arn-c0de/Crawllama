# CrawlLama – Refactoring-Ideen

> **Status:** Teilweise umgesetzt | **Version:** v1.4.12 | **Last Updated:** 2027-01-01 | **Last Reviewed:** 2027-01-01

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
| `StorageBackend`-Strategie (C2) | L | high | Umfang |
| `IntelModule`-Basis | L | high | Umfang |
| Settings-Editor als Schema | L | high | Umfang |
| `SearchAgent` weiter zerlegen | L | med | Kollaboratoren sind schon getrennt |
| `LLMClient`-Abstraktion | M | med | Umfang |
| Zwei Rate-Limiter zusammenlegen | M | med | Verhaltensänderung |
| Query-Routing zusammenlegen | M | med | CLI und API weichen ab |
| Component-State als `Services` | M | med | Tests setzen `api.runtime` direkt |
| Naive Timestamps (C1) | S | low | ändert gespeicherte und ausgegebene Formate |
| `netloc` → `hostname` (C6) | S | med | ändert Rate-Limit-Schlüssel |
| Übrige S-Ideen | S | low–med | siehe Abschnitte |

---

## Übergreifende Muster

### C1 – Verbleibende naive `datetime.now()`
- **Ort:** `core/memory/constants.py:42`, `core/memory/export.py:65`, `core/agent/session.py:169`, `core/agent/intel_flow.py:69`, `core/osint/compliance.py:241,263`, `core/cache.py`, `core/report_exporter.py:23,122`, `api/routers/system.py:125` und mehrere Stellen in `core/health/`.
- **Problem:** Lokale Zeit ohne Zeitzone; über Hosts und Zeitumstellung hinweg mehrdeutig. Sicherheitsrelevante Stellen (API-Keys, RBAC, Audit-Log) nutzen bereits `utils/datetime_utils.utcnow`.
- **Vorschlag:** Auch diese Stellen auf `utcnow()` umstellen. Gespeicherte Altwerte beim Lesen mit `ensure_aware` behandeln; reine Anzeigezeiten können lokal bleiben.
- **Aufwand:** S · **Impact:** low

### C2 – Redis-oder-Fallback-Verzweigung je Storage-Methode
- **Ort:** `core/api_key_manager.py:421-507`, `core/rbac_manager.py:146-214`, `core/csrf_manager.py:70-100`.
- **Problem:** Jeder Zugriff verzweigt selbst mit `if self.redis_client is not None`. Verbindungsaufbau, Fehlerbehandlung und Transaktionen sind schon geteilt (`connect_redis`, `security_store_errors`, `watched_transaction` in `utils/redis_utils.py`).
- **Vorschlag:** `StorageBackend`-Strategie (`RedisBackend`, `FileBackend`, `MemoryBackend`), gegen die die Manager ihre Logik einmal formulieren. Der `FileBackend` kann auch die linearen Scans des Key-Speichers durch einen Index ersetzen.
- **Aufwand:** L · **Impact:** high

### C6 – Host-Extraktion mischt `netloc` und `hostname`
- **Ort:** `utils/rate_limiter.py:71,222`, `utils/safe_fetch.py:194` (`netloc`) gegenüber `:280` (`hostname`), `tools/page_reader.py:56,63`, `core/osint/social_intel.py:275`.
- **Problem:** `netloc` enthält Port und Zugangsdaten und unterscheidet Groß- und Kleinschreibung. Derselbe Host kann dadurch mehrere Rate-Limit- und Circuit-Breaker-Einträge bekommen.
- **Vorschlag:** `url_host()` aus `utils/validators.py` verwenden. `robots.txt`-URLs (`utils/rate_limiter.py:108`) brauchen den Port weiterhin.
- **Aufwand:** S · **Impact:** med

### C7 – Mehrere LRU-Caches und Singleton-Accessoren
- **Ort:** LRU: `core/hallu/cache.py`, `core/unified_loader.py`, `core/cache.py`, `api/sessions.py`. `global`-Singletons: `core/hallu/detector.py:460`, `utils/safe_fetch.py:795,823`, `core/memory/store.py:87`, `cli/config.py:115`, `utils/cli_input.py:39`, `utils/tor_mode.py`.
- **Problem:** Mehrere eigene LRU-Implementierungen; `lazy_singleton` existiert, wird aber nicht überall genutzt.
- **Vorschlag:** `LRUCache` nach `utils/` verschieben und teilen, wo die Semantik passt. Singletons mit Reset-Funktion nur umstellen, wenn `lazy_singleton` das abdeckt.
- **Aufwand:** S · **Impact:** low

---

## 1. Entry-Points

### Zwei Rate-Limiter pro Request
- **Ort:** `api/dependencies.py:282-329` (`check_rate_limit`)
- **Problem:** Ein Request durchläuft zuerst ein Sliding-Window im Prozess (`RATE_LIMIT`, Standard 60 pro Minute) und danach, falls Redis aktiv ist, das Limit je Endpoint. Beide liegen inzwischen in einer Dependency, haben aber eigene Limits und Semantik.
- **Vorschlag:** Entscheiden, ob das globale Limit bei aktivem Redis entfällt oder als bewusste zweite Grenze dokumentiert bleibt.
- **Aufwand:** M · **Impact:** med

### Settings-Editor: imperative Prompt-Blöcke
- **Ort:** `cli/settings_editor.py` (548 Zeilen), Funktionen `_edit_*`
- **Problem:** Die Anzeige ist tabellengesteuert und es gibt Helfer wie `_prompt_number`, Ranges, Auswahlwerte und Defaults stecken aber noch im Code der einzelnen `_edit_*`-Funktionen.
- **Vorschlag:** Settings als deklaratives Schema (Pfad, Typ, Label, Range oder Auswahl, Default) und daraus Anzeige und Bearbeitung ableiten.
- **Aufwand:** L · **Impact:** high

### Query-Routing zwischen CLI und API dupliziert
- **Ort:** `main.py:196` (`_route_query`), `api/routers/query.py:75,103`, `core/adaptive_integration.py:122`
- **Problem:** `session_route` (`core/agent/intents.py`) wird geteilt, die Entscheidung zwischen `SearchAgent`, OSINT, Multi-Hop und Adaptive trifft aber jeder Aufrufer selbst.
- **Vorschlag:** Zentrales `route_query(agent, adaptive_processor, query)` in `core`, das Antwort und Strategie-Metadaten liefert.
- **Aufwand:** M · **Impact:** med

### Globaler Component-State
- **Ort:** `api/runtime.py`
- **Problem:** Agenten, Limiter und Monitore sind Modulattribute, die Endpoints direkt lesen.
- **Vorschlag:** `Services`-Dataclass auf `app.state`, Zugriff über eine Dependency, die Tests überschreiben können.
- **Aufwand:** M · **Impact:** med

---

## 2. Agent-Core

### `SearchAgent` weiter entkoppeln
- **Ort:** `core/agent/agent.py` (621 Zeilen, ursprünglich rund 1960)
- **Problem:** `ToolsFlow`, `OSINTFlow`, `ResultFlow`, `ContextBuilder` und `MemoryIntelFlow` sind ausgelagert. Es bleiben etwa 15 private Methoden, die nur weiterreichen, und die Flows rufen etwa zehn davon über `self.agent._…` zurück (Kopplung in beide Richtungen).
- **Vorschlag:** Flows direkt miteinander oder über ein kleines Interface verbinden und die Weiterleitungen entfernen. Tests patchen einige davon.
- **Aufwand:** L · **Impact:** med

### Kleinere Punkte
- **Web-Search-Tool pro Aufruf neu aufgelöst:** `core/langgraph_agent.py:127` (`_web_search_tool`) → einmal cachen; dabei beachten, dass die Registry Tools zur Laufzeit ändern kann. S · low
- **Stream-Flag:** `core/agent/tools_flow.py:471` liest `llm.stream` direkt aus der Config statt über `agent._stream_enabled()`. S · low

---

## 3. OSINT-Subsystem

### Keine gemeinsame Basis für die Intel-Module
- **Ort:** `core/osint/{email,phone,domain,ip,social,company}_intel.py`; `tools/osint_tool.py:150-191`; `tools/osint_formatting.py`
- **Problem:** Uneinheitliche Einstiege: `analyze_email`, `analyze_phone`, `analyze_domain` und `analyze_company` sind synchron, `lookup_ip` und `analyze_username` asynchron. Formatiert wird teils in Funktionen, teils in Methoden (`format_results`, `format_report`, `generate_social_report`). `_collect_intelligence` braucht deshalb einen Sonderfall je Modul.
- **Vorschlag:** `IntelModule`-Protocol mit `analyze(target)` und `format(result)`, Module in einer Tabelle je Query-Typ registrieren.
- **Aufwand:** L · **Impact:** high

### Kleinere Punkte
- **Cloud-Erkennung über Adresspräfixe:** `core/osint/ip_intel.py:35,399`. Der frühere Substring-Fehler ist behoben, aber ganze /8-Netze wie `3.` oder `54.` gelten pauschal als Cloud-Hosting, IPv6 wird nie erkannt → `ipaddress`-Netze der Anbieter prüfen. S · med
- **Social-Report per String-Verkettung:** `core/osint/social_intel.py:614-671` → Zeilenliste und `section_header` wie in den anderen Reports. S · low

---

## 4. Tools und Utils

### Mehrere External-Content-Marker pro Seite
- **Ort:** `tools/page_reader.py`, `read_page`
- **Problem:** Text, Kontaktblock und jeder Linkblock werden einzeln mit `sanitize_crawled_content_for_llm` umschlossen. Das kostet Tokens und filtert mehrfach.
- **Vorschlag:** Alles zusammensetzen und einmal umschließen. Achtung: `core/agent/context_builder.py` liest die Blocküberschriften, und `max_length` gilt bisher je Block.
- **Aufwand:** S · **Impact:** med

### Zu breites `except` im Redis-Limiter
- **Ort:** `utils/redis_rate_limiter.py:216`
- **Problem:** `except Exception` meldet auch Programmierfehler als Redis-Fehler. Der Rückfall auf den lokalen Token-Bucket selbst ist gewollt, weil das Limit bei einem Redis-Ausfall nicht entfallen darf.
- **Vorschlag:** `redis.RedisError`, `ConnectionError` und `TimeoutError` getrennt behandeln; andere Fehler mit Traceback loggen und trotzdem begrenzen.
- **Aufwand:** S · **Impact:** med

### Kleinere Punkte
- **Überlappende Muster für verdächtige Queries:** `utils/sanitize.py:9-34` pflegt drei Listen; `validate_query` gibt `bool` zurück, `sanitize_query` wirft → eine vorkompilierte Liste. S · low
- **`wiki_lookup`:** `tools/wiki_lookup.py` lädt erst `page`, dann `summary` → ein Request weniger, wenn die Zusammenfassung aus `page` stammt. S · low

---

## 5. Core-Services

### Kein gemeinsames LLM-Interface
- **Ort:** `core/llm_client.py` (`OllamaClient`), `core/cloud_llm_client.py`
- **Problem:** Die HTTP- und Stream-Duplikate sind beseitigt (`_post`, `_iter_stream`), aber beide Clients haben nur zufällig dieselben Methoden.
- **Vorschlag:** `LLMClient`-Protocol mit den Methoden, die der Agent nutzt (`generate`, Streaming, Modellinformationen).
- **Aufwand:** M · **Impact:** med

### `get_stats` ignoriert rotierte Audit-Logs
- **Ort:** `core/audit_logger.py:480`
- **Problem:** `search_logs` liest auch rotierte Dateien, `get_stats` nur die aktuelle. Nach einer Rotation fallen die Zahlen zurück.
- **Vorschlag:** `_log_files_newest_first()` auch in `get_stats` verwenden oder die Beschränkung im Ergebnis benennen.
- **Aufwand:** S · **Impact:** med

---

## Entscheidung nötig: ungenutzte API

Diese Teile haben keinen Aufrufer im Produktivcode. Implementieren, entfernen oder
bewusst als öffentliche API behalten:

| Ort | Ungenutzt |
|---|---|
| `core/osint/social_intel.py` | `monitor_social_activity` mit den Stubs `_get_platform_activity`, `_calculate_overall_sentiment`, `_calculate_activity_level`; `generate_social_report` |
| `core/osint/email_intel.py` | `search_email_online`, `find_company_pattern`, `generate_breach_report` |
| `core/osint/phone_intel.py` | `search_phone_online` |
| `core/osint/email_vuln.py` | `generate_vulnerability_report` |
| `core/osint/query_enhancer.py` | `expand_context` |
| `core/osint/sources/` | `health_check`, `health_check_all` |
| `tools/osint_tool.py` | `enhance_query`, `discover_social_profiles_by_email` |
| `core/llm_client.py` | `chat`, `stream_generate`, `get_embeddings` |
| `utils/sanitize.py` | `sanitize_llm_output` |
| `core/rbac_manager.py` | `ENDPOINT_PERMISSIONS`, `get_endpoint_required_role` |
| `core/hallu/context_analyzer.py` | Config-Schlüssel `min_context_overlap`, `contradiction_threshold` (gelesen, nie ausgewertet) |

Vor dem Löschen die Erreichbarkeit erneut prüfen: Einige Module werden dynamisch
geladen, und mehrere dieser Funktionen haben Tests.

---

## Erledigt

- **Entry-Points:** `app.py` ist in das Package `api/` aufgeteilt (110 statt 2734 Zeilen); `http_errors` und `require_available` ersetzen die Fehler-Boilerplate; Memory-Kategorien kommen aus einer Registry; `build_adaptive_system`, atomarer Config-Write (`utils/config_file.py`), Provider-Registry (`cli/providers.py`) und `derive_key_identity` sind geteilt; `validate_url`-Duplikat und `refresh_session`-Stub sind entfernt.
- **Agent-Core:** verwaister SQLite-`SessionManager` entfernt; Retry umschließt nur noch die Generierung; Token-Budget in `core/prompt_budget.py` (C5); `OSINTComponents` statt 8-Tupel; geteilte Helfer für Ergebnis-Kompaktierung, Seitenladen und Suchbegriffe; Forget-Befehl und Tool-Entscheidung zerlegt; wirkungsloser LLM-Aufruf im Router entfernt; Konstanten ausgelagert.
- **OSINT:** zentraler Tor-DNS-Guard, `reverse_dns`, `ip_api_geo`, `weighted_confidence`, `classify_severity`, `section_header`; geteilte Firmensignale, Leerergebnisse, Compliance-Prüfung und Batch-Schleife.
- **Tools:** gemeinsame Such-Pipeline mit einmaliger Auflösung der Einstellungen, die nur bereinigte Felder weitergibt; echtes `hybrid_search`; `_run_tool` in der Registry und `_chroma_guarded` in RAG (C3); `read_page` lädt die Hauptseite nur einmal.
- **Utils:** geteilte Token-Bucket-Mathematik; `ResponseTooLargeError`, `_handle_fetch_failure` und `_fetch_result`; Sanitizer aus `validators.py` nach `utils/sanitize.py` ausgelagert; `mb_to_bytes`, `lazy_singleton`, ein `run_async`; `cli_helper.py` und `core/lazy_loader.py` entfernt.
- **Core-Services:** generisches Speichern und Löschen im Memory-Store; wirksame Retry-Parameter im `OllamaClient`; persistiertes API-Key-Secret; atomarer, gesperrter Key-Speicher; Audit-Suche über alle rotierten Dateien; benannte Scoring-Konstanten (C4); `get_detector` verändert keine übergebene Config mehr; LRU im `unified_loader`; `threshold_color`.
