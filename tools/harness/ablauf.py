#!/usr/bin/env python3
"""Ablauf der Harness: Wellen, Steps, Zustand und Merge (nur Standardbibliothek).

Führt einen Plan aus docs/plaene/ aus. Jeder Step läuft in einem eigenen Worktree:
Tester schreibt die Tests, Implementierer macht sie grün, danach folgen Prüfungen und
der Eintrag in docs/funktionen.md. Der Zustand steht atomar in .harness/<slug>/state.json.
"""

import ast
import json
import os
import re
import shutil
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Callable

try:
    from . import gates, opencode
    from .plan import Step, lade_plan, pruefe_plan, wellen
except ImportError:  # direkt als Skript oder über harness.py gestartet
    import gates
    import opencode
    from plan import Step, lade_plan, pruefe_plan, wellen

try:
    from . import eskalation as _eskalation
except ImportError:
    try:
        import eskalation as _eskalation
    except ImportError:
        _eskalation = None

STANDARD_TIMEOUT_S = 1200
STANDARD_PARALLEL = 3
MAX_RUNDEN = 3
KATALOG_TRENNER = " · "

_VITEST_TEXT = r"""(?:"((?:[^"\\\n]|\\.)*)"|'((?:[^'\\\n]|\\.)*)'|`((?:[^`\\]|\\.)*)`)"""
_VITEST_AUFRUF = re.compile(r"\b(?:it|test)(?:\.(?:skip|only|todo|concurrent|fails))*\(\s*" + _VITEST_TEXT)
_VITEST_EACH = re.compile(r"\b(?:it|test)(?:\.(?:skip|only|concurrent))*\.each\b")
_NACH_EACH = re.compile(r"\)\s*\(\s*" + _VITEST_TEXT)


def _atomar_schreiben(pfad: Path, text: str) -> None:
    pfad.parent.mkdir(parents=True, exist_ok=True)
    temp = pfad.with_name(f"{pfad.name}.tmp.{os.getpid()}.{threading.get_ident()}")
    temp.write_text(text, encoding="utf-8")
    os.replace(temp, pfad)


def _lade_zustand_optional(root: Path, slug: str) -> dict:
    pfad = root / ".harness" / slug / "state.json"
    if not pfad.is_file():
        return {}
    try:
        daten = json.loads(pfad.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return daten if isinstance(daten, dict) else {}


def _speichere_zustand(root: Path, slug: str, zustand: dict) -> None:
    pfad = root / ".harness" / slug / "state.json"
    _atomar_schreiben(pfad, json.dumps(zustand, ensure_ascii=False, indent=2, sort_keys=True))


class Lauf:
    """Zustand eines Laufs über Wellen und Steps hinweg."""

    def __init__(
        self,
        slug: str,
        plan,
        root: Path,
        branch: str | None = None,
        zustand: dict | None = None,
    ) -> None:
        self.slug = slug
        self.plan = plan
        self.root = Path(root)
        self.branch = branch or f"harness/{slug}"
        self.zustand = zustand if zustand is not None else {}
        self.lock = threading.RLock()
        self.git_lock = threading.Lock()

    @property
    def ordner(self) -> Path:
        return self.root / ".harness" / self.slug

    @property
    def state_pfad(self) -> Path:
        return self.ordner / "state.json"

    def speichere(self) -> None:
        with self.lock:
            _atomar_schreiben(
                self.state_pfad,
                json.dumps(self.zustand, ensure_ascii=False, indent=2, sort_keys=True),
            )


def _git(ordner: Path, *argumente: str, check: bool = True) -> subprocess.CompletedProcess:
    ergebnis = subprocess.run(
        ["git", "-C", str(ordner), *argumente],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if check and ergebnis.returncode != 0:
        text = (ergebnis.stderr or ergebnis.stdout or "").strip()
        raise ValueError(f"git {' '.join(argumente)} fehlgeschlagen: {text}")
    return ergebnis


def _git_ausgabe(ordner: Path, *argumente: str) -> str:
    return _git(ordner, *argumente).stdout.strip()


def _branch_existiert(root: Path, branch: str) -> bool:
    ergebnis = _git(root, "show-ref", "--verify", "--quiet", f"refs/heads/{branch}", check=False)
    return ergebnis.returncode == 0


def _worktree_mit_branch(root: Path, branch: str) -> Path | None:
    ausgabe = _git_ausgabe(root, "worktree", "list", "--porcelain")
    aktuell: Path | None = None
    for zeile in ausgabe.splitlines():
        if zeile.startswith("worktree "):
            aktuell = Path(zeile[len("worktree ") :])
        elif zeile == f"branch refs/heads/{branch}" and aktuell is not None:
            return aktuell
    return None


def _branch_vorbereiten(root: Path, branch: str, basis_ref: str) -> Path:
    vorhanden = _worktree_mit_branch(root, branch)
    if vorhanden is not None:
        return vorhanden
    pfad = root / ".harness" / "wt" / branch.split("/", 1)[-1] / "_lauf"
    if (pfad / ".git").exists():
        return pfad
    if pfad.exists():
        shutil.rmtree(pfad)
    pfad.parent.mkdir(parents=True, exist_ok=True)
    if _branch_existiert(root, branch):
        _git(root, "worktree", "add", str(pfad), branch)
    else:
        _git(root, "worktree", "add", "-b", branch, str(pfad), basis_ref)
    return pfad


def _plan_in_branch(root: Path, worktree: Path, plan_pfad: Path, slug: str) -> None:
    quelle = Path(plan_pfad)
    text = quelle.read_text(encoding="utf-8")
    try:
        ziel_rel = quelle.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        ziel_rel = f"docs/plaene/{slug}.md"
    ziel = worktree / ziel_rel
    if ziel.is_file() and ziel.read_text(encoding="utf-8") == text:
        return
    ziel.parent.mkdir(parents=True, exist_ok=True)
    ziel.write_text(text, encoding="utf-8")
    _git(worktree, "add", ziel_rel)
    if _git_ausgabe(worktree, "status", "--porcelain"):
        _git(worktree, "commit", "-m", f"harness: Plan {slug}")


def _parallel_anzahl() -> int:
    roh = os.environ.get("MELDI_HARNESS_PARALLEL", str(STANDARD_PARALLEL))
    try:
        wert = int(roh)
    except ValueError:
        return STANDARD_PARALLEL
    return max(1, wert)


def _timeout() -> int:
    roh = os.environ.get("MELDI_HARNESS_TIMEOUT", str(STANDARD_TIMEOUT_S))
    try:
        return max(1, int(roh))
    except ValueError:
        return STANDARD_TIMEOUT_S


def _fuehre_aus(befehl: list[str], ordner: Path) -> None:
    ergebnis = subprocess.run(
        befehl,
        cwd=ordner,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if ergebnis.returncode != 0:
        auszug = "\n".join(t for t in (ergebnis.stdout, ergebnis.stderr) if t)[-2000:]
        raise ValueError(f"{' '.join(befehl)} ist in {ordner} gescheitert: {auszug}")


def _einrichten_standard(worktree: Path) -> None:
    backend = worktree / "backend"
    frontend = worktree / "frontend"
    if backend.is_dir():
        _fuehre_aus(["uv", "sync", "--all-groups"], backend)
    if frontend.is_dir():
        npm = shutil.which("npm") or "npm"
        _fuehre_aus([npm, "ci", "--prefer-offline"], frontend)


def _pruefe_standard(worktree: Path, basis: str, step: Step) -> list[gates.Pruefung]:
    geaendert = gates.geaendert(worktree, basis)
    stufe = gates.stufe_fuer(step.pruefung, geaendert)
    return [
        gates.testschutz(worktree, basis),
        gates.leak(worktree, geaendert),
        gates.regression(worktree, stufe),
    ]


def _auftrag_tester(step: Step, hinweis: str = "") -> str:
    teile = [f"# Auftrag: {step.titel} ({step.id})", "", (step.auftrag or "").strip(), ""]
    teile.append("## Akzeptanzkriterien")
    teile.extend(f"- {punkt}" for punkt in (step.akzeptanz or []))
    teile.append("")
    teile.append("## Schnittstellen")
    teile.append((step.schnittstellen or "(keine)").strip())
    teile.append("")
    teile.append("## Kontext (lesen)")
    teile.extend(f"- {pfad}" for pfad in (step.kontext or []))
    teile.append("")
    teile.append("## Testdateien (nur diese ändern oder anlegen)")
    teile.extend(f"- {pfad}" for pfad in (step.tests or []))
    if step.ohne_tests and not step.tests:
        teile.append(f"Keine Tests: {step.ohne_tests}")
    teile.append("")
    if hinweis.strip():
        teile.append("## Hinweis")
        teile.append(hinweis.strip())
        teile.append("")
    return "\n".join(teile)


def _auftrag_implementierer(step: Step, hinweis: str, fehlerauszug: str) -> str:
    teile = [f"# Auftrag: {step.titel} ({step.id})", "", (step.auftrag or "").strip(), ""]
    teile.append("## Akzeptanzkriterien")
    teile.extend(f"- {punkt}" for punkt in (step.akzeptanz or []))
    teile.append("")
    teile.append("## Schnittstellen")
    teile.append((step.schnittstellen or "(keine)").strip())
    teile.append("")
    teile.append("## Kontext (lesen)")
    teile.extend(f"- {pfad}" for pfad in (step.kontext or []))
    teile.append("")
    teile.append("## Testdateien (nicht ändern)")
    teile.extend(f"- {pfad}" for pfad in (step.tests or []))
    teile.append("")
    teile.append("## Dateien (nur diese ändern oder anlegen)")
    teile.extend(f"- {pfad}" for pfad in (step.dateien or []))
    teile.append("")
    if fehlerauszug.strip():
        teile.append("## Fehlerauszug der letzten Prüfung")
        teile.append(fehlerauszug.strip())
        teile.append("")
    if hinweis.strip():
        teile.append("## Hinweis")
        teile.append(hinweis.strip())
        teile.append("")
    return "\n".join(teile)


def _notiere_kosten(lauf: Lauf, step_id: str, agent: str, ergebnis: opencode.Ergebnis) -> None:
    pfad = lauf.ordner / "kosten.json"
    with lauf.lock:
        try:
            daten = json.loads(pfad.read_text(encoding="utf-8")) if pfad.is_file() else {}
        except (OSError, json.JSONDecodeError):
            daten = {}
        if not isinstance(daten, dict):
            daten = {}
        daten["tokens"] = int(daten.get("tokens", 0)) + int(ergebnis.tokens)
        daten["kosten"] = float(daten.get("kosten", 0.0)) + float(ergebnis.kosten)
        daten["cache_lesen"] = int(daten.get("cache_lesen", 0)) + int(ergebnis.cache_lesen)
        daten["cache_schreiben"] = int(daten.get("cache_schreiben", 0)) + int(ergebnis.cache_schreiben)
        aufrufe = daten.get("aufrufe")
        if not isinstance(aufrufe, list):
            aufrufe = []
        aufrufe.append(
            {
                "step": step_id,
                "agent": agent,
                "tokens": ergebnis.tokens,
                "kosten": ergebnis.kosten,
                "dauer_s": ergebnis.dauer_s,
                "ok": ergebnis.ok,
                "timeout": ergebnis.timeout,
                "cache_lesen": ergebnis.cache_lesen,
                "cache_schreiben": ergebnis.cache_schreiben,
            }
        )
        daten["aufrufe"] = aufrufe
        _atomar_schreiben(pfad, json.dumps(daten, ensure_ascii=False, indent=2))


def _rufe_agent(
    lauf: Lauf,
    agent: str,
    auftrag: str,
    worktree: Path,
    step: Step,
    versuch: int,
) -> opencode.Ergebnis:
    logs = lauf.ordner / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    log_pfad = logs / f"{step.id}-{agent}-{versuch}.log"
    modell = step.modell or opencode.STANDARD_MODELL
    ergebnis = opencode.rufe_auf(agent, auftrag, worktree, modell, _timeout(), log_pfad)
    _notiere_kosten(lauf, step.id, agent, ergebnis)
    return ergebnis


def _einzigartig(werte: list[str]) -> list[str]:
    gesehen: set[str] = set()
    ergebnis: list[str] = []
    for wert in werte:
        if wert not in gesehen:
            gesehen.add(wert)
            ergebnis.append(wert)
    return ergebnis


def _pytest_namen(inhalt: str) -> list[str]:
    try:
        baum = ast.parse(inhalt)
    except SyntaxError:
        return []
    funktionen = (ast.FunctionDef, ast.AsyncFunctionDef)
    namen: list[str] = []
    for knoten in baum.body:
        if isinstance(knoten, funktionen) and knoten.name.startswith("test"):
            namen.append(knoten.name)
        elif isinstance(knoten, ast.ClassDef):
            for kind in knoten.body:
                if isinstance(kind, funktionen) and kind.name.startswith("test"):
                    namen.append(f"{knoten.name}::{kind.name}")
    return _einzigartig(namen)


def _match_text(treffer: re.Match) -> str:
    roh = next(gruppe for gruppe in treffer.groups() if gruppe is not None)
    return re.sub(r"\\(.)", r"\1", roh)


def _vitest_titel(inhalt: str) -> list[str]:
    titel = [_match_text(m) for m in _VITEST_AUFRUF.finditer(inhalt)]
    for each in _VITEST_EACH.finditer(inhalt):
        treffer = _NACH_EACH.search(inhalt, each.end())
        if treffer is not None:
            titel.append(_match_text(treffer))
    return _einzigartig(titel)


def _git_datei_inhalt(worktree: Path, basis: str, pfad: str) -> str | None:
    norm = pfad.replace("\\", "/")
    ergebnis = _git(worktree, "show", f"{basis}:{norm}", check=False)
    if ergebnis.returncode != 0:
        return None
    return ergebnis.stdout


def _neue_testnamen(worktree: Path, basis: str, pfad: str) -> list[str]:
    datei = worktree / pfad
    if not datei.is_file():
        return []
    aktuell = datei.read_text(encoding="utf-8")
    alt = _git_datei_inhalt(worktree, basis, pfad)
    if pfad.endswith(".py"):
        namen = _pytest_namen(aktuell)
        vorher = set(_pytest_namen(alt)) if alt is not None else set()
    else:
        namen = _vitest_titel(aktuell)
        vorher = set(_vitest_titel(alt)) if alt is not None else set()
    return [name for name in namen if name not in vorher]


def _codespan(text: str) -> str:
    if "`" not in text:
        return f"`{text}`"
    return f"`` {text} ``"


def _katalog_eintragen(worktree: Path, step: Step, basis: str) -> None:
    if not step.funktionen:
        return
    verweise: list[str] = []
    for pfad in step.tests or []:
        norm = pfad.replace("\\", "/")
        if not (norm.endswith(".py") or norm.endswith(".ts")):
            continue
        for name in _neue_testnamen(worktree, basis, norm):
            if norm.endswith(".py"):
                if not norm.startswith("backend/tests/"):
                    continue
                verweis = f"{norm[len('backend/tests/') :]}::{name}"
            else:
                if not norm.startswith("frontend/"):
                    continue
                verweis = f"{norm[len('frontend/') :]} › {name}"
            if verweis not in verweise:
                verweise.append(verweis)
    if not verweise:
        return
    eintrag = f"- {step.funktionen}{KATALOG_TRENNER}" + ", ".join(_codespan(v) for v in verweise)
    datei = worktree / "docs" / "funktionen.md"
    if not datei.is_file():
        return
    text = datei.read_text(encoding="utf-8")
    zeilen = text.splitlines()
    abschnitt = (step.funktionen_abschnitt or "").strip()
    if abschnitt:
        ueberschrift = f"## {abschnitt}"
        if ueberschrift in zeilen:
            start = zeilen.index(ueberschrift)
            ende = len(zeilen)
            for i in range(start + 1, len(zeilen)):
                if zeilen[i].startswith("## "):
                    ende = i
                    break
            letzte = start
            for i in range(start + 1, ende):
                if zeilen[i].strip():
                    letzte = i
            zeilen.insert(letzte + 1, eintrag)
        else:
            if zeilen and zeilen[-1].strip():
                zeilen.append("")
            zeilen.extend([ueberschrift, "", eintrag])
    else:
        if zeilen and zeilen[-1].strip():
            zeilen.append("")
        zeilen.append(eintrag)
    neu = "\n".join(zeilen) + ("\n" if text.endswith("\n") else "")
    datei.write_text(neu, encoding="utf-8")


def _commit(worktree: Path, step: Step) -> None:
    _git(worktree, "add", "-A")
    if not _git_ausgabe(worktree, "status", "--porcelain"):
        return
    _git(worktree, "commit", "-m", f"harness: {step.id} - {step.titel}")


def _arbeitsbaum(lauf: Lauf, step: Step, basis: str) -> Path:
    pfad = lauf.root / ".harness" / "wt" / lauf.slug / step.id
    zweig = f"harness-step/{lauf.slug}/{step.id}"
    with lauf.git_lock:
        if (pfad / ".git").exists():
            return pfad
        if pfad.exists():
            shutil.rmtree(pfad)
        if _branch_existiert(lauf.root, zweig):
            _git(lauf.root, "worktree", "add", str(pfad), zweig)
        else:
            _git(lauf.root, "worktree", "add", "-b", zweig, str(pfad), basis)
    return pfad


def _eskalation_ergebnis(ausloeser: str, step_id: str, auszug: str) -> dict:
    return {"eskalation": True, "ausloeser": ausloeser, "step": step_id, "auszug": auszug}


_ZEITANGABE = re.compile(r"\bin \d+(?:[.,]\d+)?\s*s\b")
_TMP_PFAD = re.compile(
    r"/tmp/[^\s:]+|/(?:private/)?var/folders/[^\s:]+|[A-Za-z]:\\[^\s:]*\\Temp\\[^\s:]*"
)


def _normalisiere_auszug(auszug: str) -> str:
    ohne_pfade = _TMP_PFAD.sub("<tmp>", auszug)
    return _ZEITANGABE.sub("", ohne_pfade)


def _step_ausfuehren(
    lauf: Lauf,
    step: Step,
    wave_basis: str,
    einrichten: Callable[[Path], None],
    pruefe: Callable[[Path, str, Step], list[gates.Pruefung]],
    pruefe_rot: Callable[[Path, list[str]], gates.Pruefung],
) -> dict | None:
    with lauf.lock:
        eintrag = lauf.zustand.setdefault("steps", {}).setdefault(
            step.id, {"phase": "offen", "runden": 0}
        )
        basis = eintrag.get("basis") or wave_basis
        if "basis" not in eintrag:
            eintrag["basis"] = basis
            lauf.speichere()
        phase = eintrag.get("phase", "offen")

    worktree = _arbeitsbaum(lauf, step, basis)
    if not eintrag.get("eingerichtet"):
        einrichten(worktree)
        with lauf.lock:
            eintrag["eingerichtet"] = True
            lauf.speichere()

    hinweis = ""
    with lauf.lock:
        hinweise = lauf.zustand.get("hinweise")
        if isinstance(hinweise, dict):
            hinweis = str(hinweise.get(step.id, "") or "")

    if phase == "offen":
        if step.tests:
            auftrag = _auftrag_tester(step, hinweis)
            ergebnis = _rufe_agent(lauf, "tester", auftrag, worktree, step, 1)
            if not ergebnis.ok:
                auszug = ergebnis.text or ("Timeout" if ergebnis.timeout else "Agent ohne Ausgabe")
                return _eskalation_ergebnis(
                    "Agent-Timeout" if ergebnis.timeout else "Agent-Fehler (Tester)",
                    step.id,
                    auszug,
                )
            geaendert = gates.geaendert(worktree, basis)
            scope = gates.pruefe_scope(geaendert, list(step.tests))
            if not scope.ok:
                return _eskalation_ergebnis(
                    "Scope des Testers verletzt", step.id, f"{scope.name}:\n{scope.auszug}".strip()
                )
            with lauf.lock:
                eintrag["test_hash"] = gates.hashe(worktree, list(step.tests))
                eintrag["phase"] = "tests_geschrieben"
                lauf.speichere()
                phase = "tests_geschrieben"
        else:
            with lauf.lock:
                eintrag["test_hash"] = {}
                eintrag["phase"] = "tester_fertig"
                lauf.speichere()
                phase = "tester_fertig"

    if phase == "tests_geschrieben":
        if step.tests:
            rot = pruefe_rot(worktree, list(step.tests))
            if not rot.ok:
                return _eskalation_ergebnis(
                    "Tests des Testers nicht rot", step.id, f"{rot.name}:\n{rot.auszug}".strip()
                )
        with lauf.lock:
            if "test_hash" not in eintrag:
                eintrag["test_hash"] = gates.hashe(worktree, list(step.tests or []))
            eintrag["phase"] = "tester_fertig"
            lauf.speichere()
            phase = "tester_fertig"

    letzter_auszug = str(eintrag.get("letzter_auszug", "") or "")
    vergleich_auszug = str(eintrag.get("vergleich_auszug", "") or "")

    while True:
        with lauf.lock:
            runden = int(eintrag.get("runden", 0))
            if runden >= MAX_RUNDEN:
                return _eskalation_ergebnis(
                    "Runden eines Steps aufgebraucht",
                    step.id,
                    letzter_auszug or "Die Prüfungen blieben nach drei Runden rot.",
                )
            runden += 1
            eintrag["runden"] = runden
            lauf.speichere()

        auftrag = _auftrag_implementierer(step, hinweis, letzter_auszug)
        ergebnis = _rufe_agent(lauf, "implementierer", auftrag, worktree, step, runden)
        if not ergebnis.ok:
            auszug = ergebnis.text or ("Timeout" if ergebnis.timeout else "Agent ohne Ausgabe")
            with lauf.lock:
                eintrag["letzter_auszug"] = auszug
                lauf.speichere()
            return _eskalation_ergebnis(
                "Agent-Timeout" if ergebnis.timeout else "Agent-Fehler (Implementierer)",
                step.id,
                auszug,
            )

        geaendert = gates.geaendert(worktree, basis)
        pruefungen: list[gates.Pruefung] = [
            gates.pruefe_scope(geaendert, [*(step.dateien or []), *(step.tests or [])])
        ]
        pruefungen.append(
            gates.pruefe_unveraendert(
                eintrag.get("test_hash", {}), gates.hashe(worktree, list(step.tests or []))
            )
        )
        ergebnisse = pruefe(worktree, basis, step)
        if ergebnisse:
            pruefungen.extend(ergebnisse)
        fehlgeschlagen = [p for p in pruefungen if not p.ok]
        if fehlgeschlagen:
            auszug = "\n\n".join(
                f"{p.name}:\n{p.auszug}".strip() if p.auszug else p.name for p in fehlgeschlagen
            )
            # Strukturelle Verstöße (Scope, geänderte Testdatei) verbrauchen wie bisher die Runden;
            # wiederholte Fehler der Prüfungen selbst eskalieren dagegen sofort.
            pruefungsfehler = any(not p.ok for p in ergebnisse)
            wiederholt = (
                pruefungsfehler
                and bool(vergleich_auszug)
                and _normalisiere_auszug(auszug) == _normalisiere_auszug(vergleich_auszug)
            )
            with lauf.lock:
                eintrag["letzter_auszug"] = auszug
                if not wiederholt:
                    eintrag["vergleich_auszug"] = auszug
                lauf.speichere()
            if wiederholt:
                return _eskalation_ergebnis("Gleicher Fehler zweimal", step.id, auszug)
            vergleich_auszug = auszug
            letzter_auszug = auszug
            continue
        break

    _katalog_eintragen(worktree, step, basis)
    _commit(worktree, step)
    with lauf.lock:
        eintrag["phase"] = "fertig"
        eintrag.pop("letzter_auszug", None)
        eintrag.pop("vergleich_auszug", None)
        hinweise = lauf.zustand.get("hinweise")
        if isinstance(hinweise, dict):
            hinweise.pop(step.id, None)
        lauf.speichere()
    return None


def eskaliere(lauf: Lauf, ausloeser: str, step: str | None, auszug: str) -> int:
    """Delegiert an eskalation.eskaliere; ohne dieses Modul gilt der Platzhalter."""
    if _eskalation is not None and hasattr(_eskalation, "eskaliere"):
        return _eskalation.eskaliere(lauf, ausloeser, step, auszug)
    with lauf.lock:
        lauf.zustand["status"] = "eskaliert"
        lauf.zustand["eskalation"] = {"ausloeser": ausloeser, "step": step, "auszug": auszug}
        lauf.speichere()
    teile = [
        "# Eskalation",
        "",
        f"- Plan: {lauf.slug}",
        f"- Auslöser: {ausloeser}",
        f"- Step: {step or '-'}",
        "",
        "## Auszug",
        "",
        "```",
        (auszug or "").strip(),
        "```",
        "",
    ]
    _atomar_schreiben(lauf.ordner / "eskalation.md", "\n".join(teile))
    print(f"Eskalation ({ausloeser}) beim Step {step or '-'} siehe {lauf.ordner / 'eskalation.md'}",
          file=sys.stderr)
    return 10


def _merge(root: Path, branch: str, titel: str) -> tuple[int, str]:
    ergebnis = subprocess.run(
        ["git", "-C", str(root), "merge", "--no-ff", "--no-edit", "-m", f"harness: {titel}", branch],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    text = "\n".join(t for t in (ergebnis.stdout, ergebnis.stderr) if t)
    return ergebnis.returncode, text


def run(
    plan_pfad: Path,
    sitzung: str | None,
    ab_welle: int = 1,
    *,
    root: Path | None = None,
    basis_ref: str = "origin/main",
    einrichten: Callable[[Path], None] | None = None,
    pruefe: Callable[[Path, str, Step], list[gates.Pruefung]] | None = None,
    pruefe_rot: Callable[[Path, list[str]], gates.Pruefung] | None = None,
) -> int:
    root = Path(root).resolve() if root is not None else Path(__file__).resolve().parents[2]
    plan = lade_plan(Path(plan_pfad))
    fehler = pruefe_plan(plan, root)
    if fehler:
        for text in fehler:
            print(text, file=sys.stderr)
        return 1

    if einrichten is None:
        einrichten = _einrichten_standard
    if pruefe is None:
        pruefe = _pruefe_standard
    if pruefe_rot is None:
        pruefe_rot = gates.tests_rot

    slug = plan.slug
    branch = f"harness/{slug}"
    zustand = _lade_zustand_optional(root, slug)
    if not zustand:
        zustand = {"slug": slug, "branch": branch, "steps": {}, "wellen": {}, "hinweise": {}}
    zustand.setdefault("slug", slug)
    zustand.setdefault("branch", branch)
    zustand.setdefault("steps", {})
    zustand.setdefault("wellen", {})
    zustand.setdefault("hinweise", {})
    zustand["status"] = "laeuft"
    zustand["sitzung"] = sitzung
    for step in plan.steps:
        zustand["steps"].setdefault(step.id, {"phase": "offen", "runden": 0})

    lauf = Lauf(slug, plan, root, branch, zustand)
    lauf.speichere()
    lauf_worktree = _branch_vorbereiten(root, branch, basis_ref)
    _plan_in_branch(root, lauf_worktree, plan_pfad, slug)
    lauf_eingerichtet = False

    def _neu_laden() -> bool:
        nonlocal plan, zustand
        neuer_plan = lade_plan(Path(plan_pfad))
        fehler = pruefe_plan(neuer_plan, root)
        if fehler:
            for text in fehler:
                print(text, file=sys.stderr)
            return False
        neuer_zustand = _lade_zustand_optional(root, slug)
        if not neuer_zustand:
            neuer_zustand = {"slug": slug, "branch": branch, "steps": {}, "wellen": {}, "hinweise": {}}
        neuer_zustand.setdefault("slug", slug)
        neuer_zustand.setdefault("branch", branch)
        neuer_zustand.setdefault("steps", {})
        neuer_zustand.setdefault("wellen", {})
        neuer_zustand.setdefault("hinweise", {})
        neuer_zustand["status"] = "laeuft"
        neuer_zustand["sitzung"] = sitzung
        for step in neuer_plan.steps:
            neuer_zustand["steps"].setdefault(step.id, {"phase": "offen", "runden": 0})
        with lauf.lock:
            lauf.plan = neuer_plan
            lauf.zustand = neuer_zustand
        plan = neuer_plan
        zustand = neuer_zustand
        lauf.speichere()
        return True

    def _eskaliere_und_weiter(ausloeser: str, step_id: str | None, auszug: str) -> int | None:
        rc = eskaliere(lauf, ausloeser, step_id, auszug)
        if rc != 0:
            return rc
        if not _neu_laden():
            return 1
        _plan_in_branch(root, lauf_worktree, plan.pfad, slug)
        return None

    while True:
        neu_starten = False
        for gruppe in wellen(plan):
            welle = gruppe[0].welle
            if not isinstance(welle, int) or welle < ab_welle:
                continue
            if zustand.get("wellen", {}).get(str(welle), {}).get("gemergt"):
                continue
            basis = _git_ausgabe(root, "rev-parse", branch)
            offene = [
                step
                for step in gruppe
                if zustand["steps"].get(step.id, {}).get("phase") != "fertig"
            ]
            eskalation: dict | None = None
            if offene:
                anzahl = min(_parallel_anzahl(), len(offene))
                with ThreadPoolExecutor(max_workers=anzahl) as ausfuehrer:
                    zukunft = {
                        ausfuehrer.submit(
                            _step_ausfuehren, lauf, step, basis, einrichten, pruefe, pruefe_rot
                        ): step
                        for step in offene
                    }
                    for fertig in as_completed(zukunft):
                        ergebnis = fertig.result()
                        if ergebnis and ergebnis.get("eskalation") and eskalation is None:
                            eskalation = ergebnis
            if eskalation is not None:
                ergebnis_rc = _eskaliere_und_weiter(
                    str(eskalation["ausloeser"]),
                    str(eskalation["step"]),
                    str(eskalation.get("auszug", "")),
                )
                if ergebnis_rc is not None:
                    return ergebnis_rc
                neu_starten = True
                break

            if not lauf_eingerichtet:
                einrichten(lauf_worktree)
                lauf_eingerichtet = True

            for step in sorted(gruppe, key=lambda s: s.id):
                if zustand["steps"].get(step.id, {}).get("phase") != "fertig":
                    ergebnis_rc = _eskaliere_und_weiter(
                        "Step nicht abgeschlossen",
                        step.id,
                        "Der Step hat keinen fertigen Stand im Zustand.",
                    )
                    if ergebnis_rc is not None:
                        return ergebnis_rc
                    neu_starten = True
                    break
                step_branch = f"harness-step/{slug}/{step.id}"
                rc, ausgabe = _merge(lauf_worktree, step_branch, f"{step.id} {step.titel}")
                if rc != 0:
                    _git(lauf_worktree, "merge", "--abort", check=False)
                    ergebnis_rc = _eskaliere_und_weiter("Merge-Konflikt", step.id, ausgabe)
                    if ergebnis_rc is not None:
                        return ergebnis_rc
                    neu_starten = True
                    break
            if neu_starten:
                break

            pruefung = gates.regression(lauf_worktree, "voll")
            if not pruefung.ok:
                auszug = f"{pruefung.name}:\n{pruefung.auszug}".strip()
                ergebnis_rc = _eskaliere_und_weiter("Regression (voll) nach dem Merge", None, auszug)
                if ergebnis_rc is not None:
                    return ergebnis_rc
                neu_starten = True
                break

            with lauf.lock:
                zustand.setdefault("wellen", {})[str(welle)] = {"gemergt": True}
                lauf.speichere()

        if neu_starten:
            continue
        break

    with lauf.lock:
        zustand["status"] = "fertig"
        lauf.speichere()
    return 0


def setze_hinweis(root: Path, slug: str, step: str, text: str) -> int:
    root = Path(root).resolve()
    zustand = _lade_zustand_optional(root, slug)
    if not zustand:
        zustand = {"slug": slug, "steps": {}, "wellen": {}, "hinweise": {}}
    hinweise = zustand.setdefault("hinweise", {})
    hinweise[step] = text
    steps = zustand.setdefault("steps", {})
    eintrag = steps.setdefault(step, {"phase": "offen", "runden": 0})
    eintrag["runden"] = 0
    if eintrag.get("phase") == "tests_geschrieben":
        eintrag["phase"] = "offen"
    eintrag.pop("vergleich_auszug", None)
    _speichere_zustand(root, slug, zustand)
    print(f"Hinweis für {slug}/{step} gespeichert.")
    return 0


def brich_ab(root: Path, slug: str, grund: str) -> int:
    root = Path(root).resolve()
    zustand = _lade_zustand_optional(root, slug)
    if not zustand:
        zustand = {"slug": slug, "steps": {}, "wellen": {}, "hinweise": {}}
    zustand["status"] = "abgebrochen"
    zustand["abbruch_grund"] = grund
    _speichere_zustand(root, slug, zustand)

    zeilen = [f"# Bericht: {slug}", "", "Status: abgebrochen", "", "## Grund", "", grund, ""]
    steps = zustand.get("steps")
    if isinstance(steps, dict) and steps:
        zeilen.extend(["## Steps", ""])
        for step_id, daten in sorted(steps.items()):
            phase = daten.get("phase", "offen") if isinstance(daten, dict) else "?"
            zeilen.append(f"- {step_id}: {phase}")
        zeilen.append("")
    _atomar_schreiben(root / ".harness" / slug / "bericht.md", "\n".join(zeilen))
    print(f"Lauf {slug} abgebrochen, Bericht unter .harness/{slug}/bericht.md")
    return 0


def gib_status(root: Path, slug: str) -> int:
    root = Path(root).resolve()
    zustand = _lade_zustand_optional(root, slug)
    if not zustand:
        print(f"Lauf {slug}: kein Zustand gefunden")
        return 0
    print(f"Lauf {slug}: {zustand.get('status', 'unbekannt')}")
    steps = zustand.get("steps")
    if isinstance(steps, dict):
        for step_id, daten in sorted(steps.items()):
            if isinstance(daten, dict):
                phase = daten.get("phase", "offen")
                runden = daten.get("runden", 0)
                print(f"  {step_id}: {phase} (Runden {runden})")
    return 0
