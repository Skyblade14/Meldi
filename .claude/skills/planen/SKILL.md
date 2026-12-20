---
name: planen
description: Ziel klären, Code erkunden, Architekturentscheidungen abfragen und einen prüfbaren Plan nach docs/plaene/<slug>.md schreiben. Startet nach Freigabe den Harness-Lauf, der Tests, Umsetzung, Review und PR übernimmt.
argument-hint: "<Ziel oder Aufgabe in einem Satz>"
disable-model-invocation: true
---

# Planen

Ziel: Ein Plan unter `docs/plaene/<slug>.md`, den `python tools/harness/harness.py check` fehlerfrei liest und aus
dem `harness.py run` ohne weitere Fragen einen geprüften Pull Request baut. Der einzige Haltepunkt ist die Freigabe
des Plans in Schritt 6.

Grundregeln:

- **Erst planen, dann starten.** Den Lauf nie ohne ausdrückliche Freigabe starten, auch nicht, wenn vorher schon
  „mach mal“ gesagt wurde. Vor der Freigabe wird nichts angelegt außer dem Plan.
- Plan-Format und Ablauf stehen in `docs/plaene/harness.md` (Abschnitte „Plan-Format“, „Ablauf“, „Eskalation“).
  Vor dem Schreiben lesen, alle Regeln gelten dort.
- Das Repository ist öffentlich: keine Einsatzdaten, Namen oder Adressen im Plan (`tools/leak_check.py` läuft darüber).
- Regeln aus `CLAUDE.md` gelten auch für den Plan: Datenschutz, Test-Schutz, Abhängigkeitsrichtung, Deutsch.
- Kritische Architekturentscheidungen gehören in den Plan und werden vorher mit dem Nutzer geklärt, nicht vom
  Planer geraten.

## 1. Ziel klären

Mit dem Argument des Nutzers beginnen (fehlt es, danach fragen). In eigenen Worten festhalten: Was soll danach
anders sein, was gehört ausdrücklich nicht dazu, welche bestehenden Abläufe dürfen sich nicht ändern. Offene
Punkte notieren, die eine Architekturentscheidung brauchen.

## 2. Code erkunden

Mehrere `Explore`-Subagents parallel starten, jeder mit einer engen Frage, zum Beispiel:

- Wo wird das betroffene Verhalten heute umgesetzt, welche Dateien und Funktionen sind beteiligt?
- Welche Tests sichern es ab (`backend/tests/`, Vitest, `backend/tests/ui/`), was steht in `docs/funktionen.md`?
- Welche Muster und Schnittstellen gibt es in der Nähe, welchen Regeln unterliegt der Bereich (API, Rechte,
  Datenmodell, Migrationen, Frontend-Komponenten)?
- Welche ähnlichen Pläne unter `docs/plaene/` und welche Stolperfallen in `CLAUDE.md` sind einschlägig?

Ergebnisse sammeln und die Fundstellen selbst nachlesen, bevor sie in den Plan kommen.

## 3. Entscheidungen gesammelt abfragen

Alle kritischen Architekturentscheidungen zuerst sammeln (Datenmodell, Schnittstellen, Verhalten bei Fehlern,
Testebenen, Aufteilung in Wellen, was bewusst offen bleibt). Dann **einmal gesammelt** mit `AskUserQuestion`
stellen, je Frage 2 bis 4 konkrete Optionen mit Empfehlung und kurzer Begründung. Nicht einzeln hintereinander
fragen und nichts fragen, was der Code oder der Auftrag schon beantwortet.

## 4. Plan schreiben

Datei `docs/plaene/<slug>.md` anlegen (`<slug>` kurz, klein, mit Bindestrichen, z. B. `melder-fotos`). Aufbau wie in
`docs/plaene/harness.md`:

- Kopf in Prosa: Ziel, Abgrenzung („Kein Ziel“), Entscheidungen mit Begründung, Stolperfallen.
- Danach je Step ein ```` ```step ````-Block in TOML mit allen Pflichtfeldern (`id` als `s<n>-<kurz>`, `welle`,
  `titel`, `auftrag`, `kontext`, `dateien`, `tests` oder `ohne_tests`, `akzeptanz`) und bei Bedarf `haengt_ab`,
  `schnittstellen`, `pruefung`, `funktionen`, `funktionen_abschnitt`, `modell`.
- Steps so konkret schreiben, dass ein mittleres Modell sie **ohne weiteren Kontext** umsetzt: exakte Dateipfade,
  Signaturen und Datentypen unter `schnittstellen`, Verhalten in `auftrag`, prüfbare Sätze in `akzeptanz`, nur die
  wirklich nötigen Dateien unter `kontext`. Keine vagen Formulierungen wie „sauber integrieren“.
- Geteilte Dateien (`docs/funktionen.md`, `MATRIX` in `test_rechte.py`, `conftest.py`) je Welle genau einem Step
  zuordnen. Überschneidungen von `dateien` oder `tests` innerhalb einer Welle vermeiden. Alembic-Revisions-IDs fest
  im Auftrag vergeben.
- Tests, die einen neuen Ablauf oder Bugfix absichern, gehören in einen Step mit passenden `tests` und `akzeptanz`.
  Reine Doku- oder Konfigurations-Steps tragen `ohne_tests` mit Begründung.
- Fasst ein Step Kernmodule aus `tools/mutation_schwellen.json` an, `pruefung = "mutation"` setzen (oder `voll` /
  `whisper`, wo nötig). Kein Modell mit Präfix `opencode/`.
- Kein `git commit` nötig: Der Lauf nimmt den Plan in den Branch `harness/<slug>` auf.

## 5. Plan prüfen

```bash
python tools/harness/harness.py check docs/plaene/<slug>.md
```

Fehler beheben, bis der Befehl mit Exit 0 endet. Erst dann weiter.

## 6. Freigabe einholen

**STOPP.** Den Plan zeigen (Pfad, Ziel, Entscheidungen, Steps mit Wellen, Aufwand und offene Punkte) und
ausdrücklich fragen, ob der Lauf gestartet werden soll. Ohne klares Ja nicht starten; Änderungswünsche einarbeiten
und erneut `check` laufen lassen.

## 7. Lauf starten

Nach der Freigabe, aus dem Projektordner (Linux-Entwicklungsrechner):

```bash
mkdir -p .harness/<slug>
setsid python tools/harness/harness.py run docs/plaene/<slug>.md --sitzung ${CLAUDE_SESSION_ID} > .harness/<slug>/run.log 2>&1 &
```

**Sitzungs-ID:** Vor dem Start prüfen, ob `${CLAUDE_SESSION_ID}` in diesem Skill-Text durch die echte ID ersetzt
wurde. Steht dort noch wörtlich `${CLAUDE_SESSION_ID}`, ist die Ersetzung nicht aktiv; dann die ID anders
ermitteln:

1. Umgebungsvariable `CLAUDE_SESSION_ID` prüfen (`echo "$CLAUDE_SESSION_ID"`).
2. Sonst die aktuelle Sitzungsdatei unter `~/.claude/projects/` nehmen: neueste `.jsonl`-Datei im Ordner dieses
   Projekts, Dateiname ohne `.jsonl` ist die Sitzungs-ID.
3. Ist keine ID sicher zu ermitteln, den Lauf ohne `--sitzung` starten; eine Eskalation startet dann ein frisches
   Opus mit Plan und `eskalation.md` statt eines Forks der Planungssitzung. Das dem Nutzer sagen.

Danach dem Nutzer den Stand nennen:

```bash
python tools/harness/harness.py status <slug>   # Status, Steps und Runden
```

Weitere Orte: `.harness/<slug>/run.log` (Ausgabe des Laufs), `.harness/<slug>/logs/` (je Agent-Aufruf),
`.harness/<slug>/state.json` (Zustand), `.harness/<slug>/eskalation.md` (bei Eskalation). Bricht der Lauf ab,
weiter mit `status` und dem Log; ein erneutes `run` setzt beim offenen Step wieder auf. Merge und Freigabe des PR
bleiben beim Nutzer.
