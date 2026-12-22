# Meldi – Entwicklung

Für alle, die am Code mitarbeiten. Was Meldi ist und wie es im Einsatz läuft, steht in der [README](../README.md).

| Dokument | Inhalt |
|---|---|
| [architecture.md](architecture.md) | Architektur: Bausteine, Abläufe, API, Datenmodell, Spracherkennung, Sicherheit, Entscheidungen |
| [teststrategy.md](teststrategy.md) | Testebenen, UI-Tests mit Playwright, Wächter |
| [betrieb.md](betrieb.md) | Installation unter Windows, Netzwerk, Reverse Proxy, Datenschutz im Betrieb |
| [spracherkennung-messung.md](spracherkennung-messung.md) | Messergebnisse und Modellempfehlung |
| [../tools/stt_bench/README.md](../tools/stt_bench/README.md) | Benchmark der Spracherkennung |
| [plaene/](plaene/) | Pläne für die Harness |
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
  app/starter/    Startfenster im ELW (meldi-start)
  tests/          pytest, tests/ui/: UI-Tests mit Playwright
frontend/  Vue 3
  src/start/      Startseite
  src/melder/     Handy: Nachrichten erfassen, Offline-Puffer
  src/elw/        Rechner im ELW: Eingang, Protokoll, Zugang, Technik
  src/beobachter/ Handy: nur lesen
  src/shared/     API, Aufnahme, gemeinsame Komponenten
  public/         Favicon, unverändert nach dist/ kopiert
tools/     Regressionstests, Test-Schutz, Mutationstests, Leak-Schutz, Release-Paket, stt_bench, harness/
deploy/    Installer, Startskripte, beispiele/ (nginx.conf als Reverse-Proxy-Beispiel)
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

## Harness (eingefroren)

Seit dem 22.12.2026 laufen neue Aufgaben wie oben beschrieben, die Harness wird nicht weiterentwickelt. Bekannte Lücken:
`run` endet nach den Wellen (`review` und `pr` von Hand starten), und ein Hinweis aus einer Eskalation wirkt nur auf offene
Steps, nicht nach Merge, Review oder CI.

Die Harness führt einen freigegebenen Plan (`docs/plaene/<slug>.md`) unter Linux ohne weitere Rückfragen bis zu
einem geprüften Pull Request. Der einzige Haltepunkt ist die Freigabe des Plans; der Merge bleibt beim Nutzer.
Format und Ablauf stehen in [plaene/harness.md](plaene/harness.md), die Regeln der Agents in `CLAUDE.md`.

**Rollen:**

| Rolle | Umsetzung | Aufgabe |
|---|---|---|
| Planer | Claude Opus | Ziel klären, Code erkunden, Entscheidungen abfragen, Plan schreiben und prüfen |
| Orchestrierer | `tools/harness/harness.py` (Python, nur Standardbibliothek) | Wellen und Steps, Worktrees, Zustand, Commit, Merge, Prüfungen; entscheidet nie fachlich |
| Tester | opencode, Agent `tester`, `deepseek/deepseek-flash#high` | schreibt aus den Akzeptanzkriterien Tests, die ohne Umsetzung rot sind |
| Implementierer | opencode, Agent `implementierer`, `deepseek/deepseek-flash#high` | macht die Tests grün, ändert nur die erlaubten Dateien, nie die Testdateien |
| Reviewer | frischer Claude-Opus-Agent (`.claude/agents/reviewer.md`) | prüft Plan und Diff gegen Regeln und Tests, liefert Befunde als JSON |
| Fixer | opencode, Agent `fixer`, `deepseek/deepseek-flash#high` | behebt Review-Befunde und CI-Fehler mit kleinstem Diff, schwächt nie Tests ab |
| Eskalierer | Claude Opus als Fork der Planungssitzung | entscheidet nach Abbruch eines Steps über Hinweis, Planänderung oder Abbruch |

**Ablauf:**

1. Plan im Format der Harness schreiben und mit `python tools/harness/harness.py check docs/plaene/<slug>.md` prüfen.
2. Nach Freigabe `run` im Hintergrund starten (`setsid`, Log unter `.harness/<slug>/run.log`). Der Lauf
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

## Release

Ablauf über den Skill `/release` in Claude Code. Von Hand: `python tools/paket.py bauen` erzeugt das Windows-Paket in
`paket/` (braucht ein aktuelles `frontend/dist`). Änderungen kommen vorher in [CHANGELOG.md](../CHANGELOG.md) unter
„Unveröffentlicht“.
