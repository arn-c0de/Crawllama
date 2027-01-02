// English is the source language: a text without an entry here stays English.
import {storage} from './storage.js';

export const DE = {
    // general
    'Accept terms': 'Bedingungen annehmen', 'Actions': 'Aktionen', 'Add': 'Hinzufügen', 'Cancel': 'Abbrechen', 'Close': 'Schließen',
    'Code': 'Code', 'Commands': 'Befehle', 'Copied': 'Kopiert', 'Copy': 'Kopieren', 'Copying failed': 'Kopieren fehlgeschlagen',
    'Decline': 'Ablehnen', 'Delete': 'Löschen', 'Delete all': 'Alle löschen', 'Delete {entry}': '{entry} löschen', 'Details': 'Details',
    'Edit': 'Bearbeiten', 'Export': 'Exportieren', 'Help': 'Hilfe', 'Loading…': 'Wird geladen…', 'Nothing found': 'Nichts gefunden',
    'Off': 'Aus', 'On': 'An', 'Remove': 'Entfernen', 'Rename': 'Umbenennen', 'Save': 'Speichern', 'Send': 'Senden', 'Settings': 'Einstellungen',
    'Status': 'Status', 'Stop': 'Stoppen', 'Title': 'Titel', 'Try again': 'Erneut versuchen', 'Use': 'Verwenden', 'You': 'Du',
    'This cannot be undone.': 'Das lässt sich nicht rückgängig machen.', '{used} of {max}': '{used} von {max}',
    // errors
    'Request failed (HTTP {status})': 'Anfrage fehlgeschlagen (HTTP {status})',
    'The server cannot be reached': 'Der Server ist nicht erreichbar',
    'The server did not authorize this change': 'Der Server hat diese Änderung nicht freigegeben',
    'The API key changed': 'Der API-Schlüssel wurde geändert',
    'Invalid API address': 'Ungültige API-Adresse',
    'The server sent an oversized chat event': 'Der Server hat ein zu großes Chat-Ereignis gesendet',
    'The chat stream ended during an event': 'Die Chat-Verbindung wurde während eines Ereignisses unterbrochen',
    'Chat storage limit reached. Clear or delete old chats.': 'Chat-Speicherlimit erreicht. Leere oder lösche alte Chats.',
    'Too many requests. Wait a moment and try again.': 'Zu viele Anfragen. Warte kurz und versuche es erneut.',
    'The service is busy. Try again.': 'Der Dienst ist ausgelastet. Versuche es gleich erneut.',
    'Request body capacity reached. Try again.': 'Es werden zu viele Anfragen eingelesen. Versuche es gleich erneut.',
    'Timed out while reading the request body.': 'Die Anfrage wurde nicht rechtzeitig vollständig übertragen.',
    'CrawlLama cannot be loaded': 'CrawlLama kann nicht geladen werden',
    'The agent did not start. Check the model and the server log.': 'Der Agent ist nicht gestartet. Prüfe das Modell und das Server-Log.',
    'Agent not available': 'Der Agent ist nicht verfügbar', 'Chat not found': 'Chat nicht gefunden',
    'This chat is still being answered': 'In diesem Chat läuft noch eine Antwort',
    'The chat is in use. Try again.': 'Der Chat wird gerade verwendet. Versuche es erneut.',
    'Too many active chat answers.': 'Es laufen bereits zu viele Antworten. Warte, bis eine fertig ist.',
    'This model is not installed': 'Dieses Modell ist nicht installiert',
    'Could not reach Ollama': 'Ollama ist nicht erreichbar', 'Ollama request timed out': 'Ollama hat nicht rechtzeitig geantwortet',
    'Ollama did not unload the model': 'Ollama hat das Modell nicht entladen',
    'Only Ollama models can be unloaded': 'Nur Ollama-Modelle lassen sich entladen',
    'config.json was changed on disk. Restart the agent to load it, then try again.': 'config.json wurde auf dem Server geändert. Starte den Agenten neu, um sie zu laden, und versuche es dann erneut.',
    'The agent could not start with these settings. The previous ones were restored.': 'Der Agent konnte mit diesen Einstellungen nicht starten. Die vorherigen wurden wiederhergestellt.',
    'The previous agent is still running. Check config.json on the host before restarting.': 'Der bisherige Agent läuft weiter. Prüfe vor dem Neustart die config.json auf dem Server.',
    'The restart failed. The previous agent keeps running.': 'Der Neustart ist fehlgeschlagen. Der bisherige Agent läuft weiter.',
    'Wrong arguments for this command': 'Falsche Argumente für diesen Befehl', 'The plugin command failed': 'Der Plugin-Befehl ist fehlgeschlagen',
    'Failed to load plugin. Ensure it is enabled in config.json with a matching sha256.': 'Das Plugin wurde nicht geladen. Es muss in config.json mit passender sha256 freigegeben sein.',
    'Failed to reload plugin. Ensure it is enabled in config.json with a matching sha256.': 'Das Plugin wurde nicht neu geladen. Es muss in config.json mit passender sha256 freigegeben sein.',
    'Invalid value, or the memory limit for this category is reached': 'Ungültiger Wert, oder das Limit dieser Kategorie ist erreicht',
    // sign-in
    'Sign in': 'Anmelden', 'Sign in to CrawlLama': 'Bei CrawlLama anmelden', 'API key': 'API-Schlüssel',
    'This key was not accepted': 'Dieser Schlüssel wurde nicht akzeptiert',
    'The value of CRAWLLAMA_API_KEY on the server. It is kept only until this tab is closed or reloaded.': 'Der Wert von CRAWLLAMA_API_KEY auf dem Server. Er bleibt nur gespeichert, bis du diesen Tab schließt oder neu lädst.',
    'You are working without a key. Just close the tab.': 'Du arbeitest ohne Schlüssel. Schließe einfach den Tab.',
    'Sign out': 'Abmelden', 'Forgets the API key in this tab': 'Vergisst den API-Schlüssel in diesem Tab',
    // sidebar and top bar
    'New chat': 'Neuer Chat', 'Chats': 'Chats', 'Search chats': 'Chats durchsuchen', 'Your chats appear here.': 'Deine Chats erscheinen hier.',
    'Pinned': 'Angeheftet', 'Today': 'Heute', 'Yesterday': 'Gestern', 'Last 7 days': 'Letzte 7 Tage', 'Last 30 days': 'Letzte 30 Tage', 'Older': 'Älter',
    'Pin': 'Anheften', 'Unpin': 'Lösen', 'Options for {title}': 'Optionen für {title}', 'Answer in progress': 'Antwort läuft',
    'Hide sidebar': 'Seitenleiste ausblenden', 'Show sidebar': 'Seitenleiste einblenden', 'Chat options': 'Chat-Optionen',
    'Rename chat': 'Chat umbenennen', 'Delete chat': 'Chat löschen', 'Clear chat': 'Chat leeren',
    'Clear this chat': 'Diesen Chat leeren', 'Clear this chat?': 'Diesen Chat leeren?', 'Messages and context': 'Nachrichten und Kontext',
    'All messages and the context of this chat are deleted.': 'Alle Nachrichten und der Kontext dieses Chats werden gelöscht.',
    'Chat cleared': 'Chat geleert', 'Chat and memory cleared': 'Chat und Gedächtnis geleert',
    'Export answer as Markdown': 'Antwort als Markdown exportieren', 'Export answer as text': 'Antwort als Text exportieren',
    'Export last answer as Markdown': 'Letzte Antwort als Markdown exportieren', 'Export last answer as text': 'Letzte Antwort als Text exportieren',
    'This chat has no answer to export yet': 'Dieser Chat hat noch keine Antwort zum Exportieren',
    'Export whole chat': 'Ganzen Chat exportieren', 'Jump to the end': 'Zum Ende springen',
    'Save chat': 'Chat speichern', 'Happens automatically': 'Passiert automatisch', 'Chats are saved automatically': 'Chats werden automatisch gespeichert',
    'Reload chat': 'Chat neu laden', 'Read it from disk again': 'Liest ihn erneut von der Festplatte',
    'Search actions and chats': 'Aktionen und Chats durchsuchen',
    'The computer was busy, so this is a quick search instead of a thorough one.':
        'Der Rechner war ausgelastet, deshalb ist das eine einfache statt einer gründlichen Suche.',
    'Search thoroughly again': 'Noch einmal gründlich suchen',
    'Lookups in the last hour': 'Abfragen in der letzten Stunde', 'Email lookups left': 'E-Mail-Abfragen übrig',
    'Phone lookups left': 'Telefon-Abfragen übrig', 'Other lookups left': 'Andere Abfragen übrig',
    'Saving …': 'Speichert …',
    'The connection to the server was lost': 'Die Verbindung zum Server wurde unterbrochen',
    'Connection lost, reconnecting …': 'Verbindung unterbrochen, verbinde neu …',
    'The model is reading': 'Das Modell liest', 'Lookup limits': 'Abfragelimits',
    'Show more ({n})': 'Mehr anzeigen ({n})', 'Show all': 'Alles anzeigen', 'Show less': 'Weniger anzeigen', '{n} source': '{n} Quelle', 'This chat was deleted elsewhere': 'Dieser Chat wurde an anderer Stelle gelöscht',
    // conversation
    'What do you want to find out?': 'Was möchtest du herausfinden?', 'Message': 'Nachricht', 'Ask a question': 'Stelle eine Frage',
    'Edit message': 'Nachricht bearbeiten', 'The version so far stays available.': 'Die bisherige Fassung bleibt abrufbar.', 'Answer again': 'Neu beantworten',
    'Answers can be wrong. Check the sources.': 'Antworten können falsch sein. Prüfe die Quellen.',
    'Answer ready: {title}': 'Antwort fertig: {title}', 'This question was not answered.': 'Diese Frage wurde nicht beantwortet.',
    'The message is too long': 'Die Nachricht ist zu lang', 'Text (.txt)': 'Text (.txt)', 'Markdown (.md)': 'Markdown (.md)',
    'Your key may only read. Ask an administrator for the user role to start chats.': 'Dein Schlüssel darf nur lesen. Bitte einen Administrator um die Rolle „user“, um Chats zu starten.',
    'Unknown command /{name}. Did you mean /{suggestion}?': 'Unbekannter Befehl /{name}. Meintest du /{suggestion}?',
    'Unknown command /{name}. Type / to see all commands.': 'Unbekannter Befehl /{name}. Tippe /, um alle Befehle zu sehen.',
    'Stopped.': 'Gestoppt.', 'No answer could be created. Details are in the server log.': 'Es konnte keine Antwort erstellt werden. Details stehen im Server-Log.',
    'Ollama is not reachable. Start it with "ollama serve", or choose a cloud provider.': 'Ollama ist nicht erreichbar. Starte es mit „ollama serve“ oder wähle einen Cloud-Anbieter.',
    'The selected model is not installed in Ollama. Choose another one.': 'Das gewählte Modell ist in Ollama nicht installiert. Wähle ein anderes.',
    'Research a topic': 'Thema recherchieren', 'Several linked searches with sources': 'Mehrere verknüpfte Suchen mit Quellen',
    'Check a domain': 'Domain prüfen', 'Check an email address': 'E-Mail-Adresse prüfen',
    // progress
    'Waiting for the agent': 'Warte auf den Agenten', 'Waiting for another chat to finish': 'Warte, bis ein anderer Chat fertig ist',
    'Loading the model and reading the question': 'Lade das Modell und lese die Frage',
    'Think before answering': 'Vor der Antwort nachdenken', 'Model default': 'Vorgabe des Modells',
    'For reasoning models in Ollama. Off answers faster, on can be more accurate. Some models always think.': 'Für denkende Modelle in Ollama. Aus antwortet schneller, An kann genauer sein. Manche Modelle denken immer nach.',
    'Writing the answer': 'Schreibe die Antwort',
    'The model is thinking': 'Das Modell denkt nach',
    'Analyzing the question': 'Analysiere die Frage', 'Model step done ({seconds} s)': 'Modellschritt fertig ({seconds} s)', 'Working on the answer': 'Arbeite an der Antwort',
    'Not certain enough, searching more thoroughly': 'Noch nicht sicher genug, suche gründlicher', 'Using {tool}': 'Verwende {tool}',
    'Stopping after the current step…': 'Stoppe nach dem aktuellen Schritt…', 'Searching the web': 'Suche im Web',
    'Looking it up on Wikipedia': 'Schlage auf Wikipedia nach', 'Searching local documents': 'Durchsuche lokale Dokumente', 'Reading a page': 'Lese eine Seite',
    'Checking the email address': 'Prüfe die E-Mail-Adresse', 'Checking the phone number': 'Prüfe die Telefonnummer', 'Checking the IP address': 'Prüfe die IP-Adresse',
    'Checking the domain': 'Prüfe die Domain', 'Looking for profiles': 'Suche nach Profilen', 'Searching with operators': 'Suche mit Operatoren',
    'Researching the company': 'Recherchiere das Unternehmen',
    // sources and report
    'Sources': 'Quellen', '{n} sources': '{n} Quellen', 'Summarize': 'Zusammenfassen', 'Compare': 'Vergleichen', 'Select source {n}': 'Quelle {n} auswählen',
    'Ask': 'Fragen', 'Source {numbers}': 'Quelle {numbers}', 'Sources {numbers}': 'Quellen {numbers}', 'compare source {first} and {second}': 'vergleiche Quelle {first} und {second}',
    'Ask about the chosen sources, or send to summarize': 'Frage zu den gewählten Quellen, oder leer senden zum Zusammenfassen',
    'Select results to ask about them': 'Wähle Ergebnisse für eine Frage', '{n} selected': '{n} ausgewählt', 'Select all': 'Alle auswählen', 'Select none': 'Keine auswählen',
    'Select exactly two sources to compare them.': 'Wähle zum Vergleichen genau zwei Quellen.',
    'Cited in the answer': 'In der Antwort zitiert', 'Also found': 'Außerdem gefunden', 'Filter results': 'Ergebnisse filtern',
    'Copy link': 'Link kopieren', 'Search only {host}': 'Nur {host} durchsuchen', 'Show latest sources': 'Neueste Quellen zeigen',
    'Show or hide sources': 'Quellen ein- oder ausblenden', 'Hide sources': 'Quellen ausblenden', 'Results of the latest search': 'Ergebnisse der letzten Suche',
    'Only the sources of the latest search can be opened in the chat.': 'Nur die Quellen der letzten Suche lassen sich im Chat verwenden.',
    'Complexity': 'Komplexität', 'Agent': 'Agent', 'Model': 'Modell', 'Confidence': 'Sicherheit', 'Duration': 'Dauer', 'from cache': 'aus dem Cache',
    'Attempts': 'Versuche', 'Search steps': 'Suchschritte', 'Reasoning': 'Begründung', 'Searched for': 'Gesucht nach', 'Fallback': 'Ausweichlösung', 'Escalation': 'Eskalation',
    'A new answer was created with a single search.': 'Eine neue Antwort wurde mit einer einzelnen Suche erstellt.', 'The earlier answer was kept.': 'Die vorherige Antwort wurde behalten.',
    'Low': 'Niedrig', 'Medium': 'Mittel', 'High': 'Hoch', 'OSINT lookup': 'OSINT-Abfrage', 'Source of this chat': 'Quelle dieses Chats', 'Direct': 'Direkt',
    // modes
    'Answer mode': 'Antwortmodus', 'Answer modes': 'Antwortmodi', 'Automatic': 'Automatisch', 'Quick': 'Schnell', 'Web search': 'Websuche', 'Thorough': 'Gründlich', 'Without web': 'Ohne Web',
    'Picks the effort by question': 'Wählt den Aufwand je nach Frage', 'One pass, for simple questions': 'Ein Durchgang, für einfache Fragen', 'One pass with a web search': 'Ein Durchgang mit Websuche',
    'Several linked searches': 'Mehrere verknüpfte Suchen', 'Only the model and this chat': 'Nur das Modell und dieser Chat',
    // research
    'Research': 'Recherche', 'Research and tools': 'Recherche und Werkzeuge', 'Email address': 'E-Mail-Adresse', 'Domain, leaks and mentions': 'Domain, Leaks und Erwähnungen',
    'Phone number': 'Telefonnummer', 'Country, carrier and mentions': 'Land, Anbieter und Erwähnungen', 'IP address': 'IP-Adresse', 'Location, network and reputation': 'Standort, Netz und Reputation',
    'Domain': 'Domain', 'DNS, owner and technology': 'DNS, Inhaber und Technik', 'Username': 'Benutzername', 'Profiles on social platforms': 'Profile auf sozialen Plattformen',
    'Company': 'Unternehmen', 'Website, management and risks': 'Website, Leitung und Risiken', 'Search one website': 'Eine Website durchsuchen', 'What should be found there?': 'Was soll dort gefunden werden?',
    'Only results from this domain': 'Nur Ergebnisse dieser Domain', 'Search a file type': 'Nach Dateityp suchen', 'What should the file be about?': 'Worum soll es in der Datei gehen?', 'PDF, DOCX, XLSX…': 'PDF, DOCX, XLSX…',
    'Word in the address': 'Wort in der Adresse', 'What else should match?': 'Was soll noch passen?', 'The URL contains this word': 'Die URL enthält dieses Wort',
    'Only this chat': 'Nur dieser Chat', 'Ask about what was said so far': 'Frage zum bisherigen Gespräch', 'Answers without a new web search': 'Antwortet ohne neue Websuche',
    'Remember a note': 'Notiz merken', 'What should be remembered?': 'Was soll gemerkt werden?', 'Saved locally, never sent to the model': 'Lokal gespeichert, wird dabei nicht ans Modell gesendet',
    'Terms for OSINT lookups': 'Bedingungen für OSINT-Abfragen',
    'Lookups of people, addresses and companies are only allowed for lawful, legitimate purposes:': 'Abfragen zu Personen, Adressen und Unternehmen sind nur für rechtmäßige, legitime Zwecke erlaubt:',
    'Respect privacy laws (GDPR, CCPA, local regulations).': 'Beachte das Datenschutzrecht (DSGVO, CCPA, örtliche Regeln).', 'No harassment, stalking or intimidation.': 'Keine Belästigung, kein Stalking, keine Einschüchterung.',
    'No identity theft, fraud or unauthorized surveillance.': 'Kein Identitätsdiebstahl, kein Betrug, keine unbefugte Überwachung.', 'Keep to the rate limits and the terms of the sources.': 'Halte die Limits und die Bedingungen der Quellen ein.',
    'Lookups are logged for audit purposes.': 'Abfragen werden zu Prüfzwecken protokolliert.',
    'Typical uses: security research, journalism, due diligence, academic work and authorized legal investigations.': 'Typische Zwecke: Sicherheitsforschung, Journalismus, Due Diligence, wissenschaftliche Arbeit und genehmigte rechtliche Ermittlungen.',
    'An administrator has to accept these terms first.': 'Ein Administrator muss diese Bedingungen zuerst annehmen.',
    // model
    'Switch model': 'Modell wechseln', 'Search models': 'Modelle durchsuchen', 'No API key': 'Kein API-Key', 'Choose a model': 'Modell wählen', 'Models': 'Modelle', 'No model': 'Kein Modell', 'Installed in Ollama': 'In Ollama installiert',
    'All providers and models': 'Alle Anbieter und Modelle', 'Model settings': 'Modell-Einstellungen', 'Free model memory': 'Modellspeicher freigeben', 'Unloads the Ollama model from RAM and VRAM': 'Entlädt das Ollama-Modell aus RAM und VRAM',
    'Model unloaded. The next question loads it again.': 'Modell entladen. Die nächste Frage lädt es wieder.', 'Runs on your own hardware': 'Läuft auf deiner eigenen Hardware', 'Cloud, requests leave this computer': 'Cloud, Anfragen verlassen diesen Rechner',
    'Needs {name} in the .env file on the server.': 'Benötigt {name} in der .env-Datei auf dem Server.', 'No Ollama models installed. Run: ollama pull {model}': 'Keine Ollama-Modelle installiert. Führe aus: ollama pull {model}',
    'OSINT': 'OSINT', 'Code': 'Code', 'Reasoning': 'Denken', 'Images': 'Bilder', 'Fast': 'Schnell', 'All-round': 'Allround', 'Slow here': 'Hier langsam', 'Show only': 'Nur anzeigen',
    'Probably does not fit into the graphics memory. Part of it then runs on the processor, which is much slower.': 'Passt wahrscheinlich nicht in den Grafikspeicher. Ein Teil läuft dann auf dem Prozessor, das ist viel langsamer.',
    'Uncensored: rarely refuses research about people and companies': 'Unzensiert: lehnt Recherchen zu Personen und Firmen selten ab', 'Trained for programming': 'Fürs Programmieren trainiert',
    'Thinks before it answers: better for hard questions, but slower': 'Denkt vor der Antwort nach: besser bei schweren Fragen, aber langsamer', 'The model understands images. CrawlLama only sends it text.': 'Das Modell versteht Bilder. CrawlLama schickt ihm nur Text.',
    'Small model: quick answers, less knowledge': 'Kleines Modell: schnelle Antworten, weniger Wissen', 'For everyday questions and research': 'Für alltägliche Fragen und Recherchen',
    'Other model name': 'Anderer Modellname', 'Switching to {model}': 'Wechsle zu {model}', 'Now using {model}': '{model} ist jetzt aktiv', 'Running answers finish first. This can take a moment.': 'Laufende Antworten werden zuerst beendet. Das kann einen Moment dauern.',
    // settings
    'Applying settings': 'Einstellungen werden übernommen', 'Settings saved': 'Einstellungen gespeichert', 'Saved to config.json. The agent restarts with the new values.': 'Wird in config.json gespeichert. Der Agent startet mit den neuen Werten neu.',
    'This installation only allows changes on the server itself.': 'Diese Installation erlaubt Änderungen nur direkt auf dem Server.', 'Cloud providers read their API key from the .env file on the server.': 'Cloud-Anbieter lesen ihren API-Schlüssel aus der .env-Datei auf dem Server.',
    'Choose from the installed models': 'Aus den installierten Modellen wählen', 'Appearance': 'Darstellung', 'Data': 'Daten', 'About': 'Über', 'Theme': 'Design', 'System': 'System', 'Light': 'Hell', 'Dark': 'Dunkel', 'Day mode': 'Tagmodus', 'Night mode': 'Nachtmodus', 'Switch day and night mode': 'Tag- und Nachtmodus wechseln', 'Language': 'Sprache',
    'Version': 'Version', 'Your role': 'Deine Rolle', 'Provider': 'Anbieter', 'REST API documentation': 'Dokumentation der REST-API', 'admin': 'Administrator', 'user': 'Benutzer', 'read_only': 'Nur lesen',
    'Local documents': 'Lokale Dokumente', 'Cache': 'Cache', 'OSINT': 'OSINT', 'Answer check': 'Antwortprüfung', 'Display': 'Anzeige',
    'Temperature': 'Temperatur', 'Lower is more factual, higher is more varied.': 'Niedriger ist sachlicher, höher ist abwechslungsreicher.', 'Max tokens': 'Maximale Tokens',
    'Context window (tokens)': 'Kontextgröße (Tokens)',
    '0 chooses it by model. If the model does not fit into the graphics memory, a smaller one answers much faster.':
        '0 wählt sie passend zum Modell. Passt das Modell nicht in den Grafikspeicher, antwortet es mit einem kleineren Wert viel schneller.',
    'RTX 3080 or better: 10k-16k, RTX 3060/70: 6k-8k, CPU: 2k-4k': 'Ab RTX 3080: 10k-16k, RTX 3060/70: 6k-8k, CPU: 2k-4k', 'Stream model output': 'Modellausgabe streamen',
    'Search provider': 'Suchanbieter', 'Max results': 'Maximale Ergebnisse', 'Region': 'Region', 'Search local documents': 'Lokale Dokumente durchsuchen', 'Documents per answer': 'Dokumente pro Antwort',
    'Reuse earlier results': 'Frühere Ergebnisse wiederverwenden', 'Keep results for (hours)': 'Ergebnisse behalten (Stunden)', 'Email lookups per hour': 'E-Mail-Abfragen pro Stunde', 'Phone lookups per hour': 'Telefon-Abfragen pro Stunde',
    'Other lookups per hour': 'Andere Abfragen pro Stunde', 'Safe search': 'SafeSearch', 'Clear memory together with a chat': 'Gedächtnis beim Leeren eines Chats mit löschen',
    'Check answers for hallucinations': 'Antworten auf Halluzinationen prüfen', 'On high risk': 'Bei hohem Risiko', 'Hallucination threshold': 'Schwelle für Halluzinationen',
    'Context alignment threshold': 'Schwelle für Kontexttreue', 'Compare facts with Wikipedia': 'Fakten mit Wikipedia abgleichen', 'Show how each answer was made': 'Zeigen, wie jede Antwort entstanden ist',
    'off': 'aus', 'moderate': 'mittel', 'strict': 'streng', 'low': 'niedrig', 'medium': 'mittel', 'high': 'hoch', 'silent': 'ignorieren', 'log': 'nur protokollieren', 'flag_response': 'Antwort markieren', 'block': 'Antwort zurückhalten',
    'Saved search results and answers of all users': 'Gespeicherte Suchergebnisse und Antworten aller Benutzer', 'Saved emails, numbers, domains and notes': 'Gespeicherte E-Mails, Nummern, Domains und Notizen', 'All chats in the sidebar': 'Alle Chats in der Seitenleiste',
    'Everything': 'Alles', 'All chats, cache and memory': 'Alle Chats, Cache und Gedächtnis', 'Loads config.json again and restarts all plugins': 'Lädt config.json neu und startet alle Plugins neu', 'All saved entries as JSON and text': 'Alle gespeicherten Einträge als JSON und Text',
    'Clear cache': 'Cache leeren', 'Clear cache?': 'Cache leeren?', 'Cache cleared': 'Cache geleert', 'Saved search results and answers are deleted. Chats stay.': 'Gespeicherte Suchergebnisse und Antworten werden gelöscht. Chats bleiben erhalten.',
    'Delete all chats': 'Alle Chats löschen', 'Delete all chats?': 'Alle Chats löschen?', 'All chats deleted': 'Alle Chats gelöscht', 'Delete everything': 'Alles löschen', 'Delete everything?': 'Alles löschen?', 'Everything deleted': 'Alles gelöscht',
    'All your chats, the cache and your memory are deleted. This cannot be undone.': 'Alle deine Chats, der Cache und dein Gedächtnis werden gelöscht. Das lässt sich nicht rückgängig machen.',
    'Restart agent': 'Agent neu starten', 'Loads config.json again': 'Lädt config.json neu', 'Restarting the agent': 'Agent wird neu gestartet', 'Agent restarted': 'Agent neu gestartet', 'Restarted, but these plugins failed: {names}': 'Neu gestartet, aber diese Plugins sind fehlgeschlagen: {names}',
    // memory
    'An answer is in progress. Memory opens when it is finished.': 'Gerade läuft eine Antwort. Das Gedächtnis öffnet sich, sobald sie fertig ist.',
    'Memory': 'Gedächtnis', 'View, add and delete entries': 'Einträge ansehen, hinzufügen und löschen', 'Search memory': 'Gedächtnis durchsuchen', 'Kind': 'Art', 'New entry': 'Neuer Eintrag', 'Emails': 'E-Mails', 'Phone numbers': 'Telefonnummern', 'IP addresses': 'IP-Adressen',
    'Usernames': 'Benutzernamen', 'Domains': 'Domains', 'Notes': 'Notizen', 'Email': 'E-Mail', 'Delete all entries?': 'Alle Einträge löschen?', 'Nothing saved yet. Entries you add here can be used in every chat.': 'Noch nichts gespeichert. Einträge, die du hier hinzufügst, stehen in jedem Chat zur Verfügung.',
    'Not saved: the entry already exists or could not be stored': 'Nicht gespeichert: Der Eintrag existiert bereits oder konnte nicht abgelegt werden', 'Export memory': 'Gedächtnis exportieren', 'Memory exported as JSON and text': 'Gedächtnis als JSON und Text exportiert',
    'Clear memory': 'Gedächtnis leeren', 'Clear memory?': 'Gedächtnis leeren?', 'Memory cleared': 'Gedächtnis geleert', 'All saved emails, numbers, domains and notes are deleted. This cannot be undone.': 'Alle gespeicherten E-Mails, Nummern, Domains und Notizen werden gelöscht. Das lässt sich nicht rückgängig machen.',
    // status
    'Status and context usage': 'Status und Kontextnutzung', 'Context usage': 'Kontextnutzung', 'Context used': 'Genutzter Kontext', 'This chat': 'Dieser Chat', 'Open a chat to see how much context it uses.': 'Öffne einen Chat, um seine Kontextnutzung zu sehen.', '{used} of {max} tokens': '{used} von {max} Tokens', '{n} tokens': '{n} Tokens',
    'Conversation': 'Gespräch', 'Search results': 'Suchergebnisse', 'Turns the agent remembers': 'Wechsel, an die sich der Agent erinnert', 'Tools': 'Werkzeuge', '{n} files, {size} MB': '{n} Dateien, {size} MB', 'Memory entries': 'Einträge im Gedächtnis', 'Running for': 'Läuft seit',
    'Not available: {names}': 'Nicht verfügbar: {names}', 'All components are running': 'Alle Komponenten laufen', 'Processor': 'Prozessor', 'RAM': 'RAM', 'Disk': 'Festplatte',
    // documents
    'Documents': 'Dokumente', 'My documents': 'Meine Dokumente', 'Add, list and delete': 'Hinzufügen, auflisten und löschen',
    'What do you want to know from your documents?': 'Was möchtest du aus deinen Dokumenten wissen?', 'Answers only from the local documents': 'Antwortet nur aus den lokalen Dokumenten',
    'No documents yet.': 'Noch keine Dokumente.', '{n} characters': '{n} Zeichen', 'Passages: {n}': 'Abschnitte: {n}', '{text} (in my documents)': '{text} (in meinen Dokumenten)', 'Delete document?': 'Dokument löschen?', 'Document not found': 'Dokument nicht gefunden',
    'Adding {name}': 'Füge {name} hinzu', 'Documents added: {n}': 'Dokumente hinzugefügt: {n}', 'Choose files or drop them here': 'Dateien auswählen oder hier ablegen',
    'Text, PDF and Word (.docx). They stay on this server. The same name replaces the earlier version.': 'Text, PDF und Word (.docx). Sie bleiben auf diesem Server. Derselbe Name ersetzt die frühere Fassung.',
    'This model reads at most {n} tokens at once. Long pages and many sources do not fit.': 'Dieses Modell liest höchstens {n} Tokens auf einmal. Lange Seiten und viele Quellen passen nicht hinein.',
    'Ask about them with + and "My documents", or mention "my documents" in a question. Everyone who uses this installation can do so.': 'Frage danach über + und „Meine Dokumente“, oder schreibe „in meinen Dokumenten“ in deine Frage. Das können alle, die diese Installation verwenden.',
    'Only text, PDF and Word files (.docx) can be added. Save other files as text first.': 'Es gehen nur Text-, PDF- und Word-Dateien (.docx). Speichere andere Dateien vorher als Text.',
    'The file is empty': 'Die Datei ist leer', 'The file is too long. Split it into files of up to 3 MB.': 'Die Datei ist zu lang. Teile sie in Dateien bis 3 MB auf.',
    'Local document search is switched off or not available': 'Die lokale Dokumentsuche ist ausgeschaltet oder nicht verfügbar', 'The document index is full. Delete documents first.': 'Der Dokumentindex ist voll. Lösche zuerst Dokumente.',
    'The document could not be indexed.': 'Das Dokument konnte nicht aufgenommen werden. Beim ersten Dokument wird eine Internetverbindung gebraucht, um das Sprachmodell zu laden.',
    'The document upload is out of sync. Start it again.': 'Der Dokument-Upload ist nicht mehr aktuell. Starte ihn erneut.',
    'The document upload is out of sync. Start it again.': 'Das Hochladen ist durcheinandergeraten. Starte es noch einmal.',
    'Ask about the documents': 'Zu den Dokumenten fragen', 'Passages found: {n}': 'Fundstellen: {n}', 'Only administrators can add documents': 'Nur Administratoren können Dokumente hinzufügen',
    'No relevant documents found.': 'Keine passenden Dokumente gefunden.',
    'Local document search failed. Check the RAG configuration and local index.': 'Die lokale Dokumentsuche ist fehlgeschlagen. Prüfe die RAG-Einstellungen und den lokalen Index.',
    'Local document search failed. The embedding model does not answer. Check that Ollama is running and the model is installed.': 'Die lokale Dokumentsuche ist fehlgeschlagen. Das Embedding-Modell antwortet nicht. Prüfe, ob Ollama läuft und das Modell installiert ist.',
    'Local document search is unavailable. Enable RAG and check the local index.': 'Die lokale Dokumentsuche ist nicht verfügbar. Schalte RAG in den Einstellungen ein und prüfe den lokalen Index.',
    // the llama
    'Animations': 'Animationen', 'Full': 'Voll', 'Subtle': 'Dezent', 'Subtle shows only what reports progress. The setting of your system comes first.': 'Dezent zeigt nur, was den Fortschritt anzeigt. Die Einstellung deines Systems geht vor.',
    'Tips from the llama': 'Tipps vom Lama', 'At most one a visit': 'Höchstens einer pro Besuch', 'No more tips': 'Keine Tipps mehr', 'Show me': 'Zeig es mir', 'Add documents': 'Dokumente hinzufügen', 'Search thoroughly': 'Gründlich suchen',
    'Drop a text file on me and I can answer questions about it.': 'Zieh eine Textdatei auf mich, dann beantworte ich Fragen dazu.', 'Shall I search more thoroughly? I then follow several leads.': 'Soll ich gründlicher suchen? Dann verfolge ich mehrere Spuren.',
    'Ctrl+K finds every action and chat.': 'Strg+K findet jede Aktion und jeden Chat.', 'I am not sure about this. Shall I search more thoroughly?': 'Ich bin mir hier nicht sicher. Soll ich gründlicher suchen?',
    'Continue where you left off': 'Dort weitermachen, wo du warst', 'Pages found': 'Gefundene Seiten', '{n} more': '{n} weitere',
    'The file is larger than 25 MB.': 'Die Datei ist größer als 25 MB.', 'Only PDF and Word files (.docx) can be converted': 'Nur PDF- und Word-Dateien (.docx) lassen sich umwandeln',
    'Reading the file took too long': 'Das Lesen der Datei hat zu lange gedauert', 'The file is protected with a password': 'Die Datei ist mit einem Passwort geschützt',
    'The file is too long. Split it into smaller files.': 'Die Datei ist zu lang. Teile sie in kleinere Dateien auf.', 'The file is damaged or cannot be read': 'Die Datei ist beschädigt oder nicht lesbar',
    'The file contains no text. Scanned pages need text recognition (OCR) first.': 'Die Datei enthält keinen Text. Gescannte Seiten brauchen zuerst eine Texterkennung (OCR).',
    // follow-ups, versions, folders, undo
    'Continue with': 'Weiter mit', 'Search more thoroughly': 'Gründlicher suchen', 'Shorter': 'Kürzer', 'Check {value}': '{value} prüfen', 'Look up {value}': '{value} nachschlagen',
    'Summarize your last answer in three sentences.': 'Fasse deine letzte Antwort in drei Sätzen zusammen.', 'Open page': 'Seite öffnen',
    'Versions of this question': 'Fassungen dieser Frage', 'Earlier version': 'Frühere Fassung', 'Later version': 'Spätere Fassung', 'Steps: {n} · {seconds} s': 'Schritte: {n} · {seconds} s',
    'Move to folder': 'In Ordner verschieben', 'New folder…': 'Neuer Ordner…', 'New folder': 'Neuer Ordner', 'Name': 'Name', 'Remove from folder': 'Aus dem Ordner nehmen', 'More': 'Mehr',
    'Undo': 'Rückgängig', 'Chat deleted: {title}': 'Chat gelöscht: {title}', 'Stop the answer before you delete the chat': 'Stoppe die Antwort, bevor du den Chat löschst',
    'Yes': 'Ja', 'No': 'Nein', 'Text size': 'Schriftgröße', 'Small': 'Klein', 'Normal': 'Normal', 'Large': 'Groß', 'Wide': 'Breit',
    'Width of the conversation': 'Breite des Gesprächs', 'Wide leaves more room for tables': 'Breit lässt Tabellen mehr Platz',
    'Stay signed in for 30 days': '30 Tage angemeldet bleiben', 'Only on your own device. An encrypted cookie keeps the key.': 'Nur auf deinem eigenen Gerät. Ein verschlüsseltes Cookie bewahrt den Schlüssel auf.',
    // plugins
    'Plugins': 'Plugins', 'Plugin command': 'Plugin-Befehl', 'A plugin can only be loaded if config.json lists it with its checksum.': 'Ein Plugin lässt sich nur laden, wenn es mit seiner Prüfsumme in config.json steht.', 'No plugins found': 'Keine Plugins gefunden', 'Loaded': 'Geladen', 'Not loaded': 'Nicht geladen', 'Load': 'Laden',
    'Reload': 'Neu laden', 'Unload': 'Entladen', 'Arguments': 'Argumente', 'Arguments, separated by spaces': 'Argumente, durch Leerzeichen getrennt', 'Run': 'Ausführen', 'Running…': 'Läuft…', 'Done, no output': 'Fertig, keine Ausgabe',
    // help
    'Keyboard': 'Tastatur', 'New line': 'Neue Zeile', 'Edit the last question (empty message box)': 'Letzte Frage bearbeiten (bei leerem Nachrichtenfeld)', 'Stop the answer': 'Antwort stoppen',
    'Everything is available from the menus. Ctrl+K opens a search over all actions and chats. Typing / in the message box shows the same commands as the command line.': 'Alles ist über die Menüs erreichbar. Strg+K öffnet eine Suche über alle Aktionen und Chats. Wenn du / ins Nachrichtenfeld tippst, erscheinen dieselben Befehle wie auf der Kommandozeile.',
    'Rates the question and picks the matching effort. Tries harder when the first answer is uncertain.': 'Bewertet die Frage und wählt den passenden Aufwand. Sucht gründlicher, wenn die erste Antwort unsicher ist.', 'One pass, for simple questions.': 'Ein Durchgang, für einfache Fragen.', 'One pass with a web search.': 'Ein Durchgang mit Websuche.',
    'Several linked searches, for comparisons and complex questions.': 'Mehrere verknüpfte Suchen, für Vergleiche und komplexe Fragen.', 'Only the model and this chat. Nothing is searched.': 'Nur das Modell und dieser Chat. Es wird nichts gesucht.', 'Open with + next to the message box.': 'Öffne sie mit + im Nachrichtenfeld.',
    'The panel on the right lists the results of a search. Select some of them to ask a question about these pages, to summarize them or to compare two. Typing "sources 1, 3: your question", "source 2" or "compare source 1 and 2" does the same.': 'Die Leiste rechts zeigt die Ergebnisse einer Suche. Wähle einige davon aus, um eine Frage zu diesen Seiten zu stellen, sie zusammenzufassen oder zwei zu vergleichen. „Quellen 1, 3: deine Frage“, „Quelle 2“ oder „vergleiche Quelle 1 und 2“ einzutippen bewirkt dasselbe.',
};

let current = detect();

function detect() {
    const saved = storage.get('language');
    if (saved === 'de' || saved === 'en') return saved;
    return globalThis.navigator?.language?.toLowerCase().startsWith('de') ? 'de' : 'en';
}

export const language = () => current;

export function setLanguage(value) {
    current = value;
    storage.set('language', value);
    document.documentElement.lang = value;
}

/** Translate *text* and fill in {placeholders}. */
export function t(text, values = {}) {
    const template = current === 'de' && Object.hasOwn(DE, text) ? DE[text] : text;
    return template.replace(/\{(\w+)\}/g, (match, key) => key in values ? String(values[key]) : match);
}

export const formatNumber = value => Number(value).toLocaleString(current);

if (globalThis.document) document.documentElement.lang = current;
