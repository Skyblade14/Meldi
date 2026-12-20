#!/usr/bin/env python3
"""Prüfungen für einen Harness-Steps (nur Standardbibliothek, läuft unter Linux und Windows).

Alle Prüfungen arbeiten auf einem Worktree und einem Basis-Commit und geben `Pruefung(ok, name, auszug)`
zurück. `auszug` enthält bei Fehlern die letzten 80 Zeilen der Ausgabe.
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

SCHWELLEN = Path(__file__).resolve().parent.parent / "mutation_schwellen.json"
FREIGABE = "MELDI_TESTS_ENTFERNEN_OK"
MAX_ZEILEN = 80


@dataclass
class Pruefung:
    ok: bool
    name: str
    auszug: str = ""


def _auszug(text: str) -> str:
    return "\n".join(text.splitlines()[-MAX_ZEILEN:])


_FAILURES_ZEILE = re.compile(r"^=+\s*(?:FAILURES|ERRORS)\s*=+$")


def _auszug_regression(text: str) -> str:
    """Kürzt eine Regression-Ausgabe auf den pytest-Fehlerabschnitt samt Zusammenfassung."""
    zeilen = text.splitlines()
    start = next((i for i, z in enumerate(zeilen) if _FAILURES_ZEILE.match(z.strip())), None)
    if start is None:
        return _auszug(text)
    ende = len(zeilen)
    zusammenfassung = next(
        (i for i in range(start, len(zeilen)) if "short test summary info" in zeilen[i]), None
    )
    if zusammenfassung is not None:
        ende = zusammenfassung + 1
        while ende < len(zeilen) and zeilen[ende].strip():
            ende += 1
    return "\n".join(zeilen[start:ende][-MAX_ZEILEN:])


def _umgebung() -> dict[str, str]:
    # Der Harness entscheidet nie über eine Freigabe von Test-Entfernungen; auch die Umgebung darf sie nicht
    # durchreichen.
    umgebung = dict(os.environ)
    umgebung.pop(FREIGABE, None)
    umgebung.pop("GITHUB_STEP_SUMMARY", None)
    return umgebung


def _ausfuehren(befehl: list[str], ordner: Path) -> tuple[int, str]:
    ergebnis = subprocess.run(
        befehl,
        cwd=ordner,
        env=_umgebung(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    text = "\n".join(t for t in (ergebnis.stdout, ergebnis.stderr) if t)
    return ergebnis.returncode, text


def _git(worktree: Path, *argumente: str) -> str:
    ergebnis = subprocess.run(
        ["git", *argumente], cwd=worktree, capture_output=True, text=True, encoding="utf-8", check=True
    )
    return ergebnis.stdout


def geaendert(worktree: Path, basis: str) -> list[str]:
    """Alle geänderten, neuen und gelöschten Pfade gegenüber dem Basis-Commit."""
    geaenderte = _git(worktree, "diff", "--name-only", basis, "--").splitlines()
    neue = _git(worktree, "ls-files", "--others", "--exclude-standard").splitlines()
    return sorted({p.strip() for p in (*geaenderte, *neue) if p.strip()})


def _glob_zu_regex(muster: str) -> re.Pattern[str]:
    muster = muster.replace("\\", "/")
    teile: list[str] = []
    i = 0
    while i < len(muster):
        zeichen = muster[i]
        if zeichen == "*":
            if muster[i : i + 2] == "**":
                if muster[i : i + 3] == "**/":
                    teile.append("(?:.*/)?")
                    i += 3
                else:
                    teile.append(".*")
                    i += 2
                continue
            teile.append("[^/]*")
        elif zeichen == "?":
            teile.append("[^/]")
        else:
            teile.append(re.escape(zeichen))
        i += 1
    return re.compile("^" + "".join(teile) + "$")


def pruefe_scope(geaendert: list[str], erlaubt: list[str]) -> Pruefung:
    muster = [_glob_zu_regex(g) for g in erlaubt]
    ausreisser = [
        pfad
        for pfad in geaendert
        if not any(m.match(pfad.replace("\\", "/").lstrip("/")) for m in muster)
    ]
    if not ausreisser:
        return Pruefung(True, "Scope")
    return Pruefung(False, "Scope", _auszug("\n".join(f"außerhalb des Auftrags: {p}" for p in ausreisser)))


def hashe(worktree: Path, pfade: list[str]) -> dict[str, str]:
    ergebnisse: dict[str, str] = {}
    for pfad in pfade:
        datei = worktree / pfad
        if not datei.is_file():
            ergebnisse[pfad] = "<fehlt>"
            continue
        wert = hashlib.sha256()
        with datei.open("rb") as f:
            for block in iter(lambda: f.read(65536), b""):
                wert.update(block)
        ergebnisse[pfad] = wert.hexdigest()
    return ergebnisse


def pruefe_unveraendert(vorher: dict, nachher: dict) -> Pruefung:
    abweichungen: list[str] = []
    for pfad in sorted(set(vorher) | set(nachher)):
        if pfad not in vorher:
            abweichungen.append(f"neu: {pfad}")
        elif pfad not in nachher:
            abweichungen.append(f"entfernt: {pfad}")
        elif vorher[pfad] != nachher[pfad]:
            abweichungen.append(f"geändert: {pfad}")
    if not abweichungen:
        return Pruefung(True, "Testdateien unverändert")
    return Pruefung(False, "Testdateien unverändert", _auszug("\n".join(abweichungen)))


def _relativ(worktree: Path, ordner_name: str, pfad: str) -> str:
    if pfad.startswith(ordner_name + "/"):
        return pfad[len(ordner_name) + 1 :]
    return str((worktree / pfad).resolve())


def tests_rot(worktree: Path, testdateien: list[str]) -> Pruefung:
    py_dateien = [p for p in testdateien if p.endswith(".py")]
    ts_dateien = [p for p in testdateien if not p.endswith(".py")]
    if not testdateien:
        return Pruefung(False, "Tests rot", "keine Testdateien angegeben")

    laeufe: list[tuple[str, list[str], Path]] = []
    if py_dateien:
        backend = worktree / "backend"
        uv = shutil.which("uv")
        if uv is None:
            return Pruefung(False, "Tests rot", "uv nicht gefunden")
        pfade = [_relativ(worktree, "backend", p) for p in py_dateien]
        laeufe.append(("pytest", [uv, "run", "pytest", "-q", *pfade], backend))
    if ts_dateien:
        frontend = worktree / "frontend"
        npm = shutil.which("npm")
        if npm is None:
            return Pruefung(False, "Tests rot", "npm nicht gefunden")
        pfade = [_relativ(worktree, "frontend", p) for p in ts_dateien]
        laeufe.append(("vitest", [npm, "test", "--", *pfade], frontend))

    ausgaben: list[str] = []
    for name, befehl, ordner in laeufe:
        rc, text = _ausfuehren(befehl, ordner)
        if rc != 1:
            ausgaben.append(f"{name}: Tests fehlgeschlagen erwartet, Rückgabewert {rc}\n{text}")
        elif not re.search(r"\b\d+\s+failed\b", text):
            ausgaben.append(
                f"{name}: Rückgabewert 1, aber kein fehlgeschlagener Test in der Ausgabe\n{text}"
            )
    if ausgaben:
        return Pruefung(False, "Tests rot", _auszug("\n".join(ausgaben)))
    return Pruefung(True, "Tests rot")


def testschutz(worktree: Path, basis: str) -> Pruefung:
    skript = worktree / "tools" / "testschutz.py"
    rc, text = _ausfuehren([sys.executable, str(skript), "--basis", basis], worktree)
    if rc == 0:
        return Pruefung(True, "Test-Schutz")
    return Pruefung(False, "Test-Schutz", _auszug(text))


def leak(worktree: Path, dateien: list[str]) -> Pruefung:
    if not dateien:
        return Pruefung(True, "Leak-Prüfung")
    skript = worktree / "tools" / "leak_check.py"
    rc, text = _ausfuehren([sys.executable, str(skript), *dateien], worktree)
    if rc == 0:
        return Pruefung(True, "Leak-Prüfung")
    return Pruefung(False, "Leak-Prüfung", _auszug(text))


def regression(worktree: Path, stufe: str) -> Pruefung:
    skript = worktree / "tools" / "regression.py"
    rc, text = _ausfuehren([sys.executable, str(skript), stufe], worktree)
    if rc == 0:
        return Pruefung(True, f"Regression ({stufe})")
    return Pruefung(False, f"Regression ({stufe})", _auszug_regression(text))


def stufe_fuer(stufe: str, geaendert: list[str]) -> str:
    if stufe == "mutation":
        return "mutation"
    try:
        schwellen = json.loads(SCHWELLEN.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return stufe
    kernmodule = {p.replace("\\", "/") for p in schwellen}
    if any(p.replace("\\", "/") in kernmodule for p in geaendert):
        return "mutation"
    return stufe
