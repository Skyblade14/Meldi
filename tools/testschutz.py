#!/usr/bin/env python3
"""Test-Schutz: Kein Test verschwindet, verliert Prüfungen oder wird still übersprungen.

    python tools/testschutz.py                     gegen den Abzweig von origin/main
    python tools/testschutz.py --basis <commit>    gegen einen bestimmten Stand

Vergleicht die Tests im Arbeitsordner (pytest in backend/tests, Vitest in frontend) mit denen im
Basisstand und schlägt fehl, wenn

- ein Test entfernt oder umbenannt wurde,
- ein Test weniger Prüfungen enthält (assert, expect, pytest.raises),
- ein Test neu übersprungen wird (skip, skipif, xfail, it.skip, it.todo) oder
- irgendwo `.only(` steht (dann liefe nur noch ein Teil der Tests).

Das ist gewollt streng: Tests sind das Sicherheitsnetz gegen unbemerkt kaputte Funktionen. Ist die
Änderung wirklich beabsichtigt, gibt die Projektleitung sie frei, im Pull Request mit dem Label
`tests-entfernt-ok`, lokal mit MELDI_TESTS_ENTFERNEN_OK=1. Der Bericht landet auch in der
Zusammenfassung des GitHub-Laufs ($GITHUB_STEP_SUMMARY).

Zählt grob (Prüfungen pro Test, Vitest per Textsuche), aber immer gleich für Basis und Arbeitsstand.
Nur Standardbibliothek, läuft unter Linux und Windows.
"""

import argparse
import ast
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PYTEST_ORDNER = "backend/tests"
VITEST_ORDNER = ("frontend/src", "frontend/build")
FREIGABE = "MELDI_TESTS_ENTFERNEN_OK"
# Änderungen hier können Tests im Ganzen abschwächen, ohne dass ein einzelner Test schwächer aussieht.
INFRASTRUKTUR = re.compile(r"(^|/)(conftest\.py|pyproject\.toml|vite\.config\.ts|vitest\.config\.ts)$|^tools/regression\.py$")


@dataclass
class Test:
    pruefungen: int
    uebersprungen: int


# --- Quellen: Arbeitsordner oder Git-Stand -------------------------------------------------------


def git(*argumente: str) -> str:
    return subprocess.run(
        ["git", *argumente], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", check=True
    ).stdout


def ist_testdatei(pfad: str) -> bool:
    name = pfad.rsplit("/", 1)[-1]
    if pfad.startswith(PYTEST_ORDNER + "/") and name.startswith("test_") and name.endswith(".py"):
        return True
    return pfad.startswith(VITEST_ORDNER) and name.endswith(".test.ts") and "/node_modules/" not in pfad


def dateien_im_arbeitsordner() -> dict[str, str]:
    ergebnis = {}
    for ordner in (PYTEST_ORDNER, *VITEST_ORDNER):
        for datei in (ROOT / ordner).rglob("*"):
            pfad = datei.relative_to(ROOT).as_posix()
            if datei.is_file() and ist_testdatei(pfad):
                ergebnis[pfad] = datei.read_text(encoding="utf-8")
    return ergebnis


def dateien_im_stand(stand: str) -> dict[str, str]:
    pfade = git("ls-tree", "-r", "--name-only", stand, "--", PYTEST_ORDNER, *VITEST_ORDNER).splitlines()
    return {p: git("show", f"{stand}:{p}") for p in pfade if ist_testdatei(p)}


# --- Tests und Prüfungen zählen ------------------------------------------------------------------


def ist_skip(knoten: ast.AST) -> bool:
    """pytest.mark.skip/skipif/xfail als Dekorator oder pytestmark, pytest.skip()/xfail() im Rumpf."""
    for teil in ast.walk(knoten):
        if isinstance(teil, ast.Attribute) and teil.attr in {"skip", "skipif", "xfail"}:
            return True
    return False


def zaehle_pruefungen(funktion: ast.AST) -> int:
    anzahl = 0
    for teil in ast.walk(funktion):
        if isinstance(teil, ast.Assert):
            anzahl += 1
        elif isinstance(teil, ast.Call):
            f = teil.func
            if (isinstance(f, ast.Name) and f.id == "expect") or (isinstance(f, ast.Attribute) and f.attr == "raises"):
                anzahl += 1
    return anzahl


def pytest_tests(pfad: str, quelltext: str) -> dict[str, Test]:
    baum = ast.parse(quelltext, filename=pfad)
    modul_skip = sum(
        ist_skip(k.value)
        for k in baum.body
        if isinstance(k, ast.Assign) and any(isinstance(z, ast.Name) and z.id == "pytestmark" for z in k.targets)
    )
    tests: dict[str, Test] = {}

    def sammle(koerper: list[ast.stmt], praefix: str, skip_oben: int) -> None:
        for knoten in koerper:
            if isinstance(knoten, ast.ClassDef) and knoten.name.startswith("Test"):
                skip_klasse = skip_oben + sum(ist_skip(d) for d in knoten.decorator_list)
                sammle(knoten.body, f"{praefix}{knoten.name}::", skip_klasse)
            elif isinstance(knoten, (ast.FunctionDef, ast.AsyncFunctionDef)) and knoten.name.startswith("test_"):
                skip = skip_oben + sum(ist_skip(d) for d in knoten.decorator_list)
                skip += sum(ist_skip(t) for t in knoten.body)
                tests[f"{pfad}::{praefix}{knoten.name}"] = Test(zaehle_pruefungen(knoten), skip)

    sammle(baum.body, "", modul_skip)
    return tests


# it("Titel", ...), test('Titel', ...), it.each([...])("Titel", ...), it.skip(...), it.todo(...)
VITEST_AUFRUF = re.compile(
    r"\b(?:it|test)(?P<art>\.skip|\.todo|\.only|\.each\s*\((?:[^()]|\([^()]*\))*\))?\s*\(\s*"
    r"(?P<q>['\"`])(?P<titel>(?:\\.|(?!(?P=q)).)*)(?P=q)",
    re.S,
)
SUITE_SKIP = re.compile(r"\bdescribe\.(?:skip|todo)\s*\(")


def vitest_tests(pfad: str, quelltext: str) -> dict[str, Test]:
    treffer = list(VITEST_AUFRUF.finditer(quelltext))
    datei_skip = len(SUITE_SKIP.findall(quelltext))
    tests: dict[str, Test] = {}
    for i, t in enumerate(treffer):
        # Der Rumpf reicht ungefähr bis zum nächsten Test. Grob, aber für Basis und Arbeitsstand gleich.
        ende = treffer[i + 1].start() if i + 1 < len(treffer) else len(quelltext)
        rumpf = quelltext[t.end() : ende]
        art = t.group("art") or ""
        skip = datei_skip + (art in {".skip", ".todo"})
        schluessel = f"{pfad} › {t.group('titel')}"
        while schluessel in tests:  # gleicher Titel in zwei describe-Blöcken
            schluessel += " ′"
        tests[schluessel] = Test(len(re.findall(r"\bexpect(?:\.\w+)?\s*\(", rumpf)), skip)
    return tests


def alle_tests(dateien: dict[str, str]) -> dict[str, Test]:
    tests: dict[str, Test] = {}
    for pfad, text in sorted(dateien.items()):
        tests.update(pytest_tests(pfad, text) if pfad.endswith(".py") else vitest_tests(pfad, text))
    return tests


def only_stellen(dateien: dict[str, str]) -> list[str]:
    return [
        f"{pfad}:{text.count(chr(10), 0, m.start()) + 1}"
        for pfad, text in sorted(dateien.items())
        if pfad.endswith(".ts")
        for m in re.finditer(r"\b(?:it|test|describe)\.only\s*\(", text)
    ]


# --- Vergleich und Bericht -----------------------------------------------------------------------


def basis_bestimmen(angegeben: str | None) -> str | None:
    if angegeben:
        return git("rev-parse", "--verify", f"{angegeben}^{{commit}}").strip()
    try:
        return git("merge-base", "HEAD", "origin/main").strip()
    except subprocess.CalledProcessError:
        return None


def bereich(test_id: str) -> str:
    if test_id.startswith(f"{PYTEST_ORDNER}/ui/"):
        return "UI (Playwright)"
    return "Backend (pytest)" if test_id.startswith(PYTEST_ORDNER) else "Frontend (Vitest)"


def liste(titel: str, eintraege: list[str]) -> list[str]:
    return [f"\n### {titel} ({len(eintraege)})\n", *(f"- `{e}`" for e in eintraege)] if eintraege else []


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--basis", help="Vergleichsstand (Standard: Abzweig von origin/main)")
    basis = basis_bestimmen(parser.parse_args().basis)

    jetzt_dateien = dateien_im_arbeitsordner()
    jetzt = alle_tests(jetzt_dateien)
    only = only_stellen(jetzt_dateien)
    if basis is None:
        print("Test-Schutz: origin/main nicht gefunden, kein Vergleich (git fetch origin main).")
        return 1 if only else 0
    vorher = alle_tests(dateien_im_stand(basis))

    entfernt = sorted(set(vorher) - set(jetzt))
    neu = sorted(set(jetzt) - set(vorher))
    geschwaecht = sorted(
        f"{t} ({vorher[t].pruefungen} → {jetzt[t].pruefungen} Prüfungen)"
        for t in set(vorher) & set(jetzt)
        if jetzt[t].pruefungen < vorher[t].pruefungen
    )
    uebersprungen = sorted(t for t in set(vorher) & set(jetzt) if jetzt[t].uebersprungen > vorher[t].uebersprungen)
    # Neue Tests mit Bedingung (etwa nur unter Windows) sind erlaubt, aber sichtbar.
    neu_mit_skip = sorted(t for t in neu if jetzt[t].uebersprungen)
    geaendert = git("diff", "--name-only", basis, "--").splitlines() + git(
        "ls-files", "--others", "--exclude-standard"
    ).splitlines()
    infrastruktur = sorted({p for p in geaendert if INFRASTRUKTUR.search(p)})
    katalog_geaendert = "docs/funktionen.md" in geaendert

    zeilen = ["## Test-Schutz", "", f"Vergleich mit `{basis[:10]}`.", "", "| Bereich | vorher | jetzt |", "|---|---:|---:|"]
    for b in ("Backend (pytest)", "UI (Playwright)", "Frontend (Vitest)"):
        zeilen.append(f"| {b} | {sum(bereich(t) == b for t in vorher)} | {sum(bereich(t) == b for t in jetzt)} |")
    zeilen += liste("Entfernt oder umbenannt", entfernt)
    zeilen += liste("Weniger Prüfungen", geschwaecht)
    zeilen += liste("Neu übersprungen", uebersprungen)
    zeilen += liste("`.only` gefunden", only)
    zeilen += liste("Neu", neu)
    zeilen += liste("Neu, aber teilweise übersprungen (Bedingung prüfen)", neu_mit_skip)
    zeilen += liste("Geänderte Testinfrastruktur (bitte ansehen)", infrastruktur)
    if katalog_geaendert:
        zeilen.append("\nDer Funktionskatalog `docs/funktionen.md` wurde geändert (bitte ansehen).")

    verstoesse = bool(entfernt or geschwaecht or uebersprungen or only)
    freigegeben = os.environ.get(FREIGABE, "").strip().lower() in {"1", "true", "ja"}
    if verstoesse and freigegeben:
        zeilen.append("\n**Freigegeben** von der Projektleitung (Label `tests-entfernt-ok`).")
    elif verstoesse:
        zeilen.append(
            "\n**Abgelehnt.** Tests dürfen nur mit Zustimmung der Projektleitung wegfallen oder schwächer werden. "
            "Sie setzt dafür im Pull Request das Label `tests-entfernt-ok` (lokal: "
            f"{FREIGABE}=1). Umbenannt? Dann erscheint der Test oben auch unter „Neu“."
        )
    else:
        zeilen.append("\nKein Test entfernt, geschwächt oder übersprungen.")

    bericht = "\n".join(zeilen) + "\n"
    print(bericht)
    if zusammenfassung := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(zusammenfassung, "a", encoding="utf-8") as f:
            f.write(bericht)
    return 1 if verstoesse and not freigegeben else 0


if __name__ == "__main__":
    sys.exit(main())
