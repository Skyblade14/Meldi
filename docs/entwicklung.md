# Meldi – Entwicklung

Für alle, die am Code mitarbeiten. Was Meldi ist und wie es im Einsatz läuft, steht in der [README](../README.md).

| Dokument | Inhalt |
|---|---|
| [architecture.md](architecture.md) | Architektur: Bausteine, Abläufe, API, Datenmodell, Spracherkennung, Sicherheit, Entscheidungen |
| [teststrategy.md](teststrategy.md) | Testebenen, UI-Tests mit Playwright, Wächter |
| [betrieb.md](betrieb.md) | Installation unter Windows, Netzwerk, HTTPS-Zertifikat, Datenschutz im Betrieb |
| [spracherkennung-messung.md](spracherkennung-messung.md) | Messergebnisse und Modellempfehlung |
| [../tools/stt_bench/README.md](../tools/stt_bench/README.md) | Benchmark der Spracherkennung |
| [../CLAUDE.md](../CLAUDE.md) | Regeln (Datenschutz), Befehle und Konventionen, auch für die Arbeit mit Claude Code |

## Schnellstart

Voraussetzungen: [uv](https://docs.astral.sh/uv/), Node.js ≥ 20.

```bash
cd frontend && npm ci && npm run build && cd ..
cd backend
uv sync
uv run meldi download-model            # einmalig, large-v3-turbo, ~1,6 GB
uv run meldi demo                      # Übungseinsatz anlegen
uv run meldi zugang                    # Links mit den Zugangscodes
MELDI_COOKIE_SECURE=false uv run uvicorn --factory app.main:create_app --port 8000
```

Dann `http://localhost:8000/` mit dem Link aus `meldi zugang` öffnen. Über `localhost` erlaubt der Browser das
Mikrofon auch ohne HTTPS.

**Handys brauchen HTTPS.** Mit Caddy starten: `deploy/start-dev.sh` (Linux) bzw. `deploy\start-dev.ps1 -HostName <IP>`
(Windows). Schneller Handytest unter Linux ohne Caddy: `./deploy/start-lan-test.sh` → `https://<LAN-IP>:8443/melder/`
(Firewall-Port 8443 freigeben, Zertifikatswarnung wegklicken oder `data/tls/ca.crt` installieren).

**Frontend mit Hot-Reload:** Backend wie oben starten, dann `cd frontend && npm run dev` (Port 5173, leitet `/api`
weiter). Die Links dazu liefert `uv run meldi zugang --adresse http://localhost:5173`.

## Tests

```bash
pre-commit install                     # einmalig pro Klon: Leak-Schutz vor jedem Commit
python tools/regression.py schnell     # pytest, Vitest, vue-tsc (~20 s)
python tools/regression.py voll        # zusätzlich Build und UI-Tests im Browser (~2 min), vor jedem Merge
python tools/regression.py whisper     # zusätzlich echtes Modell, bei Änderungen an Spracherkennung oder Prompts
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
  app/stt/        Spracherkennung (Whisper), unabhängig von API und Datenbank
  app/starter/    Startfenster im ELW (meldi-start)
  tests/          pytest, tests/ui/: UI-Tests mit Playwright
frontend/  Vue 3
  src/start/      Startseite
  src/melder/     Handy: Nachrichten erfassen, Offline-Puffer
  src/elw/        Rechner im ELW: Eingang, Protokoll, Zugang
  src/beobachter/ Handy: nur lesen
  src/shared/     API, Aufnahme, gemeinsame Komponenten
  public/         Favicon, unverändert nach dist/ kopiert
tools/     Regressionstests, Leak-Schutz, Release-Paket, stt_bench
deploy/    Caddyfile (HTTPS), Installer, Startskripte
docs/      Architektur, Betrieb, Teststrategie, Logo
```

## Release

Ablauf über den Skill `/release` in Claude Code. Von Hand: `python tools/paket.py bauen` erzeugt das Windows-Paket in
`paket/` (braucht ein aktuelles `frontend/dist`). Änderungen kommen vorher in [CHANGELOG.md](../CHANGELOG.md) unter
„Unveröffentlicht“.
