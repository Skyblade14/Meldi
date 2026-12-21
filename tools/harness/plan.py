"""Plan-Dateien lesen und prüfen (nur Standardbibliothek).

Ein Plan ist eine Markdown-Datei unter docs/plaene/. Jeder Codeblock mit der Sprache `step`
enthält einen Step als TOML. gelesen wird mit tomllib, geprüft nach dem Abschnitt
„Plan-Format" in docs/plaene/harness.md.
"""

import fnmatch
import json
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

ID_MUSTER = re.compile(r"^s\d+-[a-z0-9][a-z0-9-]*$")
STEP_BLOCK = re.compile(r"^```step[ \t]*\n(.*?)^```[ \t]*$", re.S | re.M)
PRUEFUNGEN = {"schnell", "voll", "whisper", "mutation"}
PFLICHTFELDER = ("id", "welle", "titel", "auftrag", "kontext", "dateien", "tests", "akzeptanz")


@dataclass
class Step:
    id: str = ""
    welle: int | None = None
    titel: str | None = None
    auftrag: str | None = None
    kontext: list[str] | None = None
    dateien: list[str] | None = None
    tests: list[str] | None = None
    akzeptanz: list[str] | None = None
    haengt_ab: list[str] = field(default_factory=list)
    schnittstellen: str = ""
    ohne_tests: str = ""
    pruefung: str = "schnell"
    funktionen: str = ""
    funktionen_abschnitt: str = ""
    modell: str = ""


@dataclass
class Plan:
    slug: str
    pfad: Path
    steps: list[Step]


STEP_FELDER = set(Step.__dataclass_fields__)


def lade_plan(pfad: Path) -> Plan:
    """Liest alle `step`-Blöcke einer Markdown-Datei und liefert den Plan."""
    pfad = Path(pfad)
    text = pfad.read_text(encoding="utf-8")
    steps: list[Step] = []
    for nummer, treffer in enumerate(STEP_BLOCK.finditer(text), start=1):
        try:
            daten = tomllib.loads(treffer.group(1))
        except tomllib.TOMLDecodeError as fehler:
            raise ValueError(f"Step-Block {nummer} in {pfad.name} ist kein gültiges TOML: {fehler}") from fehler
        werte = {k: v for k, v in daten.items() if k in STEP_FELDER}
        steps.append(Step(**werte))
    return Plan(slug=pfad.stem, pfad=pfad, steps=steps)


def _pfad_fehler(roh, feld: str, kennung: str, root: Path) -> list[str]:
    if not isinstance(roh, str) or not roh:
        return [f"{kennung}: {feld}: leerer oder ungültiger Pfad {roh!r}"]

    text = roh.replace("\\", "/")
    teile = PurePosixPath(text).parts

    if PurePosixPath(text).is_absolute() or Path(roh).is_absolute():
        try:
            Pfad = Path(roh).resolve()
            if not Pfad.is_relative_to(Path(root).resolve()):
                return [f"{kennung}: {feld}: Pfad '{roh}' liegt außerhalb des Repositorys"]
        except (OSError, ValueError):
            return [f"{kennung}: {feld}: Pfad '{roh}' liegt außerhalb des Repositorys"]
        # Absolute Pfade sind im Plan nicht vorgesehen, auch wenn sie im Repo liegen.
        return [f"{kennung}: {feld}: Pfad '{roh}' muss relativ zum Repository sein"]

    if ".." in teile:
        return [f"{kennung}: {feld}: Pfad '{roh}' liegt außerhalb des Repositorys"]

    if teile and teile[0] == "data":
        return [f"{kennung}: {feld}: Pfad '{roh}' liegt unter data/"]

    try:
        ziel = (Path(root) / Path(roh)).resolve()
    except (OSError, ValueError):
        return [f"{kennung}: {feld}: Pfad '{roh}' liegt außerhalb des Repositorys"]
    if not ziel.is_relative_to(Path(root).resolve()):
        return [f"{kennung}: {feld}: Pfad '{roh}' liegt außerhalb des Repositorys"]
    return []


def _muster_praefix(muster: str) -> str:
    stellen = [i for i in (muster.find("*"), muster.find("?"), muster.find("[")) if i != -1]
    return muster[: min(stellen)] if stellen else muster


def _muster_ueberschneiden(a: str, b: str) -> bool:
    if a == b:
        return True
    if fnmatch.fnmatchcase(a, b) or fnmatch.fnmatchcase(b, a):
        return True
    if not any(z in a for z in "*?[") and not any(z in b for z in "*?["):
        return a.startswith(b.rstrip("/") + "/") or b.startswith(a.rstrip("/") + "/")
    pa = _muster_praefix(a)
    pb = _muster_praefix(b)
    if not pa or not pb:
        return pa == pb
    return pa.startswith(pb) or pb.startswith(pa)


def _zyklische_knoten(graph: dict[str, list[str]]) -> list[str]:
    zustand: dict[str, int] = {}
    gefunden: list[str] = []

    def besuche(knoten: str) -> None:
        zustand[knoten] = 1
        for abhaengig in graph.get(knoten, []):
            if abhaengig not in graph:
                continue
            if zustand.get(abhaengig, 0) == 0:
                besuche(abhaengig)
            elif zustand.get(abhaengig) == 1:
                if abhaengig not in gefunden:
                    gefunden.append(abhaengig)
        zustand[knoten] = 2

    for knoten in graph:
        if zustand.get(knoten, 0) == 0:
            besuche(knoten)
    return gefunden


def _kernmodule(root: Path) -> list[str]:
    datei = Path(root) / "tools" / "mutation_schwellen.json"
    if not datei.is_file():
        return []
    try:
        daten = json.loads(datei.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    return [k for k in daten if isinstance(k, str)]


def pruefe_plan(plan: Plan, root: Path) -> list[str]:
    """Prüft alle Regeln aus „Plan-Format" und liefert Fehlertexte auf Deutsch."""
    root = Path(root)
    fehler: list[str] = []
    ids = [s.id for s in plan.steps if isinstance(s.id, str) and s.id]

    # Pflichtfelder und Feldwerte je Step
    for step in plan.steps:
        kennung = step.id if isinstance(step.id, str) and step.id else "(ohne id)"
        for feld in PFLICHTFELDER:
            wert = getattr(step, feld)
            if wert is None or (feld != "tests" and wert == "") or (
                feld in {"kontext", "dateien", "akzeptanz"} and wert == []
            ):
                fehler.append(f"{kennung}: Pflichtfeld '{feld}' fehlt")

        if isinstance(step.id, str) and step.id and not ID_MUSTER.match(step.id):
            fehler.append(f"{step.id}: id '{step.id}' folgt nicht dem Format s<n>-<kurz>")

        if step.welle is not None and not (isinstance(step.welle, int) and not isinstance(step.welle, bool) and step.welle >= 1):
            fehler.append(f"{kennung}: welle muss eine ganze Zahl ab 1 sein (ist {step.welle!r})")

        if isinstance(step.modell, str) and step.modell.lower().startswith("opencode/"):
            fehler.append(f"{kennung}: modell '{step.modell}' ist verboten (opencode/* ist kostenlos und nicht erlaubt)")

        if not isinstance(step.pruefung, str) or step.pruefung not in PRUEFUNGEN:
            fehler.append(f"{kennung}: unbekannte pruefung '{step.pruefung}' (erlaubt: {', '.join(sorted(PRUEFUNGEN))})")

        if step.tests == [] and not (isinstance(step.ohne_tests, str) and step.ohne_tests.strip()):
            fehler.append(f"{kennung}: tests ist leer, ohne ohne_tests zu begründen")

        for feld in ("kontext", "dateien", "tests"):
            werte = getattr(step, feld)
            if isinstance(werte, list):
                for pfad in werte:
                    fehler.extend(_pfad_fehler(pfad, feld, kennung, root))

    # Doppelte IDs
    for kennung in sorted(set(ids)):
        anzahl = ids.count(kennung)
        if anzahl > 1:
            fehler.append(f"{kennung}: doppelte id (kommt {anzahl}-mal vor)")

    # Abhängigkeiten, Schnittstellen, Zyklen
    nach_id: dict[str, Step] = {}
    for step in plan.steps:
        if isinstance(step.id, str) and step.id and step.id not in nach_id:
            nach_id[step.id] = step

    graph: dict[str, list[str]] = {}
    for step in plan.steps:
        if not isinstance(step.id, str) or not step.id:
            continue
        kennung = step.id
        abhaengig = step.haengt_ab if isinstance(step.haengt_ab, list) else []
        graph[kennung] = [d for d in abhaengig if isinstance(d, str)]
        for dep in abhaengig:
            if dep not in nach_id:
                fehler.append(f"{kennung}: haengt_ab verweist auf unbekannten Step '{dep}'")
                continue
            ziel = nach_id[dep]
            if isinstance(step.welle, int) and isinstance(ziel.welle, int) and ziel.welle >= step.welle:
                fehler.append(
                    f"{kennung}: haengt_ab '{dep}' liegt nicht in einer früheren Welle "
                    f"(Welle {ziel.welle}, eigene Welle {step.welle})"
                )
            # Setzt ein Folgestep den gesamten Dateiumfang des Vorgängers fort, ist die
            # Dateiliste selbst die Schnittstelle; sonst muss der Vorgänger sie beschreiben.
            gleicher_umfang = (
                isinstance(step.dateien, list)
                and step.dateien
                and step.dateien == ziel.dateien
                and step.tests == ziel.tests
            )
            if not gleicher_umfang and not (
                isinstance(ziel.schnittstellen, str) and ziel.schnittstellen.strip()
            ):
                fehler.append(f"{ziel.id}: schnittstellen fehlt, obwohl {kennung} davon abhängt")

    for kennung in _zyklische_knoten(graph):
        fehler.append(f"{kennung}: Zyklus in haengt_ab")

    # Überschneidungen innerhalb einer Welle
    wellen_gruppen: dict[int, list[Step]] = {}
    for step in plan.steps:
        if isinstance(step.welle, int) and not isinstance(step.welle, bool) and step.welle >= 1:
            wellen_gruppen.setdefault(step.welle, []).append(step)
    for welle, gruppe in sorted(wellen_gruppen.items()):
        for feld in ("dateien", "tests"):
            besitzer: dict[str, str] = {}
            for step in gruppe:
                kennung = step.id or "(ohne id)"
                werte = getattr(step, feld)
                if not isinstance(werte, list):
                    continue
                for pfad in werte:
                    if not isinstance(pfad, str):
                        continue
                    norm = PurePosixPath(pfad.replace("\\", "/")).as_posix()
                    if norm in besitzer:
                        fehler.append(
                            f"Welle {welle}: überschneidende {feld} '{pfad}' in {besitzer[norm]} und {kennung}"
                        )
                    else:
                        besitzer[norm] = kennung
        funktion_steps = [
            step.id or "(ohne id)"
            for step in gruppe
            if isinstance(step.funktionen, str) and step.funktionen.strip()
        ]
        if len(funktion_steps) > 1:
            fehler.append(
                f"Welle {welle}: funktionen nur für einen Step je Welle "
                f"(sonst Konflikt in docs/funktionen.md: {', '.join(funktion_steps)})"
            )
        for i, step_a in enumerate(gruppe):
            for step_b in gruppe[i + 1 :]:
                for feld_a in ("dateien", "tests"):
                    werte_a = getattr(step_a, feld_a)
                    if not isinstance(werte_a, list):
                        continue
                    for feld_b in ("dateien", "tests"):
                        werte_b = getattr(step_b, feld_b)
                        if not isinstance(werte_b, list):
                            continue
                        for pfad_a in werte_a:
                            if not isinstance(pfad_a, str):
                                continue
                            norm_a = PurePosixPath(pfad_a.replace("\\", "/")).as_posix()
                            for pfad_b in werte_b:
                                if not isinstance(pfad_b, str):
                                    continue
                                norm_b = PurePosixPath(pfad_b.replace("\\", "/")).as_posix()
                                if feld_a == feld_b and norm_a == norm_b:
                                    continue
                                if not _muster_ueberschneiden(norm_a, norm_b):
                                    continue
                                kennung_a = step_a.id or "(ohne id)"
                                kennung_b = step_b.id or "(ohne id)"
                                felder = feld_a if feld_a == feld_b else f"{feld_a}/{feld_b}"
                                pfade_text = (
                                    f"'{pfad_a}'"
                                    if norm_a == norm_b
                                    else f"'{pfad_a}' und '{pfad_b}'"
                                )
                                fehler.append(
                                    f"Welle {welle}: überschneidende {felder} {pfade_text} "
                                    f"in {kennung_a} und {kennung_b}"
                                )

    # Kernmodule verlangen mindestens mutation
    kernmodule = _kernmodule(root)
    if kernmodule:
        for step in plan.steps:
            kennung = step.id or "(ohne id)"
            dateien = step.dateien if isinstance(step.dateien, list) else []
            for pfad in dateien:
                if not isinstance(pfad, str):
                    continue
                norm = PurePosixPath(pfad.replace("\\", "/")).as_posix()
                if any(norm == k or fnmatch.fnmatch(norm, k) for k in kernmodule):
                    if step.pruefung != "mutation":
                        fehler.append(
                            f"{kennung}: datei '{pfad}' ist ein Kernmodul, pruefung muss mindestens mutation sein"
                        )
                        break

    return fehler


def wellen(plan: Plan) -> list[list[Step]]:
    """Steps nach Welle gruppiert, aufsteigend nach Welle und innerhalb der Welle nach ID."""
    sortiert = sorted(plan.steps, key=lambda s: (s.welle if isinstance(s.welle, int) else 0, s.id or ""))
    gruppen: list[list[Step]] = []
    for step in sortiert:
        if gruppen and gruppen[-1][0].welle == step.welle:
            gruppen[-1].append(step)
        else:
            gruppen.append([step])
    return gruppen
