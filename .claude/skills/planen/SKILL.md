---
name: planen
description: Ziel klären, Code erkunden, Entscheidungen abfragen und einen Plan nach docs/plaene/<slug>.md schreiben, den danach eine neue Sonnet-Sitzung mit /umsetzen umsetzt. Winzige Änderungen setzt die Sitzung nach Freigabe selbst um.
argument-hint: "<Ziel oder Aufgabe in einem Satz>"
disable-model-invocation: true
---

# Planen

Ergebnis: ein freigegebener Plan unter `docs/plaene/<slug>.md`, den eine **neue Sitzung ohne diesen Kontext** mit
`/umsetzen <slug>` umsetzt. Der Plan ist alles, was sie bekommt.

Grundregeln:

- Vor der Freigabe wird nichts angelegt außer dem Plan, auch nicht, wenn vorher schon „mach mal“ gesagt wurde.
- Das Repository ist öffentlich: keine Einsatzdaten, Namen oder Adressen im Plan.
- `CLAUDE.md` gilt auch für den Plan. Kritische Entscheidungen klärt der Nutzer, sie werden nicht geraten.
- Die Harness (`tools/harness/`) ist eingefroren und wird hier nicht gestartet.

## 1. Ziel klären

Mit dem Argument beginnen (fehlt es, danach fragen). Festhalten: Was ist danach anders, was gehört ausdrücklich nicht
dazu, welche Abläufe dürfen sich nicht ändern?

## 2. Code erkunden

Gezielt selbst nachlesen (`grep`, `sed -n`). `Explore`-Subagents nur, wenn dafür viele Dateien zu durchsuchen sind, jeder
mit einer engen Frage. Klären: betroffene Dateien und Funktionen, vorhandene Tests und Einträge in
`docs/funktionen.md`, Muster in der Nähe, einschlägige Regeln und Stolperfallen aus `CLAUDE.md`.

## 3. Entscheidungen abfragen

Offene Architekturentscheidungen sammeln und **einmal gemeinsam** mit `AskUserQuestion` stellen, je Frage 2 bis 4
Optionen mit Empfehlung. Nichts fragen, was Code oder Auftrag schon beantworten.

## 4. Größe wählen

- **Winzig:** eine Stelle, bis etwa 50 Zeilen Produktivcode, nicht heikel, kein neuer Ablauf. Keine Plandatei: Kurzplan
  im Chat, Freigabe einholen, dann hier selbst umsetzen (Schritt 7).
- **Normal:** ein Plan, ein PR.
- **Groß:** in mehrere Pläne teilen, die nacheinander je einen eigenen PR ergeben. Jeder Stand muss für sich
  funktionieren. Den ersten ausschreiben, die weiteren nur als Liste nennen.

**Heikel** sind: Rechte- und Datenschutzcode (`api/deps.py`, `zugang_service.py`, `ablage.py`, `melder/puffer.ts`,
`melder/sw*.ts`, `shared/zugang.ts`, CSP in `main.py`), Kernmodule aus `tools/mutation_schwellen.json`,
Alembic-Migrationen, `.github/`, Testinfrastruktur (`conftest.py`, `waechter`, `addopts`, Vitest-Konfiguration) und
`tools/testschutz.py`.

## 5. Plan schreiben

`docs/plaene/<slug>.md` (`<slug>` kurz, klein, mit Bindestrichen):

```markdown
# Plan: <Titel>

Stand: <Datum> · Heikel: ja (<was>) | nein · Prüfstufe: schnell | voll | mutation | whisper | modelle

## Ziel
## Kein Ziel
## Entscheidungen          je Entscheidung ein Satz Begründung
## Umsetzung               je Schritt: Datei, was sich ändert, Vorbild im Code (Datei und Funktion)
## Schnittstellen          exakte Signaturen, Endpunkte, Felder, Fehlercodes und Meldungstexte, Testkennungen im UI
## Akzeptanz               nummeriert, je Punkt Eingabe und beobachtbares Ergebnis, auch Fehlerfälle
## Tests
### Integration und UI     schreibt der Tester: Datei und welche Akzeptanzpunkte
### Unit                   schreibt die Umsetzung: Datei und was
## Funktionskatalog        Abschnitt und Text des Eintrags in docs/funktionen.md
## Stolperfallen
## Änderungen während der Umsetzung    (bleibt leer)
```

- **Ins Detail bei allem, was entschieden sein muss**, denn der Tester schreibt gegen die Schnittstellen, bevor es Code
  gibt. Vage Sätze wie „sauber integrieren“ sind Lücken.
- **Keinen fertigen Code** schreiben, er würde zweimal bezahlt. Ausnahme: wenige Zeilen, an denen es wirklich hängt.
- Nur Dateien nennen, die gelesen oder geändert werden müssen, mit Fundstelle.
- Neue Endpunkte: Eintrag in `MATRIX` (`test_rechte.py`) einplanen. Neuer Ablauf: UI-Test. Bugfix: Test, der den Fehler
  zeigt. Alembic-Revisions-ID fest vergeben.
- Prüfstufe: `voll` bei Änderungen am Frontend oder UI-Tests, `mutation` bei Kernmodulen, `whisper` bzw. `modelle` bei
  der Spracherkennung, sonst `schnell`.
- Muss ein bestehender Test entfernt oder anders geprüft werden, steht das ausdrücklich im Plan und der Nutzer stimmt
  bei der Freigabe einzeln zu.

Zum Schluss den Plan einmal lesen wie jemand, der nur ihn kennt, und Lücken schließen. Dann
`python tools/leak_check.py docs/plaene/<slug>.md`.

## 6. Freigabe

**STOPP.** Pfad, Ziel, Entscheidungen, heikel ja/nein und Offenes kurz nennen und nach der Freigabe fragen. Danach dem
Nutzer den Start der Umsetzung nennen, **in einer neuen Sitzung**, damit die Erkundung nicht weiter Tokens kostet:

```bash
claude --model sonnet --effort medium "/umsetzen <slug>"
```

Hier nicht selbst mit der Umsetzung beginnen.

## 7. Nur bei „winzig“: selbst umsetzen

Nach der Freigabe Branch `light/<slug>` von `origin/main` (ist der Haupt-Worktree belegt oder nicht sauber: eigener
Worktree unter `.claude/worktrees/<slug>`). Test zuerst und rot, dann der Code, dann `python tools/regression.py
schnell` (bei Frontend `voll`) und `python tools/testschutz.py`. PR und CI wie in `/umsetzen`, Schritt 6, ohne Review
(im PR vermerken). Wird es größer oder heikel, anhalten und mit Schritt 5 weitermachen.
