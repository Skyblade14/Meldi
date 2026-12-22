# Plan: Harness für Planung, Umsetzung, Review und PR

Stand: 20.12.2026 · Status: **umgesetzt (#57, #58), seit 22.12.2026 eingefroren** (neue Aufgaben laufen über `/planen` und `/umsetzen`, siehe `docs/entwicklung.md`) · Vorher `CLAUDE.md` lesen, es gelten alle Regeln.

Dieser Plan ist zugleich der erste Plan im neuen Format: Seine `step`-Blöcke muss `harness.py check` fehlerfrei lesen
(Test in Schritt `s1-plan`).

## Ziel

Ein Ablauf, bei dem der Nutzer nur einen Plan freigibt und danach ohne Eingriff ein geprüfter Pull Request entsteht:

1. **Planung** (Claude Opus, interaktiv, Skill `/planen`): fragt alle kritischen Architekturentscheidungen ab, schreibt
   den Plan nach `docs/plaene/<slug>.md`, so konkret, dass jeder Step ohne weiteren Kontext umsetzbar ist.
2. **Orchestrierung** (Python, `tools/harness/`): führt Wellen und Steps aus, delegiert nur, entscheidet nie fachlich.
3. **Tests zuerst** (opencode, Agent `tester`), dann **Umsetzung** (opencode, Agent `implementierer`), dann **Prüfungen**
   (Skript). Steps einer Welle laufen parallel in eigenen Worktrees.
4. **Review** (frischer Claude-Opus-Agent) über den ganzen Diff, Korrekturen per opencode (Agent `fixer`).
5. **PR** per Skript, CI verfolgen, CI-Fehler per `fixer` beheben. Der Merge bleibt beim Nutzer.

**Kein Ziel:** Mergen, Labels setzen, Releases, Arbeit außerhalb dieses Repositorys.

## Entscheidungen (mit dem Nutzer abgestimmt)

1. **Orchestrierer ist Python, kein LLM.** Nur Standardbibliothek wie `regression.py`, unter Linux (Entwicklungsrechner).
2. **Eskalation an Opus, als Fork der Planungssitzung:** `claude -p --resume <sitzung> --fork-session`. Der Eskalierer
   kennt so alle Rückfragen und Abwägungen aus der Planung, ohne dass die Sitzung offen bleiben muss.
3. **Modelle:** Tester, Implementierer und Fixer laufen mit `deepseek/deepseek-flash`, Effort high. Kostenlose Modelle
   (`opencode/*`) sind verboten: `check` lehnt sie ab, ein Test sichert das.
4. **Tests zuerst, von einer eigenen Instanz.** Der Tester sieht nur den Auftrag, nicht die Umsetzung. Der
   Implementierer darf die Testdateien des Steps nicht ändern. Das prüft das Skript per Hash, nicht der Prompt.
5. **Ein PR pro Plan.**
6. **Einziger Haltepunkt ist die Freigabe des Plans.** Danach läuft alles bis zum PR durch. Muss etwas davon
   abweichen, bricht der Lauf ab und berichtet (siehe „Eskalation“), statt zu raten.
7. **Plan-Format:** eine Markdown-Datei, versioniert unter `docs/plaene/`. Steps stehen als ```` ```step ````-Blöcke in
   **TOML** (`tomllib` aus der Standardbibliothek, damit `harness.py` ohne `uv` läuft). Das Repository ist öffentlich:
   keine Einsatzdaten, Hardwaredetails oder Adressen in Plänen, `leak_check` läuft wie überall darüber.
8. **Review durch einen frischen Opus-Agent** (`.claude/agents/reviewer.md`), nicht durch den Planer: Er soll Plan und
   Diff unvoreingenommen vergleichen.

## Ablauf

```
/planen ──► docs/plaene/<slug>.md ──► harness.py check ──► Freigabe durch den Nutzer
                                                              │ Skill startet den Lauf (setsid, läuft ohne die Sitzung weiter)
harness.py run <slug> --sitzung <id>                          ▼
  Branch harness/<slug> von origin/main
  je Welle, Steps parallel (höchstens MELDI_HARNESS_PARALLEL, Standard 3):
    Worktree .harness/wt/<slug>/<step> auf Branch harness-step/<slug>/<step>
    1. tester          schreibt die Tests aus `akzeptanz` in die Dateien unter `tests`
       Prüfung: nur Dateien aus `tests` geändert, Tests laufen und schlagen fehl (rot)
    2. implementierer  macht sie grün, ändert nur Dateien aus `dateien`
       Prüfung: Scope, Testdateien unverändert (Hash), testschutz --basis <Wellenbasis>,
                leak_check, regression <pruefung>
       rot ──► Fehlerauszug (letzte 80 Zeilen) zurück an den Implementierer, höchstens 3 Runden
    3. Step fertig: Eintrag in docs/funktionen.md (Skript), Commit im Step-Branch
  Welle fertig: Step-Branches nach harness/<slug> mergen, regression voll
harness.py review   reviewer (Opus) ──► Befunde (JSON) ──► fixer ──► Nachreview nur des Korrektur-Diffs, höchstens 2 Runden
harness.py pr       push, gh pr create, CI verfolgen, CI rot ──► fixer mit Log-Auszug, höchstens 3 Runden
```

Jeder Übergang landet in `.harness/<slug>/state.json` (gitignored). `harness.py run` setzt nach einem Abbruch
beim letzten offenen Schritt wieder auf. Logs je Agent-Aufruf unter `.harness/<slug>/logs/`, Kosten und Tokens in
`.harness/<slug>/kosten.json`.

## Plan-Format

Kopf in Prosa (Ziel, Entscheidungen, Stolperfallen), danach je Step ein Block. Pflichtfelder prüft `check`:

| Feld | Pflicht | Bedeutung |
|---|---|---|
| `id` | ja | eindeutig, `s<n>-<kurz>` |
| `welle` | ja | Ganzzahl ab 1, Steps einer Welle laufen parallel |
| `haengt_ab` | nein | nur Steps aus früheren Wellen |
| `titel` | ja | eine Zeile |
| `auftrag` | ja | was zu tun ist, für ein mittleres Modell ohne weiteren Kontext |
| `kontext` | ja | Dateien, die der Agent lesen soll (nicht mehr) |
| `dateien` | ja | Dateien, die der Implementierer ändern oder anlegen darf (Globs erlaubt) |
| `tests` | ja | Testdateien, die der Tester ändern oder anlegen darf. Leer nur mit `ohne_tests` |
| `ohne_tests` | nein | Begründung, warum ein Step keine Tests braucht (Doku, Konfiguration) |
| `akzeptanz` | ja | Liste prüfbarer Aussagen, daraus schreibt der Tester die Tests |
| `schnittstellen` | nein | Signaturen, die andere Steps nutzen oder liefern. Pflicht, wenn ein Step davon abhängt |
| `pruefung` | nein | `schnell` (Standard), `voll`, `whisper` oder `mutation`. Fasst ein Step Kernmodule aus `tools/mutation_schwellen.json` an, gilt mindestens `mutation` |
| `funktionen` | nein | Text für `docs/funktionen.md`, Abschnitt in `funktionen_abschnitt`. Die Tests hängt das Skript an |
| `modell` | nein | Abweichung vom Standardmodell, nie `opencode/*` |

`check` lehnt außerdem ab: Zyklen, Abhängigkeiten in dieselbe oder eine spätere Welle, Überschneidungen von `dateien`
oder `tests` innerhalb einer Welle (auch über Globs und Verzeichnis-Präfixe, und zwischen den `dateien` des einen und den
`tests` des anderen Steps), mehr als einen Step mit `funktionen` je Welle, Pfade außerhalb des Repositorys, Pfade unter
`data/`. Hängt ein Step von einem anderen ab und hat genau dieselben `dateien` und `tests`, entfällt die Pflicht zu
`schnittstellen` (er arbeitet an denselben Dateien weiter). Geteilte Dateien
(`docs/funktionen.md`, `MATRIX` in `test_rechte.py`, `conftest.py`) ordnet der Planer je Welle genau einem Step zu.
Alembic-Revisions-IDs vergibt der Planer fest im Auftrag.

## Eskalation

**Auslöser:** Runden eines Steps aufgebraucht, Tests des Testers nicht rot oder nicht lauffähig, Scope verletzt,
Merge-Konflikt, `voll` nach dem Merge rot, Review-Befunde nach 2 Runden offen, CI nach 3 Runden rot, Agent-Timeout.

`harness.py` schreibt dann `.harness/<slug>/eskalation.md` (Auslöser, betroffener Step, Diff-Statistik, Fehlerauszug,
bisherige Eskalationen dieses Laufs) und ruft Opus als Fork der Planungssitzung auf. Opus darf genau eins davon:

- `harness.py hinweis <slug> <step> "<text>"`: Hinweis für den nächsten Versuch, setzt die Runden einmal zurück.
- Den Plan für **noch offene** Steps ändern. `check` muss danach grün sein, jede Änderung steht im Abschnitt
  „Änderungen während des Laufs“ am Ende des Plans (für den Nutzer nachvollziehbar).
- `harness.py abbrechen <slug> "<grund>"`: Lauf endet, Bericht nach `.harness/<slug>/bericht.md`.

**Immer abbrechen statt entscheiden**, wenn ein Test entfernt oder abgeschwächt werden müsste, eine Regel aus
`CLAUDE.md` verletzt würde, oder eine Architekturentscheidung ansteht, die nicht im Plan steht. Ohne Sitzungs-ID
(Plan nicht über `/planen` entstanden) startet die Eskalation ein frisches Opus mit Plan und `eskalation.md`.

## Rechte der Agents (opencode)

- Jeder Agent arbeitet in einem frischen Worktree: Gitignorierte Dateien (`data/`, `.leak-begriffe.local`,
  `.env`) gibt es dort nicht, und Zugriff außerhalb des Worktrees ist verboten.
- Bash nur auf einer Positivliste (`uv run pytest`, `npm test`, `npm run typecheck`, `python tools/regression.py`,
  Lesebefehle). Verboten: `git commit/push/reset/checkout`, `gh`, `curl`, `wget`, Paketinstallation. Commits macht nur
  das Skript.
- Kein Agent setzt Labels, merged oder setzt `MELDI_TESTS_ENTFERNEN_OK`. `harness.py` setzt die Variable nie.
- **Geprüft an opencode 2.6.6 (20.12.):** Format V2, `permissions` als Liste `{action, resource, effect}`, die letzte
  passende Regel gewinnt, `*` passt auch auf `/`. Pfadmuster sind **relativ zum Projekt** (`data/*`, `*/data/*`),
  absolute Pfade und `**` greifen nicht. Shell-Ketten (`ls && curl`, `$(git push)`) werden abgelehnt, wenn ein Teil
  verboten ist. `policies` mit `provider.use` sperrt alle Anbieter außer `deepseek`: `opencode/*` ergibt
  `provider.no-route`. **Ohne Projektkonfiguration nimmt opencode das kostenlose Modell**, deshalb übergibt die Harness
  das Modell immer ausdrücklich. CLAUDE.md lädt opencode selbst (kein AGENTS.md vorhanden).

## Stolperfallen

- **Worktree-Einrichtung kostet:** `uv sync --all-groups` nutzt den uv-Cache und geht schnell. `node_modules` wird per
  `npm ci --prefer-offline` angelegt, nicht verlinkt (vite folgt Symlinks schlecht). `frontend/dist` baut nur `voll`.
- **Parallele Läufe teilen CPU:** Pro Step nur die Stufe aus `pruefung`, `voll` erst nach dem Merge der Welle.
- **opencode nur über den Hintergrunddienst:** `--standalone` liest einen veralteten DeepSeek-Schlüssel
  (`Authentication Fails`). Die Harness ruft `opencode run` ohne `--standalone` auf. Umgebungsvariablen wie
  `OPENCODE_DISABLE_*` wirken deshalb nicht (der Dienst liest sie beim Start), alles Nötige steht in `opencode.json`.
- **`opencode run` darf nie auf Eingaben warten:** `--auto` mit den Verboten aus der Konfiguration, harter Timeout
  (Standard 20 min je Aufruf), danach Eskalation.
- **Die Planungssitzung ist groß:** Jede Eskalation liest ihren Kontext erneut (nach mehr als 1 h ohne Cache). Das ist
  gewollt, weil die Eskalation selten ist und der Kontext dort am meisten bringt.
- **Bootstrap:** Für diesen Plan gibt es die Harness noch nicht. Welle 1 und 2 setzt Claude in einer Sitzung um und
  ruft dabei opencode von Hand mit den Agents aus `s3-agents` auf (das testet die Prompts früh). Ab Welle 3 läuft
  `harness.py run harness --ab-welle 3` mit sich selbst.

## Steps

### Welle 1: Bausteine (parallel)

```step
id = "s1-plan"
welle = 1
titel = "Plan lesen und prüfen (harness.py check)"
auftrag = """
Lege tools/harness/plan.py an (nur Standardbibliothek). Funktion lade_plan(pfad) liest eine Markdown-Datei, nimmt jeden
Codeblock mit der Sprache `step`, parst ihn mit tomllib und liefert Plan(slug, steps: list[Step]). Step ist eine
dataclass mit den Feldern aus dem Abschnitt „Plan-Format“ in docs/plaene/harness.md. pruefe_plan(plan, repo_root) gibt
eine Liste von Fehlertexten (deutsch, mit Step-ID) zurück und prüft alle Regeln aus „Plan-Format“ dort, auch das Verbot
von opencode/*-Modellen. wellen(plan) liefert die Steps nach Welle gruppiert, sortiert.
Lege tools/harness/harness.py mit argparse an, Unterbefehl `check <plan.md>`: Exit 0 ohne Fehler, sonst Fehler
ausgeben und Exit 1. Weitere Unterbefehle registriert harness.py über ein Dict BEFEHLE, das andere Steps erweitern.
"""
kontext = ["docs/plaene/harness.md", "tools/testschutz.py", "backend/tests/test_testschutz.py"]
dateien = ["tools/harness/__init__.py", "tools/harness/plan.py", "tools/harness/harness.py"]
tests = ["backend/tests/test_harness_plan.py"]
akzeptanz = [
  "docs/plaene/harness.md wird ohne Fehler gelesen und hat mindestens 9 Steps",
  "fehlende Pflichtfelder, doppelte IDs, Zyklen und Abhängigkeiten in dieselbe Welle ergeben je einen Fehler mit Step-ID",
  "überschneidende `dateien` oder `tests` in einer Welle ergeben einen Fehler, in verschiedenen Wellen nicht",
  "Pfade außerhalb des Repositorys oder unter data/ ergeben einen Fehler",
  "modell = 'opencode/…' ergibt einen Fehler",
  "leere `tests` ohne `ohne_tests` ergeben einen Fehler",
  "`harness.py check` liefert Exit 0 bzw. 1",
]
schnittstellen = """
@dataclass class Step: id, welle, titel, auftrag, kontext, dateien, tests, akzeptanz, haengt_ab=[], schnittstellen='',
  ohne_tests='', pruefung='schnell', funktionen='', funktionen_abschnitt='', modell=''
def lade_plan(pfad: Path) -> Plan          # Plan: slug (Dateiname ohne .md), pfad, steps
def pruefe_plan(plan: Plan, root: Path) -> list[str]
def wellen(plan: Plan) -> list[list[Step]]
BEFEHLE: dict[str, Callable[[argparse.ArgumentParser], None]]  # in harness.py, je Unterbefehl ein Einrichter
"""
funktionen = "Ein Plan unter docs/plaene/ wird vor dem Lauf auf Pflichtfelder, Wellen, Abhängigkeiten, Dateikonflikte und verbotene Modelle geprüft"
funktionen_abschnitt = "Entwicklung mit der Harness"
```

```step
id = "s2-opencode"
welle = 1
titel = "opencode aufrufen"
auftrag = """
Lege tools/harness/opencode.py an. rufe_auf(agent, auftrag, worktree, modell, timeout_s, log_pfad) startet
`opencode run --agent <agent> --model <modell> --format json --auto --archived --title <titel> <auftrag>` mit cwd=worktree,
schreibt die rohe Ausgabe nach log_pfad, wertet die JSON-Ereignisse aus (eine JSON-Zeile je Ereignis; `type` ist
step_start, text, tool_use, step_finish oder error; Text in part.text, Kosten in part.cost und Tokens in
part.tokens.{input,output,reasoning} bei step_finish, summiert über alle Schritte; ein Ereignis error macht das
Ergebnis ungültig, auch bei Exit 0) und liefert Ergebnis(ok, text, tokens, kosten,
dauer_s, timeout). Nach timeout_s wird der Prozess samt Kindern beendet (Prozessgruppe). Der Befehl kommt aus
MELDI_HARNESS_OPENCODE (Standard "opencode"), damit Tests ein Fake-Programm einsetzen. Das Standardmodell steht als
STANDARD_MODELL = "deepseek/deepseek-flash#high" in der Datei (Variante nach `#`, geprüft). Kein `--standalone`
(siehe Stolperfallen). Modelle mit Präfix opencode/ lehnt rufe_auf mit ValueError ab.
"""
kontext = ["docs/plaene/harness.md"]
dateien = ["tools/harness/opencode.py"]
tests = ["backend/tests/test_harness_opencode.py"]
akzeptanz = [
  "der Befehl enthält Agent, Modell, --format json und --auto, cwd ist der Worktree",
  "Text, Tokens und Kosten werden aus einer aufgezeichneten JSON-Ausgabe gelesen",
  "ein Fake-Programm, das hängt, wird nach dem Timeout samt Kindprozess beendet, Ergebnis.timeout ist wahr",
  "Exit-Code ungleich 0 ergibt ok = falsch, das Log enthält die Ausgabe",
  "ein Ereignis vom Typ error ergibt ok = falsch, auch bei Exit-Code 0, der Text enthält die Fehlermeldung",
  "modell 'opencode/…' ergibt ValueError, ohne dass ein Prozess startet",
]
schnittstellen = """
STANDARD_MODELL: str
@dataclass class Ergebnis: ok: bool, text: str, tokens: int, kosten: float, dauer_s: float, timeout: bool
def rufe_auf(agent: str, auftrag: str, worktree: Path, modell: str, timeout_s: int, log_pfad: Path) -> Ergebnis
"""
```

```step
id = "s3-agents"
welle = 1
titel = "Agents und Rechte für opencode und Claude"
auftrag = """
Lege die opencode-Agents .opencode/agents/tester.md, implementierer.md und fixer.md an (deutsch, knapp). Gemeinsam:
nur im aktuellen Verzeichnis arbeiten, CLAUDE.md beachten, keine Commits, am Ende eine Zusammenfassung in höchstens
10 Zeilen. Tester: schreibt aus den Akzeptanzkriterien Tests, die das Verhalten beschreiben, ändert nur die genannten
Testdateien, die Tests sollen ohne Umsetzung fehlschlagen. Implementierer: macht die Tests grün, ändert nie Tests,
nur die genannten Dateien. Fixer: behebt genannte Befunde oder CI-Fehler mit kleinstem Diff, ändert Tests nur, wenn der
Befund das ausdrücklich verlangt, und schwächt sie nie ab.
Lege opencode.json im Projektordner an: Rechte für bash als Positivliste und Verbote wie in „Rechte der Agents“
(docs/plaene/harness.md), Zugriff außerhalb des Verzeichnisses verboten, keine Webzugriffe. Vorher das Schema der
installierten Version prüfen (`opencode --help`, `$schema`). Lege .claude/agents/reviewer.md an (model: opus): vergleicht
Plan und Diff, prüft Korrektheit, Regeln aus CLAUDE.md (Datenschutz, Test-Schutz, Konventionen) und fehlende Tests,
liefert nur JSON nach dem Schema aus der Datei (befunde: [{datei, zeile, schwere, text, vorschlag}]).
Trage .harness/ in .gitignore ein.
"""
kontext = ["CLAUDE.md", "docs/plaene/harness.md"]
dateien = [".opencode/agents/*.md", "opencode.json", ".claude/agents/reviewer.md", ".gitignore"]
tests = ["backend/tests/test_harness_rechte.py"]
akzeptanz = [
  "opencode.json ist gültiges JSON und verbietet git push, git commit, gh, curl und wget",
  "keine Datei unter .opencode/ und opencode.json nennt ein Modell mit Präfix opencode/",
  "jeder der drei Agents existiert und verbietet Commits",
  ".claude/agents/reviewer.md setzt model: opus und beschreibt das JSON-Schema der Befunde",
  ".harness/ ist gitignored",
]
```

```step
id = "s4-gates"
welle = 1
titel = "Prüfungen eines Steps"
auftrag = """
Lege tools/harness/gates.py an. Alle Funktionen arbeiten auf einem Worktree und einem Basis-Commit und geben
Pruefung(ok, name, auszug) zurück (auszug: letzte 80 Zeilen bei Fehlern). geaenderte_dateien(worktree, basis) liefert
alle geänderten, neuen und gelöschten Pfade. pruefe_scope(geaendert, erlaubt_globs). hashe(worktree, pfade) und
pruefe_unveraendert(vorher, nachher). tests_rot(worktree, testdateien): pytest bzw. vitest nur für diese Dateien,
ok wenn sie fehlschlagen. testschutz(worktree, basis) ruft tools/testschutz.py --basis. leak(worktree) ruft
tools/leak_check.py für die geänderten Dateien. regression(worktree, stufe) ruft tools/regression.py. stufe_fuer(step,
geaendert) hebt auf mutation, wenn ein Pfad in tools/mutation_schwellen.json vorkommt. Nie MELDI_TESTS_ENTFERNEN_OK
setzen, auch nicht aus der Umgebung übernehmen.
"""
kontext = ["tools/regression.py", "tools/testschutz.py", "tools/leak_check.py", "tools/mutation_schwellen.json", "backend/tests/test_testschutz.py"]
dateien = ["tools/harness/gates.py"]
tests = ["backend/tests/test_harness_gates.py"]
akzeptanz = [
  "eine Änderung außerhalb der erlaubten Globs fällt auf, innerhalb nicht",
  "eine geänderte Testdatei fällt bei pruefe_unveraendert auf",
  "ein entfernter Test fällt über testschutz auf (temporäres Git-Repo wie in test_testschutz.py)",
  "MELDI_TESTS_ENTFERNEN_OK aus der Umgebung erreicht testschutz nicht",
  "stufe_fuer hebt auf mutation, wenn ein Kernmodul geändert wurde",
  "der Auszug enthält höchstens 80 Zeilen",
]
schnittstellen = """
@dataclass class Pruefung: ok: bool, name: str, auszug: str
def geaendert(worktree: Path, basis: str) -> list[str]
def pruefe_scope(geaendert: list[str], erlaubt: list[str]) -> Pruefung
def hashe(worktree: Path, pfade: list[str]) -> dict[str, str]
def pruefe_unveraendert(vorher: dict, nachher: dict) -> Pruefung
def tests_rot(worktree: Path, testdateien: list[str]) -> Pruefung
def testschutz(worktree: Path, basis: str) -> Pruefung
def leak(worktree: Path, dateien: list[str]) -> Pruefung
def regression(worktree: Path, stufe: str) -> Pruefung
def stufe_fuer(stufe: str, geaendert: list[str]) -> str
"""
```

### Welle 2: Ablauf

```step
id = "s5-ablauf"
welle = 2
haengt_ab = ["s1-plan", "s2-opencode", "s4-gates"]
titel = "harness.py run: Wellen, Steps, Zustand, Merge"
auftrag = """
Lege tools/harness/ablauf.py an und registriere in harness.py die Unterbefehle run, status, hinweis und abbrechen.
run <plan.md> [--sitzung ID] [--ab-welle N] führt den Ablauf aus docs/plaene/harness.md („Ablauf“) aus: Branch
harness/<slug> von origin/main, je Welle Worktrees unter .harness/wt/<slug>/<step> (git worktree add -b
harness-step/<slug>/<step>), Einrichtung (uv sync --all-groups in backend, npm ci --prefer-offline in frontend), parallel
höchstens MELDI_HARNESS_PARALLEL Steps (concurrent.futures). Je Step: tester → Scope auf `tests` + tests_rot →
Hash der Testdateien → implementierer → Scope auf `dateien`, Testdateien unverändert, testschutz, leak, regression →
bei Fehler Auszug an implementierer, höchstens 3 Runden. Danach Eintrag in docs/funktionen.md unter
funktionen_abschnitt (Text + die neuen Testnamen aus dem Diff des Testers, im Format des Katalogs), Commit im
Step-Branch durch das Skript. Welle: Step-Branches nacheinander mergen, danach regression voll im Haupt-Worktree
des Laufs. Zustand nach jedem Übergang atomar nach .harness/<slug>/state.json, run setzt dort wieder auf.
Eskalation: Funktion eskaliere(ausloeser, step, auszug) als Platzhalter, die nur eskalation.md schreibt und mit
Exit 10 endet (s8 ersetzt das). hinweis speichert einen Text je Step für den nächsten Versuch. abbrechen schreibt
bericht.md und setzt den Zustand auf abgebrochen.
Der Auftrag an den Tester enthält: titel, auftrag, akzeptanz, schnittstellen, kontext, tests. An den Implementierer
zusätzlich dateien und den Hinweis aus `hinweis`, nie den ganzen Plan.
"""
kontext = ["docs/plaene/harness.md", "tools/harness/plan.py", "tools/harness/opencode.py", "tools/harness/gates.py", "docs/funktionen.md"]
dateien = ["tools/harness/ablauf.py", "tools/harness/harness.py"]
tests = ["backend/tests/test_harness_ablauf.py"]
akzeptanz = [
  "mit Fake-opencode (Skript, das je Agent feste Dateien schreibt) läuft ein Plan mit zwei Wellen bis zum gemergten Branch harness/<slug> durch",
  "Steps einer Welle starten parallel, höchstens MELDI_HARNESS_PARALLEL gleichzeitig",
  "ändert der Fake-Implementierer eine Testdatei, endet der Step nach den Runden mit Eskalation (Exit 10, eskalation.md)",
  "sind die Tests des Testers sofort grün, wird eskaliert",
  "ein zweiter run nach Abbruch setzt beim offenen Step wieder an und wiederholt fertige Steps nicht",
  "ein hinweis erscheint im nächsten Auftrag an den Implementierer",
  "der Auftrag an einen Agent enthält nie den Text anderer Steps",
  "der funktionen.md-Eintrag nennt die neuen Testnamen im Katalogformat",
]
schnittstellen = """
def run(plan_pfad: Path, sitzung: str | None, ab_welle: int = 1, *, root: Path | None = None,
        basis_ref: str = "origin/main", einrichten: Callable[[Path], None] | None = None,
        pruefe: Callable[[Path, str, Step], list[Pruefung]] | None = None,
        pruefe_rot: Callable[[Path, list[str]], Pruefung] | None = None) -> int
    # Exit: 0 fertig, 10 Eskalation, 1 Fehler. root: Repository (Standard: dieses).
    # einrichten(worktree): Standard uv sync + npm ci. pruefe(worktree, basis, step): Standard testschutz, leak,
    # regression aus gates. Tests ersetzen beide, damit sie in einem temporären Git-Repo ohne Backend laufen.
    # Ebenso pruefe_rot(worktree, testdateien) -> Pruefung (Standard gates.tests_rot), Schlüsselwort-Parameter.
    # Scope-Prüfung und Hash der Testdateien bleiben immer echt.
def eskaliere(lauf: Lauf, ausloeser: str, step: str | None, auszug: str) -> int   # s8 ersetzt die Umsetzung
class Lauf: slug, plan, root, branch, zustand (dict), speichere()
"""
```

### Welle 3: Review, PR, Eskalation, Skill (parallel)

```step
id = "s6-review"
welle = 3
haengt_ab = ["s5-ablauf"]
titel = "harness.py review"
auftrag = """
Lege tools/harness/review.py an und definiere dort `BEFEHL = ("review", einrichten)`, harness.py findet den
Unterbefehl darüber selbst (harness.py nicht ändern). Er ruft `claude -p --agent reviewer --model
opus --output-format json --json-schema <schema>` mit Plan und `git diff origin/main...harness/<slug>` auf (Befehl aus
MELDI_HARNESS_CLAUDE, Standard "claude"). Befunde mit schwere "hoch" oder "mittel" gehen gesammelt an den opencode-
Agent fixer, danach Prüfungen wie in s5 (testschutz, leak, regression voll). Zweite Runde: Review nur über den
Korrektur-Diff. Nach 2 Runden mit offenen Befunden eskalieren. Befunde nach .harness/<slug>/review.json.
"""
kontext = ["docs/plaene/harness.md", "tools/harness/ablauf.py", ".claude/agents/reviewer.md"]
dateien = ["tools/harness/review.py"]
tests = ["backend/tests/test_harness_review.py"]
akzeptanz = [
  "mit Fake-claude ohne Befunde endet review ohne fixer-Aufruf",
  "Befunde 'hoch' erreichen den fixer, 'niedrig' nicht",
  "die zweite Runde bekommt nur den Korrektur-Diff",
  "nach 2 Runden mit offenen Befunden wird eskaliert",
]
```

```step
id = "s7-pr"
welle = 3
haengt_ab = ["s5-ablauf"]
titel = "harness.py pr"
auftrag = """
Lege tools/harness/pr.py an und definiere dort `BEFEHL = ("pr", einrichten)`, harness.py findet den
Unterbefehl darüber selbst (harness.py nicht ändern). Ablauf: git push -u origin harness/<slug>, gh pr create
--base main mit Titel aus dem Plan und Body aus: Ziel des Plans, Liste der Steps, neue Einträge in docs/funktionen.md,
geänderte Testinfrastruktur (conftest.py, waechter, addopts, Vitest-Konfiguration, wie CLAUDE.md verlangt), Link auf
den Plan, Attributionszeile. Danach CI verfolgen (gh pr checks --watch). Rot: Log-Auszug des fehlgeschlagenen Jobs
(gh run view --log-failed, letzte 150 Zeilen) an den fixer, Prüfungen, Commit, Push, höchstens 3 Runden, sonst
eskalieren. Nie --label, nie gh pr merge, nie Auto-Merge.
"""
kontext = ["docs/plaene/harness.md", "tools/harness/ablauf.py", ".claude/skills/release/SKILL.md"]
dateien = ["tools/harness/pr.py"]
tests = ["backend/tests/test_harness_pr.py"]
akzeptanz = [
  "mit Fake-gh entsteht ein PR, dessen Body die Steps und die geänderte Testinfrastruktur nennt",
  "keiner der erzeugten Befehle enthält label, merge oder auto",
  "rote CI führt zu einem fixer-Aufruf mit Log-Auszug, nach 3 Runden zur Eskalation",
]
```

```step
id = "s8-eskalation"
welle = 3
haengt_ab = ["s5-ablauf"]
titel = "Eskalation an Opus"
auftrag = """
Lege tools/harness/eskalation.py an und ersetze darin die Umsetzung von eskaliere aus s5 (ablauf.py ruft
eskalation.eskaliere, falls vorhanden). In ablauf.py außerdem: run() setzt den Lauf fort, wenn eskaliere 0 liefert
(Hinweis gesetzt oder Plan geändert): Zustand und Plan neu laden und mit denselben Argumenten weitermachen, statt mit
0 zu enden. Sonst nichts an ablauf.py ändern. Mit Sitzungs-ID:
`claude -p --resume <id> --fork-session --model opus` mit dem Text von eskalation.md und den erlaubten Aktionen aus
„Eskalation“ in docs/plaene/harness.md. Ohne ID: frisches `claude -p --model opus` mit Plan und eskalation.md. Danach
liest eskaliere den Zustand neu: hinweis gesetzt oder Plan geändert (check muss grün sein, sonst abbrechen) → weiter,
abgebrochen → Ende. Höchstens 5 Eskalationen je Lauf, dann abbrechen. Jede Eskalation mit Ergebnis an
.harness/<slug>/eskalationen.md anhängen; deren Inhalt geht in jede weitere Eskalation mit.
"""
kontext = ["docs/plaene/harness.md", "tools/harness/ablauf.py"]
dateien = ["tools/harness/eskalation.py", "tools/harness/ablauf.py"]
tests = ["backend/tests/test_harness_eskalation.py"]
akzeptanz = [
  "mit Sitzungs-ID enthält der Aufruf --resume und --fork-session, ohne nicht",
  "nach einem gesetzten Hinweis läuft der Step weiter",
  "eine Planänderung, die check nicht besteht, bricht den Lauf ab",
  "nach 5 Eskalationen wird abgebrochen",
  "die zweite Eskalation bekommt das Ergebnis der ersten mit",
]
```

```step
id = "s9-skill"
welle = 3
haengt_ab = ["s5-ablauf"]
titel = "Skill /planen und Doku"
auftrag = """
Lege .claude/skills/planen/SKILL.md an (disable-model-invocation: true). Ablauf: Ziel klären, Code über Explore-Subagents
erkunden, alle kritischen Architekturentscheidungen gesammelt abfragen (AskUserQuestion), Plan nach
docs/plaene/<slug>.md im Format aus docs/plaene/harness.md schreiben (Steps so konkret, dass ein mittleres Modell sie
ohne Kontext umsetzt: Signaturen, Dateien, Akzeptanz), `python tools/harness/harness.py check` bis grün, Plan
committen ist nicht nötig (der Lauf nimmt ihn in den Branch auf), Freigabe einholen. Nach Freigabe:
`setsid python tools/harness/harness.py run docs/plaene/<slug>.md --sitzung ${CLAUDE_SESSION_ID} > .harness/<slug>/run.log 2>&1 &`
und dem Nutzer sagen, wie er den Stand sieht (harness.py status). Vorher prüfen, dass ${CLAUDE_SESSION_ID} in Skills
ersetzt wird, sonst die ID anders ermitteln und das im Skill notieren.
Ergänze CLAUDE.md (Befehle: harness.py check/run/status, Struktur: tools/harness/, Stolperfalle: Agents nur in
Worktrees) und docs/entwicklung.md (Abschnitt „Harness“: Rollen, Ablauf, Eskalation, Kosten).
"""
kontext = ["docs/plaene/harness.md", "CLAUDE.md", "docs/entwicklung.md", ".claude/skills/release/SKILL.md"]
dateien = [".claude/skills/planen/SKILL.md", "CLAUDE.md", "docs/entwicklung.md"]
tests = []
ohne_tests = "Nur Skill-Text und Doku; der Ablauf selbst ist in s1 bis s8 getestet"
akzeptanz = [
  "der Skill startet den Lauf erst nach ausdrücklicher Freigabe",
  "CLAUDE.md nennt harness.py check, run und status",
]
```

### Welle 4: Sparsamer laufen (nach dem Lauf von Welle 3 ergänzt)

```step
id = "s10-sparen"
welle = 4
haengt_ab = ["s5-ablauf"]
titel = "Kosten vollständig zählen, Fehlerauszüge kürzen, gleiche Fehler früh eskalieren"
auftrag = """
Drei kleine Änderungen, gemessen am ersten echten Lauf (91 % der Tokens waren Cache-Lesen, die meisten Kosten gingen in
Runden, die denselben Fehler wiederholten):
1. opencode.py: Ergebnis bekommt zusätzlich cache_lesen und cache_schreiben (aus part.tokens.cache.read/write bei
   step_finish, summiert). tokens bleibt wie bisher (input + output + reasoning). ablauf._notiere_kosten schreibt beide
   Werte je Aufruf und als Summe nach kosten.json.
2. gates.regression: Bei Fehlern enthält der Auszug nur das Wesentliche: aus pytest-Ausgaben den Abschnitt ab
   "= FAILURES =" bzw. "= ERRORS =" bis "short test summary info" einschließlich der Zusammenfassung, sonst wie bisher
   die letzten Zeilen. Höchstens 80 Zeilen. Ausgaben des Test-Schutzes, die nur neue Tests auflisten, gehören nicht hinein.
3. ablauf: Liefern die Prüfungen nach einer Runde des Implementierers denselben Auszug wie in der Runde davor
   (Vergleich nach Entfernen von Zeitangaben wie "in 0.28s" und tmp-Pfaden), wird sofort eskaliert
   (Auslöser "Gleicher Fehler zweimal"), statt die restlichen Runden zu verbrauchen.
"""
kontext = ["docs/plaene/harness.md", "tools/harness/opencode.py", "tools/harness/gates.py", "tools/harness/ablauf.py"]
dateien = ["tools/harness/opencode.py", "tools/harness/gates.py", "tools/harness/ablauf.py"]
tests = ["backend/tests/test_harness_sparen.py"]
akzeptanz = [
  "aus einer aufgezeichneten opencode-Ausgabe mit zwei step_finish werden cache_lesen und cache_schreiben summiert",
  "kosten.json enthält je Aufruf und in der Summe cache_lesen und cache_schreiben",
  "bei einer roten pytest-Ausgabe mit vorangestellter Liste neuer Tests enthält der Auszug den FAILURES-Abschnitt und die Zusammenfassung, aber nicht die Liste",
  "ohne FAILURES-Abschnitt bleibt es bei den letzten höchstens 80 Zeilen",
  "zwei Runden mit gleichem Auszug (nur Laufzeit und tmp-Pfad verschieden) führen nach der zweiten Runde zur Eskalation, ohne dritte Runde",
  "zwei Runden mit verschiedenem Auszug führen zu einer dritten Runde",
]
schnittstellen = """
Ergebnis: zusätzlich cache_lesen: int = 0, cache_schreiben: int = 0 (mit Standardwert, bestehende Aufrufer bleiben gültig)
def gates._auszug_regression(text: str) -> str
"""
```

## Änderungen während des Laufs

- 20.12., Bootstrap s3: Agents liegen unter `.opencode/agents/` (V2, Plural), nicht `.opencode/agent/`. Zusätzlich
  gesperrt: Ändern von `.github/`, `.pre-commit-config.yaml`, `tools/testschutz.py`, `tools/mutation_schwellen.json`.
- 20.12., Bootstrap Welle 1: Step-Branches heißen `harness-step/<slug>/<step>`. `harness/<slug>/<step>` geht nicht neben
  dem Lauf-Branch `harness/<slug>` (Git legt Branches als Pfade ab).
- 20.12., vor Welle 2: Schnittstelle von `run` in s5 um `root`, `basis_ref`, `einrichten` und `pruefe` erweitert, damit
  der Ablauf in temporären Repos testbar ist.
- 20.12., Eskalation in Welle 3 (Planfehler): s6 und s7 sollten Unterbefehle in harness.py registrieren, durften die
  Datei aber nicht ändern. Neu: Module melden sich über `BEFEHL = (name, einrichter)` selbst an (harness.py,
  `test_harness_befehle.py`, außerhalb der Steps umgesetzt). s8: run() endete nach jeder Eskalation, auch nach
  einem Hinweis; s8 darf run() dafür ändern. s6 bis s8 neu gestartet, s9 blieb fertig.
- 20.12., nach Welle 3: Welle 4 (`s10-sparen`) ergänzt, aus den Messungen des ersten Laufs.
- 20.12., Review: Opus fand 12 Befunde (7 hoch), darunter `tests_rot` mit dem System-Python (rot war dadurch immer
  erfüllt), fehlende Rechte der Eskalation, Plan nicht im Lauf-Branch, `gh run view` ohne Run-ID. Runde 1 und 2 per
  Fixer behoben. Außerhalb der Steps: Parser für Befunde im JSON-Codeblock (`--json-schema` liefert mit `--agent`
  kein `structured_output`), Edit-Sperre für `tools/regression.py` und `tools/leak_check.py`. Die Eskalation schlug
  zweimal fehl (keine Rechte, dann Prompt von `--allowedTools` verschluckt), der Planer hat übernommen.
