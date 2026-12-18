#!/usr/bin/env python3
"""Mutationstests für den Kern (nur Standardbibliothek): Würden die Tests es merken, wenn dieser Code kaputtginge?

    python tools/mutation.py                      Backend (mutmut) und Frontend (Stryker), Vergleich mit den Schwellen
    python tools/mutation.py --nur backend        nur eine Seite
    python tools/mutation.py --schwellen-anheben  Schwellen auf den aktuellen Stand heben (nie senken)
    python tools/mutation.py --frisch             Zwischenstände verwerfen und alles neu prüfen

Die Werkzeuge verändern den Code an vielen kleinen Stellen (`<` statt `<=`, `True` statt `False`, Zeile weg) und
lassen jedes Mal die Tests laufen. Fällt dabei ein Test um, ist die Mutante „getötet“. Überlebt sie, prüft kein Test
dieses Verhalten.

Wert je Modul = (getötet + Zeitüberschreitung) / alle gewerteten Mutanten, in Prozent.
- Gewertet wird alles außer übersprungenen Mutanten (mutmut: „skipped“, Stryker: „Ignored“) und Mutanten, die gar
  nicht erst kompilieren oder laden (Stryker: „CompileError“, „RuntimeError“).
- Mutanten ohne Tests (mutmut: „no tests“, Stryker: „NoCoverage“) zählen als überlebt, ebenso „suspicious“ und
  nicht geprüfte.
- Äquivalente Mutanten (ändern das Verhalten gar nicht) kennt kein Werkzeug. Sie zählen als überlebt, deshalb liegen
  die Schwellen unter 100 %. Lässt sich eine solche Stelle nicht umschreiben, wird sie im Code ausgenommen:
  `# pragma: no mutate` (Python) bzw. `// Stryker disable next-line <Mutator>: <Grund>` (TypeScript).

Die Schwellen stehen in tools/mutation_schwellen.json, je Modul ein Mindestwert in Prozent. Liegt ein Modul darunter
(mit einem Mutanten Spielraum gegen schwankende Zeitüberschreitungen) oder wird ein Modul mit Schwelle gar
nicht mehr mutiert, endet das Skript mit 1. `--schwellen-anheben` hebt sie auf
den abgerundeten aktuellen Wert, so dass sie nur steigen.

mutmut braucht für einen brauchbaren Lauf `os.fork`, also Linux oder WSL. Stryker läuft überall.
Zwischenstände: backend/mutants/ (mutmut) und frontend/reports/ (Stryker, inkrementell), beide gitignored.
"""

import argparse
import json
import math
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BACKEND = ROOT / "backend"
FRONTEND = ROOT / "frontend"
SCHWELLEN = Path(__file__).resolve().parent / "mutation_schwellen.json"
STRYKER_JSON = FRONTEND / "reports" / "mutation" / "mutation.json"
STRYKER_HTML = FRONTEND / "reports" / "mutation" / "mutation.html"

MUTMUT_GETOETET = {"killed", "timeout", "segfault", "caught by type check"}
MUTMUT_NICHT_GEWERTET = {"skipped"}
STRYKER_GETOETET = {"Killed", "Timeout"}
STRYKER_NICHT_GEWERTET = {"Ignored", "CompileError", "RuntimeError"}

# Zähler je Modul: (getötet, gewertet, überlebt)
Zaehler = dict[str, list[int]]


def ausfuehren(befehl: list[str], ordner: Path) -> int:
    programm = shutil.which(befehl[0])  # unter Windows ist npx eine .cmd-Datei
    if programm is None:
        print(f"{befehl[0]} nicht gefunden", file=sys.stderr)
        return 127
    return subprocess.run([programm, *befehl[1:]], cwd=ordner).returncode


def zaehlen(zaehler: Zaehler, modul: str, status: str, getoetet: set[str], nicht_gewertet: set[str]) -> None:
    if status in nicht_gewertet:
        return
    eintrag = zaehler.setdefault(modul, [0, 0, 0])
    eintrag[1] += 1
    if status in getoetet:
        eintrag[0] += 1
    else:
        eintrag[2] += 1


def backend(frisch: bool) -> Zaehler | None:
    if sys.platform == "win32":
        print("Hinweis: mutmut braucht os.fork und läuft unter Windows nur langsam (spawn). Besser unter WSL.")
    if frisch:
        shutil.rmtree(BACKEND / "mutants", ignore_errors=True)
    if ausfuehren(["uv", "run", "mutmut", "run"], BACKEND) != 0:
        print("mutmut ist nicht durchgelaufen (scheitert schon der Lauf ohne Mutanten?)", file=sys.stderr)
        return None
    uv = shutil.which("uv")
    assert uv is not None
    ausgabe = subprocess.run(
        [uv, "run", "mutmut", "results", "--all", "true"], cwd=BACKEND, capture_output=True, text=True, check=True
    ).stdout
    zaehler: Zaehler = {}
    for zeile in ausgabe.splitlines():
        # Format: "    app.api.deps.x_funktion__mutmut_3: survived" (Methoden: "...xǁKlasseǁmethode__mutmut_1")
        name, trenner, status = zeile.strip().partition(": ")
        if not trenner or "__mutmut_" not in name:
            continue
        modul = "backend/" + name.rsplit(".", 1)[0].replace(".", "/") + ".py"
        zaehlen(zaehler, modul, status.strip(), MUTMUT_GETOETET, MUTMUT_NICHT_GEWERTET)
    return zaehler


def frontend(frisch: bool) -> Zaehler | None:
    if frisch:
        (FRONTEND / "reports" / "stryker-incremental.json").unlink(missing_ok=True)
    if ausfuehren(["npx", "stryker", "run"], FRONTEND) != 0:
        print("Stryker ist nicht durchgelaufen", file=sys.stderr)
        return None
    bericht = json.loads(STRYKER_JSON.read_text(encoding="utf-8"))
    zaehler: Zaehler = {}
    for pfad, datei in bericht["files"].items():
        modul = "frontend/" + (FRONTEND / pfad).resolve().relative_to(FRONTEND).as_posix()
        zaehler.setdefault(modul, [0, 0, 0])
        for mutante in datei["mutants"]:
            zaehlen(zaehler, modul, mutante["status"], STRYKER_GETOETET, STRYKER_NICHT_GEWERTET)
    return zaehler


def wert(getoetet: int, gewertet: int) -> float:
    return 100.0 if gewertet == 0 else 100.0 * getoetet / gewertet


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--nur", choices=["backend", "frontend"])
    parser.add_argument("--schwellen-anheben", action="store_true", help="Schwellen auf den aktuellen Wert heben")
    parser.add_argument("--frisch", action="store_true", help="Zwischenstände verwerfen, alles neu prüfen")
    argumente = parser.parse_args()

    ergebnisse: Zaehler = {}
    laufzeiten: list[tuple[str, float]] = []
    fehlgeschlagen = False
    for seite, lauf in (("backend", backend), ("frontend", frontend)):
        if argumente.nur not in (None, seite):
            continue
        print(f"\n=== Mutationstests {seite} ===", flush=True)
        start = time.monotonic()
        zaehler = lauf(argumente.frisch)
        laufzeiten.append((seite, time.monotonic() - start))
        if zaehler is None:
            fehlgeschlagen = True
        else:
            ergebnisse.update(zaehler)
    if fehlgeschlagen:
        return 2

    schwellen: dict[str, int] = json.loads(SCHWELLEN.read_text(encoding="utf-8")) if SCHWELLEN.exists() else {}
    zu_niedrig: list[str] = []
    print("\n=== Ergebnis ===")
    print(f"{'Modul':<45} {'Wert':>6} {'Schwelle':>8} {'überlebt':>8} {'Mutanten':>8}")
    for modul in sorted(ergebnisse):
        getoetet, gewertet, ueberlebt = ergebnisse[modul]
        aktuell = wert(getoetet, gewertet)
        schwelle = schwellen.get(modul)
        # Ein Mutant Spielraum: Zeitüberschreitungen schwanken zwischen Läufen um etwa einen Mutanten.
        unter = schwelle is not None and wert(getoetet + 1, gewertet) < schwelle
        if unter:
            zu_niedrig.append(modul)
        markierung = "  ZU NIEDRIG" if unter else ""
        schwelle_text = "-" if schwelle is None else f"{schwelle} %"
        print(f"{modul:<45} {aktuell:5.1f} % {schwelle_text:>8} {ueberlebt:>8} {gewertet:>8}{markierung}")
    # Ein Modul mit Schwelle, das nicht mehr mutiert wird (aus der Konfiguration gefallen, umbenannt), fällt auf.
    gelaufen = {seite for seite, _ in laufzeiten}
    for modul in sorted(schwellen):
        if modul.split("/", 1)[0] in gelaufen and modul not in ergebnisse:
            zu_niedrig.append(modul)
            print(f"{modul:<45} {'fehlt':>6} {schwellen[modul]:>6} %  nicht mehr geprüft")
    for seite, sekunden in laufzeiten:
        print(f"Laufzeit {seite}: {sekunden:.0f} s")

    if argumente.schwellen_anheben:
        for modul, (getoetet, gewertet, _) in ergebnisse.items():
            neu = math.floor(wert(getoetet, gewertet))
            schwellen[modul] = max(schwellen.get(modul, 0), neu)  # Sperrklinke: nie senken
        SCHWELLEN.write_text(json.dumps(dict(sorted(schwellen.items())), indent=2, ensure_ascii=False) + "\n",
                             encoding="utf-8")
        print(f"Schwellen gespeichert in {SCHWELLEN.relative_to(ROOT).as_posix()}")

    print("\nÜberlebende Mutanten ansehen:")
    if argumente.nur != "frontend":
        print("  Backend:  cd backend && uv run mutmut results    (dann: uv run mutmut show <name>, oder mutmut browse)")
    if argumente.nur != "backend":
        print(f"  Frontend: {STRYKER_HTML.relative_to(ROOT).as_posix()} im Browser öffnen")

    if zu_niedrig:
        print(f"\nNICHT bestanden, unter der Schwelle oder ungeprüft: {', '.join(zu_niedrig)}")
        return 1
    print("\nBestanden")
    return 0


if __name__ == "__main__":
    sys.exit(main())
