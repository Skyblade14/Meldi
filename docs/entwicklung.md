# Meldi – Entwicklung

Für alle, die am Code mitarbeiten. Was Meldi ist und wie es im Einsatz läuft, steht in der [README](../README.md).

| Dokument | Inhalt |
|---|---|
| [architecture.md](architecture.md) | Architektur: Bausteine, Abläufe, API, Datenmodell, Spracherkennung, Sicherheit, Entscheidungen |
| [teststrategy.md](teststrategy.md) | Testebenen, UI-Tests mit Playwright, Wächter |
| [betrieb.md](betrieb.md) | Installation unter Windows, Netzwerk, Reverse Proxy, Datenschutz im Betrieb |
| [spracherkennung-messung.md](spracherkennung-messung.md) | Messergebnisse und Modellempfehlung |
| [../tools/stt_bench/README.md](../tools/stt_bench/README.md) | Benchmark der Spracherkennung |
| [plaene/](plaene/) | Pläne für `/umsetzen` |
| [archiv/](archiv/) | Umgesetzte oder überholte Pläne, nur als Verlauf |
| [../CLAUDE.md](../CLAUDE.md) | Regeln (Datenschutz), Befehle und Konventionen, auch für die Arbeit mit Claude Code |

## Schnellstart

Voraussetzungen: [uv](https://docs.astral.sh/uv/), Node.js ≥ 20.

```bash
cd frontend && npm ci && npm run build && cd ..
cd backend
uv sync --extra cohere                 # ohne das Extra (torch) geht nur whisper-turbo
uv run meldi modell laden cohere-2-nano   # einmalig, ~0,9 GB, prüft die Prüfsumme
uv run meldi demo                      # Übungseinsatz anlegen
uv run meldi zugang                    # Links mit den Zugangscodes
MELDI_COOKIE_SECURE=false uv run uvicorn --factory app.main:create_app --port 8000
```

Dann `http://localhost:8000/` mit dem Link aus `meldi zugang` öffnen. Über `localhost` erlaubt der Browser das
Mikrofon auch ohne HTTPS.

**Handys brauchen HTTPS.** Meldi spricht nur HTTP, HTTPS macht ein Reverse Proxy (`site/doku/eigener-proxy.md`). Schneller
Handytest unter Linux ohne Proxy: `./deploy/start-lan-test.sh` → `https://<LAN-IP>:8443/melder/`
(Firewall-Port 8443 freigeben, Zertifikatswarnung wegklicken oder `data/tls/ca.crt` installieren).

**Frontend mit Hot-Reload:** Backend wie oben starten, dann `cd frontend && npm run dev` (Port 5173, leitet `/api`
weiter). Die Links dazu liefert `uv run meldi zugang --adresse http://localhost:5173`.

## Tests

```bash
pre-commit install                     # einmalig pro Klon: Leak-Schutz vor jedem Commit
python tools/regression.py schnell     # pytest, Vitest, vue-tsc (~1 min)
python tools/regression.py voll        # zusätzlich Build und UI-Tests im Browser (~4 min), vor jedem Merge
python tools/regression.py whisper     # zusätzlich echtes Modell, bei Änderungen an Spracherkennung oder Prompts
python tools/regression.py modelle     # zusätzlich jedes Katalogmodell mit echten Gewichten, nur lokal
python tools/regression.py mutation    # schnell und Mutationstests der Kernmodule, nur Linux/WSL
```

Die UI-Tests brauchen einmalig `uv run --group ui playwright install chromium webkit` in `backend/`. Ein neuer Ablauf
braucht einen UI-Test, ein Bugfix beginnt mit einem Test, der den Fehler zeigt (siehe [teststrategy.md](teststrategy.md)).

## Spracherkennung messen

Modellvergleich mit synthetischen und echten Aufnahmen (Fehlerrate, Fachbegriffe, Empfänger-Zuordnung,
Geschwindigkeit): siehe [tools/stt_bench/README.md](../tools/stt_bench/README.md).

## Projektstruktur

```
backend/   FastAPI-App
  app/api/        HTTP und WebSocket, Rechteprüfung
  app/services/   Fachlogik und Transaktionen
  app/models/     Datenbank (SQLAlchemy), app/schemas/: API (Pydantic)
  app/stt/        Spracherkennung (Cohere, Whisper), unabhängig von API und Datenbank
  app/starter/    Startfenster im ELW (meldi-start), Aufsicht für `meldi server`
  tests/          pytest, tests/ui/: UI-Tests mit Playwright
frontend/  Vue 3
  src/start/      Startseite
  src/melder/     Handy: Nachrichten erfassen, Offline-Puffer
  src/elw/        Rechner im ELW: Eingang, Protokoll, Zugang, Technik
  src/beobachter/ Handy: nur lesen
  src/verwaltung/ Einsätze anlegen, wechseln, beenden (nur mit `meldi server`)
  src/shared/     API, Aufnahme, gemeinsame Komponenten
  public/         Favicon, unverändert nach dist/ kopiert
tools/     Regressionstests, Test-Schutz, Mutationstests, Leak-Schutz, Release-Paket, stt_bench
deploy/    Installer, Startskripte, beispiele/ (nginx.conf als Reverse-Proxy-Beispiel, meldi.service für systemd)
docs/      Architektur, Betrieb, Teststrategie, Logo, plaene/, archiv/
site/      Projektseite und Nutzerdoku (GitHub Pages)
```

## Arbeiten mit Claude Code

Größere Aufgaben laufen in zwei Sitzungen, dazwischen steht nur die Plandatei:

1. **Planen** (Opus): `/planen <Aufgabe>` klärt Ziel und Entscheidungen und schreibt `docs/plaene/<slug>.md`. Du gibst den
   Plan frei.
2. **Umsetzen** (neue Sitzung): `claude --model sonnet --effort medium "/umsetzen <slug>"`. Am Ende steht ein PR mit
   grüner CI, der Merge bleibt bei dir.

| Rolle | Umsetzung | Aufgabe |
|---|---|---|
| Planer | Sitzung 1, Opus | Code erkunden, Entscheidungen abfragen, Plan mit Schnittstellen und Akzeptanzpunkten |
| Tester | Subagent `tester`, Sonnet, Effort `high` | Integrations- und UI-Tests aus dem Plan, bevor es Code gibt, eigener Commit |
| Umsetzung | Sitzung 2, Sonnet, Effort `medium` | Code, Unit-Tests, `docs/funktionen.md`, PR und CI |
| Reviewer | Subagent `reviewer`, frischer Opus, Effort `high` | Diff gegen Plan und Regeln, Befunde als JSON, eine Runde (Nachreview nur bei `hoch`) |

Warum so:

- **Neue Sitzung:** Was Opus beim Erkunden gelesen hat, wird bei der Umsetzung nicht bei jedem Aufruf mitbezahlt.
- **Kein eigener Orchestrator:** Er wäre ein weiterer Kontext, der denselben Code liest und nur Aufträge weiterreicht.
- **Eigener Tester mit höherem Effort:** Er kennt keine Umsetzung und prüft den Plan. Schwache Tests bemerkt kein Skript.
- **Eigener Commit für seine Tests:** `testschutz.py` vergleicht mit `origin/main` und sieht nicht, wenn neue Tests auf dem
  Branch wieder gelockert werden. Der Reviewer prüft deshalb jede Änderung nach diesem Commit.

Winzige Änderungen (eine Stelle, bis etwa 50 Zeilen, nicht heikel) setzt die Planungssitzung nach Freigabe direkt um, ohne
Plandatei, Tester und Review. Große Vorhaben teilt der Plan in mehrere PRs nacheinander.

## Release

Ablauf über den Skill `/release` in Claude Code. Von Hand: `python tools/paket.py bauen` erzeugt das Windows-Paket in
`paket/` (braucht ein aktuelles `frontend/dist`). Änderungen kommen vorher in [CHANGELOG.md](../CHANGELOG.md) unter
„Unveröffentlicht“.
