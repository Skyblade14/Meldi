---
name: umsetzen
description: Einen freigegebenen Plan aus docs/plaene/<slug>.md umsetzen. Der Tester-Subagent schreibt zuerst Integrations- und UI-Tests, die Sitzung setzt um und schreibt Unit-Tests, ein frischer Opus prüft, danach PR und CI. Gedacht für eine neue Sitzung mit Sonnet.
argument-hint: "<slug>"
disable-model-invocation: true
model: sonnet
effort: medium
---

# Umsetzen

Du setzt den Plan selbst um. Subagents gibt es genau zwei: `tester` und `reviewer`. Keine weiteren starten, jeder liest
sich neu ein und kostet entsprechend.

Grundregeln:

- Der Aufruf von `/umsetzen` ist die Freigabe des Plans, einschließlich Push und PR. Merge, Auto-Merge und Labels bleiben
  beim Nutzer.
- Der Plan entscheidet. Fehlt darin eine Entscheidung oder passt er nicht zum Code, **anhalten und den Nutzer fragen**.
  Kleine Abweichungen unter „Änderungen während der Umsetzung“ im Plan notieren.
- Test-Schutz aus `CLAUDE.md`: nie Tests entfernen oder abschwächen, nie `MELDI_TESTS_ENTFERNEN_OK` von dir aus setzen, nie
  das Label `tests-entfernt-ok`.
- Ausgaben knapp halten: gezielt lesen, von Logs nur das Ende.

## 1. Vorbereiten

Plan `docs/plaene/<slug>.md` ganz lesen, sonst nur die dort genannten Stellen. Branch `light/<slug>` von `origin/main`
(vorher `git fetch`). Hat der Haupt-Worktree außer dem Plan noch andere Änderungen oder steht er nicht auf `main`, einen
eigenen Worktree unter `.claude/worktrees/<slug>` anlegen, den Plan dorthin **verschieben** (eine Kopie im Haupt-Worktree
blockiert später den Pull) und dort `uv sync --all-groups` (in `backend/`) und `npm ci --prefer-offline` (in `frontend/`)
ausführen. Den Plan committen. Gibt es den Branch schon, dort weitermachen.

## 2. Tester

Nennt der Plan Tests unter „Integration und UI“, den Subagent `tester` starten, **bevor** es Umsetzung gibt. Auftrag: Pfad
des Plans, Arbeitsverzeichnis, sonst nichts, vor allem keine eigenen Umsetzungsideen. Danach prüfen:

- Nur Testdateien sind geändert (`git status --short`).
- Die neuen Tests schlagen fehl, und zwar weil die Funktion fehlt, nicht wegen Tippfehlern oder falscher Fixtures.
- Jeder dem Tester zugeordnete Akzeptanzpunkt hat einen Test.

Mängel an denselben Tester zurückgeben (`SendMessage`), nicht selbst beheben. Dann **eigener Commit** nur mit diesen Tests
(`Tests: …`) und die Commit-ID merken, das Review braucht sie.

## 3. Umsetzen

Je Schritt des Plans: Unit-Test (rot), Code (grün). Kleinster sinnvoller Diff. Eintrag in `docs/funktionen.md`,
`CHANGELOG.md` bei sichtbaren Änderungen.

**Tests des Testers nicht ändern.** Wirkt einer falsch:

- Technischer Fehler (Fixture, Selektor, Tippfehler), Erwartung bleibt gleich: der Tester korrigiert, eigener Commit.
- Die Erwartung selbst passt nicht: anhalten und den Nutzer fragen.

Klemmt derselbe Fehler nach zwei Versuchen, nicht weiter probieren: Ursache aufschreiben und dem Nutzer `/effort high`
oder `/model opus` vorschlagen.

## 4. Prüfen

`python tools/regression.py <Prüfstufe aus dem Plan>` und `python tools/testschutz.py`, beides grün. Dann committen.

## 5. Review

Subagent `reviewer` starten (frischer Opus). Auftrag: Pfad des Plans, Arbeitsverzeichnis, Basis `origin/main`, die
Commit-ID der Tests. Den Diff liest er selbst, nichts davon in den Auftrag kopieren und keine eigene Bewertung mitgeben.

- `hoch` und `mittel` beheben, bei falschem Verhalten zuerst mit einem Test, der es zeigt. `niedrig` nur, wenn es mit
  wenigen Zeilen erledigt ist.
- Hältst du einen Befund für falsch, am Code begründen und im PR nennen, nicht still übergehen.
- Nachreview nur bei Befunden mit `hoch`: denselben Reviewer mit den behobenen Befunden und der Commit-ID vor der Korrektur
  fortsetzen (`SendMessage`), höchstens einmal. Bleibt etwas mit `hoch` offen, den Nutzer fragen.

Danach Schritt 4 wiederholen.

## 6. PR

Pushen und `gh pr create --body-file` mit: Ziel, Änderungen, Tests, Abweichungen vom Plan, Review (Befunde und was daraus
wurde), Änderungen an der Testinfrastruktur ausdrücklich. CI mit `gh pr checks --watch` abwarten. Rote CI beheben,
höchstens zwei Runden, dann melden. Ist nur `Test-Schutz` rot, weil der Plan eine freigegebene Testentfernung enthält,
dem Nutzer sagen, dass er das Label selbst setzen muss.

Zum Schluss kurz: PR-Link, was fertig ist, was offen ist, Abweichungen vom Plan.
