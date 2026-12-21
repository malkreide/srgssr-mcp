> 🇨🇭 **Teil des [Swiss Public Data MCP Portfolios](https://github.com/malkreide)**

# 📺 srgssr-mcp

![Version](https://img.shields.io/badge/version-2.2.0-blue)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)
[![Python 3.11+](https://img.shields.io/badge/python-3.11+-blue.svg)](https://www.python.org/downloads/)
[![MCP](https://img.shields.io/badge/MCP-Model%20Context%20Protocol-purple)](https://modelcontextprotocol.io/)
[![CI](https://github.com/malkreide/srgssr-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/malkreide/srgssr-mcp/actions)
[![Datenquelle](https://img.shields.io/badge/Daten-SRG%20SSR%20Public%20API-red)](https://developer.srgssr.ch)

> MCP-Server, der KI-Modelle mit den öffentlichen APIs der SRG SSR verbindet – Wetter, TV-/Radio-Metadaten, Programmguide und Schweizer Abstimmungen/Wahlen seit 1900 (SRF, RTS, RSI, RTR, SWI).

[🇬🇧 English Version](README.md)

<p align="center">
  <img src="assets/demo.svg" alt="Demo: Claude stellt eine Frage → srgssr-mcp Tool Call → fundierte Antwort aus der SRG SSR Polis API" width="760">
</p>

---

## Übersicht

**srgssr-mcp** gibt KI-Assistenten wie Claude direkten Zugriff auf die öffentlichen APIs der SRG SSR – dem Schweizer öffentlich-rechtlichen Medienunternehmen. Wetterprognosen, TV- und Radio-Metadaten, elektronische Programmguides und historische Demokratie-Daten (Abstimmungen und Wahlen seit 1900) sind über eine einzige standardisierte MCP-Schnittstelle zugänglich.

Der Server deckt fünf thematische Cluster ab: SRF Wetter, Video, Audio, EPG und Polis (Schweizer Demokratie). Jeder Cluster entspricht einer Gruppe zweckgerichteter Tools, die Rohdaten der SRG SSR APIs in saubere JSON-Antworten übersetzen.

**Anker-Demo-Abfrage:** *«Was waren die Abstimmungsresultate zur Volksinitiative X im Kanton Zürich?»* – beantwortet mit historischen Echtzeit-Daten aus dem Polis-System, nicht mit einer Halluzination.

---

## Funktionen

- 🌦️ **Wetter** – Standortsuche, aktuelle Bedingungen, 24h-Stundenprognose, 7-Tages-Prognose (SRF Meteo)
- 📺 **Video** – TV-Sendungslisten, neueste Episoden, Live-TV-Kanäle aller Unternehmenseinheiten
- 🎙️ **Audio** – Radiosendungslisten, Audio-Episoden, Live-Radiostationen
- 📅 **EPG** – Tagesprogramm für jeden TV- oder Radiokanal
- 🗳️ **Polis** – Volksabstimmungen und Wahlen seit 1900, nationale und kantonale Resultate
- 🏢 **Multi-Unit** – SRF (DE), RTS (FR), RSI (IT), RTR (RM), SWI (mehrsprachig)
- 🔐 **OAuth2** – automatisches Token-Management mit Client Credentials Flow
- ☁️ **Dual Transport** – stdio für Claude Desktop, Streamable HTTP/SSE für Cloud-Deployment

---

## Voraussetzungen

- Python 3.11+
- **API-Schlüssel** von [developer.srgssr.ch](https://developer.srgssr.ch) (kostenlose Registrierung):
  1. Konto erstellen und anmelden
  2. Unter «My Apps» eine neue Applikation anlegen
  3. Produkt **SRG SSR PUBLIC API V2** hinzufügen
  4. **Consumer Key** und **Consumer Secret** notieren

> ⚠️ **Nutzungsbedingungen:** Die SRG SSR APIs sind für nicht-kommerzielle Nutzung freigegeben. Bei kommerzieller Nutzung direkt anfragen: [api@srgssr.ch](mailto:api@srgssr.ch)

---

## Installation

```bash
# Repository klonen
git clone https://github.com/malkreide/srgssr-mcp.git
cd srgssr-mcp

# Installieren
pip install -e .
```

Oder mit `uvx` (ohne dauerhafte Installation):

```bash
uvx srgssr-mcp
```

Oder via pip:

```bash
pip install srgssr-mcp
```

---

## Schnellstart

```bash
# Zugangsdaten setzen
export SRGSSR_CONSUMER_KEY="dein-consumer-key"
export SRGSSR_CONSUMER_SECRET="dein-consumer-secret"

# Server starten (stdio-Modus für Claude Desktop)
srgssr-mcp
```

Sofort in Claude Desktop ausprobieren:

> *«Wie wird das Wetter morgen in Zürich?»*
> *«Was läuft heute Abend auf SRF 1?»*
> *«Welche Volksabstimmungen gab es im Kanton Bern zwischen 2010 und 2020?»*

---

## Konfiguration

### Claude Desktop

**Minimal (empfohlen):**

```json
{
  "mcpServers": {
    "srgssr": {
      "command": "uvx",
      "args": ["srgssr-mcp"],
      "env": {
        "SRGSSR_CONSUMER_KEY": "dein-consumer-key",
        "SRGSSR_CONSUMER_SECRET": "dein-consumer-secret"
      }
    }
  }
}
```

**Pfad zur Konfigurationsdatei:**
- macOS: `~/Library/Application Support/Claude/claude_desktop_config.json`
- Windows: `%APPDATA%\Claude\claude_desktop_config.json`

Nach dem Speichern Claude Desktop vollständig neu starten.

### Andere MCP-Clients

Kompatibel mit Cursor, Windsurf, VS Code + Continue, LibreChat, Cline sowie selbst gehosteten Modellen via `mcp-proxy`. Gleiche Umgebungsvariablen setzen.

### Cloud-Deployment (SSE für Browser-Zugriff)

Für den Einsatz via **claude.ai im Browser** (z. B. auf verwalteten Arbeitsplätzen ohne lokale Software-Installation):

```bash
SRGSSR_CONSUMER_KEY=... SRGSSR_CONSUMER_SECRET=... \
  python -m srgssr_mcp.server --transport streamable_http --port 8000
```

> 💡 *«stdio für den Entwickler-Laptop, SSE für den Browser.»*

---

## MCP-Primitive

Dieser Server nutzt alle drei orthogonalen MCP-Primitive:

| Primitiv | Mentales Modell | Im Server vorhanden |
|---|---|---|
| **Tools** (Verben) | Ausführbare Funktionen / parametrisierte Abfragen | 15 Tools — Suche, Listen, Fetch, Aggregation |
| **Resources** (Substantive) | Passive, cache-freundliche Daten hinter URIs | EPG-Einträge und immutable Abstimmungsresultate |
| **Prompts** (Kochrezepte) | Wiederverwendbare Workflow-Templates | Abstimmungsanalyse & Tagesbriefing |

Tools decken parametrisierte Abfragen ab (Jahres-Ranges, Freitext, Paginierung), bei denen jeder Aufruf andere Resultate liefern kann. Resources exponieren stabile Datenpunkte, die clientseitig gecacht werden können: einen veröffentlichten EPG-Eintrag für einen Kanal/Tag oder das endgültige Resultat einer abgeschlossenen Schweizer Volksabstimmung. Prompts standardisieren wiederkehrende mehrstufige Analysen, damit User sie nicht jedes Mal neu formulieren müssen.

### Resources

| URI-Template | Beschreibung |
|---|---|
| `epg://{bu}/{channel_id}/{date}` | Tagesprogramm eines TV- oder Radiosenders (SRF, RTS, RSI) — z.B. `epg://srf/srf-1/2026-04-30` |
| `votation://{votation_id}` | Detailresultat einer abgeschlossenen Schweizer Volksabstimmung — z.B. `votation://v1` |

**EPG-Sender-IDs** — mit Bindestrich, und nicht identisch mit den Livestream-IDs:

| Unternehmenseinheit | TV | Radio |
|---|---|---|
| SRF | `srf-1`, `srf-2`, `srf-info` | `srf-1`, `srf-2`, `srf-2-kultur`, `srf-3`, `srf-4`, `srf-musikwelle`, `srf-virus` |
| RTS | `rts-1`, `rts-2`, `rts-info` | `LA1ERE`, `ESPACE2`, `COULEUR3`, `OPTION_MUSIQUE` |
| RSI | `la-1`, `la-2` | `rete-uno`, `rete-due`, `rete-tre` |


### Prompts

| Name | Argumente | Zweck |
|---|---|---|
| `analyse_abstimmungsverhalten` | `votation_id`, `focus` (`stadt_land` / `sprachregionen` / `kantone`) | Strukturierte Analyse einer Schweizer Volksabstimmung |
| `tagesbriefing_kanton` | `location`, `channel_id`, `business_unit`, `date` | Tagesbriefing mit Wetter und Programm |

---

## Verfügbare Tools

### Tool-Namenskonvention

Dieser Server verwendet **`snake_case`** für Tool-Namen und folgt damit den Konventionen des Python-Ökosystems. Die MCP-Best-Practice bevorzugt zwar `camelCase` für optimale LLM-Tokenisierung, doch `snake_case` ist weiterhin akzeptabel und hält die Tool-Namen konsistent mit den zugrunde liegenden Python-Funktions-Bezeichnern.

Alle Tools folgen dem Schema `srgssr_<domain>_<action>` mit dem Namespace-Präfix `srgssr_` und einem semantisch aussagekräftigen `<domain>_<action>`-Suffix (z. B. `srgssr_weather_current`, `srgssr_polis_get_votations`).

### 🌦️ SRF Wetter (4 Tools)

| Tool | Beschreibung | Datenquelle |
|---|---|---|
| `srgssr_weather_search_location` | Standort nach Name oder PLZ suchen, `geolocationId` ermitteln | SRF Meteo |
| `srgssr_weather_current` | Aktuelles Wetter für einen Schweizer Standort | SRF Meteo |
| `srgssr_weather_forecast_24h` | Stündliche 24-Stunden-Prognose | SRF Meteo |
| `srgssr_weather_forecast_7day` | Tägliche 7-Tages-Prognose | SRF Meteo |

### 📺 Video (3 Tools)

| Tool | Beschreibung | Datenquelle |
|---|---|---|
| `srgssr_video_get_shows` | TV-Sendungen einer Unternehmenseinheit auflisten (`character_filter` a–z/# wählt einen Anfangsbuchstaben; weglassen fragt alle 27 ab) | SRG SSR IL |
| `srgssr_video_get_episodes` | Neueste Episoden einer Sendung abrufen | SRG SSR IL |
| `srgssr_video_get_livestreams` | Live-TV-Kanäle auflisten | SRG SSR IL |

### 🎙️ Audio (3 Tools)

| Tool | Beschreibung | Datenquelle |
|---|---|---|
| `srgssr_audio_get_shows` | Radiosendungen eines Radiokanals auflisten (`channel_id` ist Pflicht — die v2-API kennt keine Liste pro Unternehmenseinheit) | SRG SSR IL |
| `srgssr_audio_get_episodes` | Audio-Episoden einer Sendung abrufen | SRG SSR IL |
| `srgssr_audio_get_livestreams` | Live-Radiostationen auflisten | SRG SSR IL |

### 📅 EPG – Electronic Program Guide (1 Tool)

| Tool | Beschreibung | Datenquelle |
|---|---|---|
| `srgssr_epg_get_programs` | Tagesprogramm für einen TV- oder Radiosender abrufen | SRG SSR IL |

### 🗳️ Polis – Schweizer Demokratie (3 Tools)

| Tool | Beschreibung | Datenquelle |
|---|---|---|
| `srgssr_polis_get_votations` | Volksabstimmungen seit 1900 (national oder kantonal) | Polis API |
| `srgssr_polis_get_votation_results` | Detaillierte Resultate einer Abstimmung | Polis API |
| `srgssr_polis_get_elections` | Wahlergebnisse seit 1900 | Polis API |

### Unterstützte Unternehmenseinheiten

| Kürzel | Einheit | Sprache |
|---|---|---|
| `srf` | SRF (Schweizer Radio und Fernsehen) | Deutsch |
| `rts` | RTS (Radio Télévision Suisse) | Französisch |
| `rsi` | RSI (Radiotelevisione svizzera) | Italienisch |
| `rtr` | RTR (Radiotelevisiun Svizra Rumantscha) | Rätoromanisch |
| `swi` | SWI swissinfo.ch | Mehrsprachig |

### Beispiel-Abfragen

| Abfrage | Tool |
|---|---|
| *«Wetter in Zürich morgen?»* | `srgssr_weather_forecast_24h` |
| *«Was läuft heute auf SRF 1?»* | `srgssr_epg_get_programs` |
| *«Neueste Tagesschau-Episoden?»* | `srgssr_video_get_episodes` |
| *«Volksabstimmungen im Kanton Bern 2010–2020?»* | `srgssr_polis_get_votations` |
| *«Kantonale Resultate zur Maskeninitiative?»* | `srgssr_polis_get_votation_results` |
| *«Alle aktuellen RTS-Radiosendungen?»* | `srgssr_audio_get_livestreams` → `srgssr_audio_get_shows` |

→ [Weitere Anwendungsbeispiele nach Zielgruppe](EXAMPLES.md) →

---

## Architektur

```
┌─────────────┐
│ Claude / LLM│
└──────┬──────┘
       │ MCP (stdio)
┌──────▼───────────────────┐
│ srgssr-mcp Server        │
│  ├─ Wetter-Tools (4)     │
│  ├─ EPG-Tools (1)        │
│  ├─ Polis-Tools (3)      │
│  ├─ Video-Tools (3)      │
│  └─ Audio-Tools (3)      │
└──────┬───────────────────┘
       │ HTTPS (OAuth2)
┌──────▼──────────────┐
│ SRG SSR Public APIs │
│  developer.srgssr.ch│
└─────────────────────┘
```

### Datenquellen

| Quelle | Daten | Zugang |
|---|---|---|
| [developer.srgssr.ch](https://developer.srgssr.ch) | SRG SSR PUBLIC API V2 (Wetter, A/V, EPG, Polis) | OAuth2 (kostenlose Registrierung) |

**Quellenangabe:** Die SRG SSR APIs unterliegen den [Nutzungsbedingungen der SRG SSR](https://developer.srgssr.ch).

---

## Entwicklungsphase

Dieser Server befindet sich in **Phase 1: Read-only-Wrapper**.

Der Server exponiert ausschliesslich `GET`-Operationen gegen die öffentlichen SRG SSR APIs. Es gibt **keine Write-, Mutate- oder Delete-Capabilities** by Design — siehe [Sicherheit & Limits](#-sicherheit--limits) für die Threat-Model-Implikationen.

### Abschlusskriterien Phase 1

- [x] 14 Read-only-Tools in fünf thematischen Clustern (Wetter, Video, Audio, EPG, Polis)
- [x] OAuth2 Client Credentials Authentifizierung mit Token-Caching
- [x] Bilinguale Dokumentation (DE/EN)
- [x] Test-Suite (Unit + Live) — siehe [OPS-001](audits/2026-04-30-srgssr-mcp/findings/OPS-001-test-strategy.md)
- [x] Structured Logging — siehe [OBS-003](#logging) und CHANGELOG
- [ ] Production-ready Error-Handling (uniformes Retry/Backoff, typisierte Error-Envelopes)

### Künftige Phasen

- **Phase 2 (Write):** **Nicht geplant.** Die SRG SSR Public APIs sind per Vertrag read-only; es existiert keine Upstream-Surface, gegen die geschrieben werden könnte.
- **Phase 3 (Multi-Agent):** **Evaluation aufgeschoben.** Wird neu bewertet, sobald User-Feedback konkrete Multi-Agent-Workflows nahelegt, die dieser Server orchestrieren soll (z. B. Cross-Server-Aggregation mit `swiss-statistics-mcp` oder `swiss-transport-mcp`).

---

## MCP Protocol Version

`mcp` 2.x bedient **zwei Protokoll-Ären** über denselben Server; die erste
Anfrage einer Verbindung entscheidet, welche gilt:

| Ära | Revision | Wer sie erreicht |
|---|---|---|
| `initialize`-Handshake | `2024-11-05` … **`2025-11-25`** | Was heutige Clients sprechen. Der Server antwortet mit der angefragten Revision — oder mit der Obergrenze `2025-11-25`, wenn die Anfrage etwas Neueres verlangt. |
| Pro-Request-Envelope | **`2026-07-28`** | Eine Anfrage mit dem `2026-07-28`-`_meta`-Envelope öffnet eine moderne Verbindung. |

Die Konstante `PROTOCOL_VERSION` in [`src/srgssr_mcp/_app.py`](src/srgssr_mcp/_app.py)
benennt die **moderne** Ära. Sie wird beim Import gegen die
`SUPPORTED_PROTOCOL_VERSIONS` des installierten SDK validiert — diese Liste ist
allerdings rückwärtskompatibel und enthält noch `2024-11-05`. Die
Mitgliedschaftsprüfung fängt damit den Wegfall einer Revision ab, nie eine
Drift. Das tut [`tests/test_protocol_version.py`](tests/test_protocol_version.py),
und zwar für beide Ären. `fastmcp` ist hier nicht beteiligt: es steht in keiner
Abhängigkeit dieses Servers. Spec-Bumps werden in [CHANGELOG.md](CHANGELOG.md)
unter dem jeweiligen Release dokumentiert.

### Was der Server wirklich auf den Draht legt

Die Tabelle oben war eine Behauptung, gehalten gegen SDK-Konstanten.
[`tests/test_spec_2026_07_28.py`](tests/test_spec_2026_07_28.py) schickt jetzt
echte Anfragen durch `MCPServer.streamable_http_app()` über
`httpx.ASGITransport` und prüft die Antworten — in beiden Ären. Was diese
Messung festhält:

| Eigenschaft | Am Draht |
|---|---|
| Moderner Einstieg | `server/discover`, kein `initialize`, keine `Mcp-Session-Id`; `supportedVersions: ["2026-07-28"]` |
| Handshake-Obergrenze | Ein Client, der per `initialize` nach `2026-07-28` fragt, bekommt `2025-11-25` zurück — gemessen, nicht geschlossen |
| Server-Identität | `io.modelcontextprotocol/serverInfo` hängt am `_meta` **jedes** modernen Resultats und trägt die Version des installierten Pakets |
| Frischehinweis (SEP-2549) | `ttlMs: 300000`, `cacheScope: public` auf `server/discover` und den vier auflistenden Methoden |
| Anzeigenamen der Werkzeuge | `title` nach `BaseMetadata`, gespiegelt in `annotations.title` für Clients der Handshake-Ära, die nur dort lesen |
| Bei `2026-07-28` zurückgezogen | `ping`, `logging/setLevel`, `resources/subscribe`, `resources/unsubscribe` und `tasks/*` antworten mit `-32601` |
| Logging-Capability | Nicht deklariert und nicht benutzt: SEP-2577 setzt sie mit `2026-07-28` ab, und die Zustellung ist dort ein Opt-in pro Anfrage, das kein Server unterstellen darf. Tool-Aktivität geht an structlog auf stderr — siehe [`src/srgssr_mcp/tools/__init__.py`](src/srgssr_mcp/tools/__init__.py) |

Die Messung hat sich im ersten Lauf bezahlt, bei 425 grünen Tests und 96 %
Coverage: `serverInfo.version` war der Leerstring, jedes `tools/call` kam mit
`isError` zurück (die Aufrufform `ctx.info(msg, **kwargs)` aus FastMCP 1.x, die
`mcp` 2.x ablehnt), und acht Werkzeuge verweigerten den Enum-String, den ihr
eigenes veröffentlichtes `inputSchema` ausweist (`ConfigDict(strict=True)`
verlangt eine Enum-*Instanz*, und die kann keine JSON-Nutzlast tragen). Von
innen war davon nichts zu sehen — genau das ist das Argument dafür, die
Drahtform zu prüfen.

### Update-Policy

- SDK-Dependency-Updates kommen via Dependabot (`.github/dependabot.yml`, monatlich, gruppiert unter dem Label `mcp-sdk`) und müssen die komplette Testsuite passieren, bevor sie gemerged werden.
- Spec-Bumps werden auf einem Feature-Branch gegen das passende MCP-SDK-Release evaluiert; die [offizielle MCP-Changelog](https://modelcontextprotocol.io/specification/draft/changelog) ist Quelle der Wahrheit für Breaking Changes.
- Jeder Spec-Version-Bump landet im `CHANGELOG.md` und löst — falls sich der nach aussen sichtbare Wire-Contract ändert — einen Minor- oder Major-Release gemäss [Semantic Versioning](https://semver.org/) aus.

---

## Projektstruktur

```
srgssr-mcp/
├── src/srgssr_mcp/
│   ├── __init__.py          # Paket
│   └── server.py            # MCPServer: 15 Tools, OAuth2-Client
├── .github/
│   └── workflows/
│       └── ci.yml           # GitHub Actions CI (Python 3.11–3.13)
├── pyproject.toml           # Build-Konfiguration (hatchling)
├── CHANGELOG.md
├── CONTRIBUTING.md          # Englisch
├── CONTRIBUTING.de.md       # Deutsch
├── SECURITY.md              # Sicherheitsrichtlinie (Englisch)
├── SECURITY.de.md           # Sicherheitsrichtlinie (Deutsch)
├── LICENSE                  # MIT
├── README.md                # Englische Hauptversion
└── README.de.md             # Diese Datei (Deutsch)
```

---

## 🛡️ Sicherheit & Limits

| Aspekt | Details |
|--------|---------|
| **Zugriff** | Nur lesend — der Server liest ausschliesslich aus SRG SSR APIs und kann keine Inhalte posten, ändern oder löschen |
| **Personendaten** | Keine Personendaten — alle Endpoints liefern öffentliche Sendungs-Metadaten, Wetterdaten sowie historische Abstimmungs- und Wahlresultate |
| **Rate Limits** | Abhängig von der Stufe deiner OAuth2-Applikation auf [developer.srgssr.ch](https://developer.srgssr.ch); der Server ergänzt sinnvolle Pro-Query-Caps (z.B. max. 100 Episoden, 50 Sendungen pro Listen-Call) |
| **Timeout** | 30 Sekunden pro Upstream-API-Call |
| **Authentifizierung** | OAuth2 Client Credentials (kostenlose Registrierung); Secrets bleiben lokal, werden nicht geloggt |
| **Lizenz & Nutzung** | Die SRG SSR APIs sind für **nicht-kommerzielle Nutzung** vorgesehen; kommerzielle Nutzung erfordert schriftliche Genehmigung via [api@srgssr.ch](mailto:api@srgssr.ch) |
| **Nutzungsbedingungen** | Es gelten die [SRG SSR Developer Terms of Use](https://developer.srgssr.ch) — Nutzende bleiben für Quellenangabe und Compliance verantwortlich |

---

## Bekannte Limits

- **Rate Limits:** SRG SSR APIs haben Rate-Limits — Details bei [developer.srgssr.ch](https://developer.srgssr.ch) je nach Stufe der OAuth2-Applikation
- **Data Freshness:** EPG-Daten sind bis zu 6 Stunden verzögert
- **Historical Data:** Polis-Daten reichen bis 1900, ältere Daten nicht verfügbar
- **Geo-Restriction:** Einige Streaming-APIs nur in der Schweiz verfügbar
- **API-Keys erforderlich:** SRG SSR APIs erfordern kostenlose OAuth2-Zugangsdaten von [developer.srgssr.ch](https://developer.srgssr.ch)
- **Nicht-kommerzielle Nutzung:** Die SRG SSR API-Bedingungen beschränken die kommerzielle Nutzung ohne explizite Genehmigung von [api@srgssr.ch](mailto:api@srgssr.ch)
- **Wetterdaten:** SRF Meteo deckt nur die Schweiz ab

---

## Beitragen

Siehe [CONTRIBUTING.md](CONTRIBUTING.md) (Englisch) · [CONTRIBUTING.de.md](CONTRIBUTING.de.md) (Deutsch)

---

## Sicherheit

Den vollständigen Sicherheitsstatus, den Meldeprozess für Schwachstellen sowie
das Register akzeptierter Restrisiken findest du in [SECURITY.de.md](SECURITY.de.md) (Deutsch) · [SECURITY.md](SECURITY.md) (Englisch).
Die zentrale Egress-Kontrolle ist unten zusammengefasst.

### Egress-Allowlist

Der Server implementiert eine **Code-Layer-Egress-Allowlist** (SEC-021, kombiniert mit SEC-004 SSRF-Defense), um unbeabsichtigte externe Requests zu verhindern. Jeder ausgehende HTTP-Request wird vor der Ausführung durch `_validate_url_safe()` in [`src/srgssr_mcp/_http.py`](src/srgssr_mcp/_http.py) geprüft.

**Drei Kontrollen pro Request:**

1. **HTTPS-only** — `http://`, `file://`, `ftp://` und andere Nicht-HTTPS-Schemata werden abgewiesen.
2. **Host-Allowlist** — der URL-Hostname muss exakt `ALLOWED_HOSTS = {"api.srgssr.ch"}` entsprechen (Exact-Match — Subdomain-Tricks wie `api.srgssr.ch.attacker.example` werden geblockt). Ein Host deckt alles ab: den OAuth2-Token-Endpunkt und sämtliche Daten-Endpunkte.
3. **IP-Blocklist** — jede aufgelöste IP des Hostnamens wird gegen private, Loopback-, Link-Local- (inkl. `169.254.169.254` Cloud-Metadata), CGNAT-, Multicast- und Reserved-Ranges (IPv4 + IPv6) geprüft. Jeder einzelne Treffer bricht den Request ab — Defense-in-Depth gegen DNS-Rebinding, mit einer Lücke: Die Verbindung löst den Namen erneut auf, und eine bestandene Prüfung gilt fünf Minuten (gemessen in [docs/network-egress.md](docs/network-egress.md#dns-rebinding-sec-005); ein akzeptiertes Restrisiko, siehe [SECURITY.de.md](SECURITY.de.md#sec-005--dns-rebinding-fenster-zwischen-prüfung-und-verbindung)). **Nur ohne Proxy:** Schickt der HTTP-Client des Servers die Anfrage über `HTTPS_PROXY` (und nimmt `NO_PROXY` den Host nicht aus), löst der Proxy den Namen mit seinem eigenen Resolver auf, keine lokale Auflösung ist an der Verbindung beteiligt, und die Prüfung entfällt; die Adressprüfung ist dann Sache des Proxys (siehe [docs/network-egress.md](docs/network-egress.md#dns-rebinding-sec-005)). Das Log hält das einmal pro Client fest (`ssrf_ip_check_left_to_proxy`). Schema und Allowlist gelten in beiden Fällen.

Verstösse werden als `ValueError` propagiert und durch `_handle_error` zu `Konfigurationsfehler: …` gemappt. Bei Schema und Allowlist folgt der Text der Prüfung selbst; er enthält nur Schema und Host der URL sowie die Allowlist oben. Bei der IP-Blocklist erhält das Modell stattdessen eine feste Meldung: Aufgelöste Adresse und gesperrter Bereich stehen nur im Log (`ssrf_blocked_address`). Ein Host, der sich gar nicht auflösen lässt, ist kein Verstoss, sondern ein Netzwerkfehler: Er löst `NameResolutionError` aus, das Modell erhält eine feste Meldung («… von hier aus nicht erreichbar (Namensauflösung fehlgeschlagen) …»), und der Text des Resolvers steht nur im Log (`dns_resolution_failed`). Beides wird nicht wiederholt; die Begründung steht im Docstring von `_request_with_retry`. Scheitert die Auflösung erst später in httpx (DNS-Pin-Cache warm, neue Verbindung), erhält das Modell dieselbe Meldung; eine abgewiesene oder abgebrochene Verbindung («(Verbindungsaufbau fehlgeschlagen)») und ein gescheiterter TLS-Aufbau («(TLS-Aufbau fehlgeschlagen)») haben je eine eigene feste Meldung. Der Socket- bzw. SSL-Text steht nur im Log (`upstream_connect_failed`). Diese Fehler kommen aus httpx als `ConnectError` und werden wie jeder Netzwerkfehler wiederholt, ausser einem gescheiterten TLS-Aufbau: Er antwortet auf jeden Versuch gleich und geht nur einmal hinaus. Der Client folgt `HTTPS_PROXY`. Baut ein Proxy den Tunnel nicht auf, nennt die Meldung seinen Status («(Proxy-Antwort 407)»), nie seinen eigenen Text, der nur im Log steht (`upstream_proxy_failed`); ein 4xx ausser 429 vom Proxy wird nicht wiederholt, ein 5xx schon. Ist der Proxy selbst nicht erreichbar — sein Name löst sich nicht auf, auf seinem Port antwortet niemand, oder es gibt keine Route zu ihm —, erhält das Modell «(Proxy nicht erreichbar)» statt einer Meldung, die SRG SSR nennt, und es wird wiederholt wie bei jeder Verbindung, die nicht zustande kam. Ob eine Anfrage über einen Proxy lief, entscheidet der Client nach `HTTPS_PROXY` und `NO_PROXY`; das Log hält den Weg fest (`via_proxy` in `upstream_connect_failed`). Steht die Verbindung und kommt dann keine vollständige Antwort — die Gegenseite legt mitten im Austausch auf —, erhält das Modell «(Antwort unvollständig)» ohne Socket- oder Protokolltext (Log: `upstream_response_incomplete`). Dasselbe Auflegen meldet httpx je nach Art des Verbindungsabbaus als `RemoteProtocolError` oder `ReadError`; beide werden abgebildet und beide wiederholt. Auch ein Auflegen, während die Anfrage noch hinausgeht, kommt als `ReadError` an: httpcore verschluckt das gescheiterte Schreiben und liest weiter, ein `httpx.WriteError` erreicht den Server deshalb nicht. Kommt etwas an, das h11 nicht als HTTP lesen kann (Müll, ein HTTP/2-Frame, eine kaputte Kopfzeile), erhält das Modell «(Antwort kein HTTP)», der Text von h11 steht nur im Log (`upstream_response_not_http`), und es wird nicht wiederholt: Beim nächsten Versuch sieht es voraussichtlich gleich aus.

**Neue SRG SSR Domain hinzufügen:**

1. `ALLOWED_HOSTS` in [`src/srgssr_mcp/_http.py`](src/srgssr_mcp/_http.py) aktualisieren.
2. Begründung im PR und in `CHANGELOG.md` dokumentieren.
3. Positiven Test in `tests/test_unit.py` ergänzen (Vorbild: `test_validate_url_safe_accepts_public_srgssr_host`).

**Network-Layer-Egress (für zukünftige SSE/HTTP-Deployments):** siehe [`docs/network-egress.md`](docs/network-egress.md). Für den aktuellen `stdio`-Transport sind Netzwerk-Layer-Kontrollen nicht anwendbar — der Prozess läuft im User-Kontext des MCP-Clients.

---

## Logging

Der Server verwendet **strukturiertes Logging** (OBS-003) mit [`structlog`](https://www.structlog.org/) und JSON-Ausgabe auf **stderr** — `stdout` bleibt frei für den JSON-RPC-Verkehr des stdio-Transports.

**Format:**
- JSON-codierte Events, eine Zeile pro Eintrag
- ISO-8601-UTC-`timestamp` auf jedem Record
- RFC-5424-Severity-Stufen: `debug`, `info`, `notice`, `warning`, `error`, `critical`, `alert`, `emergency`
- Pro Aufruf gebundene Felder: `tool`, `business_unit`, `channel_id`, `query`, …

**Beispiel-Ausgabe:**

```json
{"event": "tool_invoked", "tool": "srgssr_weather_search_location", "query": "Bern", "level": "info", "logger": "mcp.srgssr.weather", "timestamp": "2026-04-30T14:23:45.123Z"}
{"event": "tool_succeeded", "tool": "srgssr_weather_search_location", "query": "Bern", "result_count": 3, "matched_variant": "Bern", "level": "info", "logger": "mcp.srgssr.weather", "timestamp": "2026-04-30T14:23:45.456Z"}
```

**Log-Stufen (RFC 5424):**

| Stufe | Verwendung |
|-------|-----------|
| `debug` | OAuth-Token-Cache-Hits, interner Zustand |
| `info` | Tool-Aufrufe, erfolgreiche Antworten, Server-Lifecycle |
| `warning` | Erholbare Bedingungen (Rate-Limit nähert sich, Business-Unit nicht unterstützt) |
| `error` | API-Fehler, Timeouts (erholbar) |
| `critical` | Credential-Probleme, Service-Degradation |

**Konfiguration:**

Standard-Stufe ist `info`. Anpassbar via Umgebungsvariable `SRGSSR_LOG_LEVEL` (`debug`, `info`, `warning`, `error`, `critical`):

```bash
SRGSSR_LOG_LEVEL=debug srgssr-mcp
```

JSON-Ausgabe ist Aggregator-tauglich — stderr direkt nach Datadog, Splunk, Loki etc. piepen und nach strukturierten Feldern (`tool`, `business_unit`, `level`) filtern, ohne Regex-Parsing.

---

## Tests

```bash
# Unit-Tests (kein Netzwerk erforderlich)
PYTHONPATH=src pytest tests/ -m "not live"

# Integrationstests (erfordern SRG SSR API-Keys)
PYTHONPATH=src pytest tests/ -m "live"

# Linting
ruff check src/
```

---

## Changelog

Siehe [CHANGELOG.md](CHANGELOG.md)

---

## Datenquellen & Lizenzen

Alle Daten dieses Servers werden live von einem einzigen Upstream-Anbieter
geladen — der **SRG SSR Public API V2** (`https://api.srgssr.ch`). Jeder
Tool-Return ist ein typisiertes [Pydantic-`BaseModel`](src/srgssr_mcp/_models.py)
mit eingebauten Feldern `source` / `license` / `provenance_url` /
`fetched_at` auf Top-Level — damit nachgelagerte Konsumenten die
Datenherkunft nachvollziehen können, ohne zurück in dieses README zu
springen. Das SDK exponiert das zugehörige `outputSchema` im
`tools/list`-Manifest, damit MCP-Clients Folge-Calls präzise planen
können.

| Cluster | Anbieter | Lizenz | Hinweise |
|---|---|---|---|
| Wetter | SRF Meteo (api.srgssr.ch) | SRG SSR Nutzungsbedingungen | Geographisch auf die Schweiz beschränkt |
| Video / Audio / EPG | SRF · RTS · RSI · RTR · SWI | SRG SSR Nutzungsbedingungen | Nur Metadaten — Stream-URLs werden nicht weitergegeben |
| Polis (Abstimmungen / Wahlen) | SRG SSR Polis | SRG SSR Nutzungsbedingungen | Historische Daten ab 1900 |

**Nutzung der SRG SSR APIs**

- Nicht-kommerziell: frei, keine Registrierung nötig.
- Kommerziell: schriftliche Genehmigung über [api@srgssr.ch](mailto:api@srgssr.ch).

Die MIT-Lizenz dieses Servers gilt nur für den Quellcode; sie lizenziert
**nicht** die Daten der Upstream-API neu.

---

## Lizenz

MIT-Lizenz – siehe [LICENSE](LICENSE)

Die verwendeten SRG SSR APIs unterliegen den [Nutzungsbedingungen der SRG SSR](https://developer.srgssr.ch).

---

## Autor

Hayal Oezkan · [github.com/malkreide](https://github.com/malkreide)

---

## Credits & Verwandte Projekte

- **Daten:** [SRG SSR Developer Portal](https://developer.srgssr.ch) · SRF Meteo · Polis API
- **Protokoll:** [Model Context Protocol](https://modelcontextprotocol.io/) – Anthropic / Linux Foundation
- **Verwandt:**

| Server | Beschreibung |
|---|---|
| [zurich-opendata-mcp](https://github.com/malkreide/zurich-opendata-mcp) | Stadt Zürich Open Data (OSTLUFT Luftqualität, Wetter, Parking, Geodaten) |
| [swiss-transport-mcp](https://github.com/malkreide/swiss-transport-mcp) | OJP 2.0 Reiseplanung, SIRI-SX Störungen |
| [swiss-environment-mcp](https://github.com/malkreide/swiss-environment-mcp) | BAFU Umweltdaten – Luftqualität, Hydrologie, Naturgefahren |
| [swiss-statistics-mcp](https://github.com/malkreide/swiss-statistics-mcp) | BFS STAT-TAB – 682 Statistik-Datensätze |
| [fedlex-mcp](https://github.com/malkreide/fedlex-mcp) | Schweizer Bundesrecht via Fedlex SPARQL |

**Synergiebeispiel:** *«Was waren die Resultate der Volksabstimmungen 2020 im Kanton Zürich – und wie lag die Stimmbeteiligung im nationalen Vergleich?»*
→ `srgssr-mcp` (Polis, kantonale Resultate) + `swiss-statistics-mcp` (BFS, Stimmbeteiligung)

- **Portfolio:** [Swiss Public Data MCP Portfolio](https://github.com/malkreide)
