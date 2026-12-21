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
uv run meldi modell laden cohere-2-nano   # einmalig, ~0,9 GB, prüft die Prüfsumme (Cohere braucht uv sync --extra cohere)
uv run meldi demo                      # Übungseinsatz anlegen
uv run meldi zugang                    # Links mit den Zugangscodes
MELDI_COOKIE_SECURE=false uv run uvicorn --factory app.main:create_app --port 8000
```

Dann `http://localhost:8000/` mit dem Link aus `meldi zugang` öffnen. Über `localhost` erlaubt der Browser das
Mikrofon auch ohne HTTPS.

**Caddy bauen.** Das Startfenster und das Paket nehmen Meldis eigenen Caddy (offizielles Caddy plus deSEC-Modul), den es
nicht als fertigen Download gibt. Er liegt als Go-Modul in `deploy/caddy/`:

```bash
python tools/caddy_bauen.py                # Linux: deploy/bin/caddy, Windows: deploy/bin/caddy.exe
python tools/caddy_bauen.py --validiere    # prüft zusätzlich Caddyfile und Caddyfile.zertifikat (braucht openssl)
python tools/caddy_bauen.py --ziel windows # für das Paket, geht auch unter Linux (dort nur über `go version -m` geprüft)
# beide schreiben daneben die Lizenztexte aller eingebundenen Module nach deploy/bin/caddy-lizenzen-<system>.txt
```

Das braucht Go in der Version aus `deploy/caddy/go.mod` oder neuer (<https://go.dev/dl/>). Der Build lädt nie selbst eine
andere Toolchain nach (`GOTOOLCHAIN=local`) und ändert nie `go.sum` (`-mod=readonly`). Das Startfenster findet
`deploy/bin/caddy` vor einem `caddy` im `PATH`. Die Unit-Tests brauchen weder Go noch Caddy, den echten Bau macht in CI der
Job `Caddy-Build`. Zum Anheben von Abhängigkeiten in `deploy/caddy/`: `go get <modul>@<version>`, `go mod tidy`, `go mod verify`
und danach neu bauen, mit Handtest gegen deSEC (mindestens Staging).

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
tools/     Regressionstests, Leak-Schutz, Release-Paket, stt_bench, harness/
deploy/    Caddyfile (HTTPS), Installer, Startskripte, caddy/ (Go-Modul für den eigenen Caddy)
docs/      Architektur, Betrieb, Teststrategie, Logo, plaene/
```

## Harness

Die Harness führt einen freigegebenen Plan (`docs/plaene/<slug>.md`) unter Linux ohne weitere Rückfragen bis zu
einem geprüften Pull Request. Der einzige Haltepunkt ist die Freigabe des Plans; der Merge bleibt beim Nutzer.
Format und Ablauf stehen in [plaene/harness.md](plaene/harness.md), die Regeln der Agents in `CLAUDE.md`.

**Rollen:**

| Rolle | Umsetzung | Aufgabe |
|---|---|---|
| Planer | Claude Opus, Skill `/planen` | Ziel klären, Code erkunden, Entscheidungen abfragen, Plan schreiben und prüfen |
| Orchestrierer | `tools/harness/harness.py` (Python, nur Standardbibliothek) | Wellen und Steps, Worktrees, Zustand, Commit, Merge, Prüfungen; entscheidet nie fachlich |
| Tester | opencode, Agent `tester`, `deepseek/deepseek-flash#high` | schreibt aus den Akzeptanzkriterien Tests, die ohne Umsetzung rot sind |
| Implementierer | opencode, Agent `implementierer`, `deepseek/deepseek-flash#high` | macht die Tests grün, ändert nur die erlaubten Dateien, nie die Testdateien |
| Reviewer | frischer Claude-Opus-Agent (`.claude/agents/reviewer.md`) | prüft Plan und Diff gegen Regeln und Tests, liefert Befunde als JSON |
| Fixer | opencode, Agent `fixer`, `deepseek/deepseek-flash#high` | behebt Review-Befunde und CI-Fehler mit kleinstem Diff, schwächt nie Tests ab |
| Eskalierer | Claude Opus als Fork der Planungssitzung | entscheidet nach Abbruch eines Steps über Hinweis, Planänderung oder Abbruch |

**Ablauf:**

1. `/planen` schreibt den Plan und prüft ihn mit `python tools/harness/harness.py check docs/plaene/<slug>.md`.
2. Nach Freigabe startet der Skill `run` im Hintergrund (`setsid`, Log unter `.harness/<slug>/run.log`). Der Lauf
   legt den Branch `harness/<slug>` von `origin/main` an und je Step einen Worktree unter `.harness/wt/<slug>/<step>`.
   Steps einer Welle laufen parallel (höchstens `MELDI_HARNESS_PARALLEL`, Standard 3). Je Step: Tester schreibt
   die Tests (müssen rot sein), Implementierer macht sie grün (Scope, unveränderte Testdateien, Test-Schutz,
   Leak-Schutz, Regression; höchstens 3 Runden), Eintrag in `docs/funktionen.md`. Nach der Welle werden die
   Step-Branches gemergt und `regression voll` läuft.
3. `harness.py review` lässt den Reviewer über den ganzen Diff laufen, Befunde mit Schwere hoch oder mittel gehen an
   den Fixer, danach nur Nachreview des Korrektur-Diffs mit den offenen Befunden der Vorrunde statt des Plans (höchstens 2
   Runden).
4. `harness.py pr` pusht, legt den PR an, verfolgt die CI und gibt CI-Fehler mit Log-Auszug an den Fixer
   (höchstens 3 Runden). Labels, Merge und `MELDI_TESTS_ENTFERNEN_OK` setzt niemand automatisch.

Stand und Neustart: `python tools/harness/harness.py status <slug>` zeigt den Zustand je Step, Details stehen in
`.harness/<slug>/state.json` und `.harness/<slug>/logs/`. Ein erneutes `run` setzt beim letzten offenen Step wieder
auf; `.harness/` ist gitignored.

**Eskalation:** Rundengrenzen erreicht, Tests des Testers nicht rot, Scope verletzt, Merge-Konflikt, rotes `voll`
oder Review/CI nach den Runden, Timeout eines Agents. `harness.py` schreibt `.harness/<slug>/eskalation.md`
(Auslöser, Step, Diff-Statistik, Fehlerauszug, bisherige Eskalationen) und ruft Opus als Fork der Planungssitzung
(`--sitzung`, `--resume`, `--fork-session`; ohne Sitzungs-ID frisches Opus). Opus darf nur: einen
`harness.py hinweis <slug> <step> "<text>"` für den nächsten Versuch setzen, den Plan für noch offene Steps ändern
(muss `check` bestehen, wird unter „Änderungen während des Laufs“ dokumentiert) oder `harness.py abbrechen <slug>
"<grund>"` mit Bericht nach `.harness/<slug>/bericht.md`. Müsste ein Test entfernt oder abgeschwächt werden, eine
Regel aus `CLAUDE.md` verletzt oder eine nicht geplante Architekturentscheidung getroffen werden, wird immer
abgebrochen. Höchstens 5 Eskalationen je Lauf.

**Kosten:** Planung, Review und Eskalation laufen mit Opus und sind der teure Teil; Umsetzung, Tests und Fixes
laufen mit `deepseek/deepseek-flash`, hoher Effort, ohne kostenlose Modelle (`opencode/*` lehnt `check` ab). Je
Agent-Aufruf gilt ein Timeout von 20 Minuten (`MELDI_HARNESS_TIMEOUT`), Tokens und Kosten stehen unter
`.harness/<slug>/kosten.json`, die rohen Läufe unter `.harness/<slug>/logs/`. Parallele Steps teilen die CPU des
Entwicklungsrechners: je Step läuft nur die Stufe aus `pruefung`, `voll` erst nach dem Merge der Welle. Jede
Eskalation liest den Kontext der Planungssitzung erneut (nach mehr als 1 h ohne Cache), deshalb ist sie teuer und
soll selten bleiben.

**Light-Pfad:** Kleine, klare Aufgaben (ein Auftrag ohne Wellen, bis etwa 300 Zeilen Produktivcode, keine Architekturentscheidung, kein Rechte-, Datenschutz- oder
Kernmodul-Code, keine Migration, keine Testinfrastruktur, kein neuer UI-Ablauf) setzt die Planungssitzung nach
Freigabe eines Kurzplans selbst um, ohne Plandatei, opencode-Agents und Opus-Review. Das Netz bleiben Test zuerst,
`regression.py`, Test-Schutz und die Pflichtprüfungen im PR. Kriterien und Ablauf in `.claude/skills/planen/SKILL.md`
(Schritt 2b). Grund: Die Umsetzung mit DeepSeek ist billig, das Review mit Opus kostet je Runde ein Vielfaches davon
und lohnt sich erst bei größeren oder heiklen Änderungen.

## Release

Ablauf über den Skill `/release` in Claude Code. Von Hand: `python tools/paket.py bauen` erzeugt das Windows-Paket in
`paket/` (braucht ein aktuelles `frontend/dist` und `deploy/bin/caddy.exe` aus `python tools/caddy_bauen.py --ziel windows`). Änderungen kommen vorher in [CHANGELOG.md](../CHANGELOG.md) unter
„Unveröffentlicht“.
