#!/usr/bin/env python3
"""Review eines Harness-Laufs: Reviewer (Claude Opus), Fixer (opencode), Nachreview.

Der Reviewer vergleicht Plan und Diff gegen origin/main, liefert Befunde als JSON.
Befunde mit Schwere hoch oder mittel gehen an den Fixer, danach laufen die Prüfungen
wie in s5. Die zweite Runde prüft nur den Korrektur-Diff; bleiben danach Befunde
offen, wird eskaliert.
"""

import json
import re
import os
import subprocess
import sys
from pathlib import Path

try:
    from . import ablauf, gates, opencode
    from .plan import lade_plan
except ImportError:  # direkt als Skript oder über harness.py gestartet
    import ablauf
    import gates
    import opencode
    from plan import lade_plan

ROOT = Path(__file__).resolve().parents[2]
MAX_RUNDEN = 2
BASIS_REF = "origin/main"
SCHWERE_BEHOBEN = {"hoch", "mittel"}

SCHEMA = {
    "type": "object",
    "properties": {
        "befunde": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "datei": {"type": "string"},
                    "zeile": {"type": "integer"},
                    "schwere": {"type": "string", "enum": ["hoch", "mittel", "niedrig"]},
                    "text": {"type": "string"},
                    "vorschlag": {"type": "string"},
                },
                "required": ["datei", "zeile", "schwere", "text", "vorschlag"],
            },
        }
    },
    "required": ["befunde"],
}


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


def _git_text(ordner: Path, *argumente: str) -> str:
    return _git(ordner, *argumente).stdout


def _worktree(root: Path, slug: str, branch: str) -> Path:
    gefunden = ablauf._worktree_mit_branch(root, branch)
    if gefunden is not None:
        return gefunden
    pfad = root / ".harness" / "wt" / slug / "_lauf"
    if (pfad / ".git").exists():
        return pfad
    raise ValueError(f"Kein Worktree für Branch {branch} gefunden")


def _commit(worktree: Path, nachricht: str) -> None:
    _git(worktree, "add", "-A")
    if not _git_text(worktree, "status", "--porcelain").strip():
        return
    _git(
        worktree,
        "-c",
        "user.name=Meldi Harness",
        "-c",
        "user.email=harness@localhost",
        "commit",
        "-m",
        nachricht,
    )


def _review_prompt(plan_text: str, diff_text: str, art: str, offene: list[dict] | None = None) -> str:
    if offene:
        # Nachreview ohne Plan: Runde 1 hat den ganzen Diff gegen den Plan geprüft. Der Plan kostet je Werkzeugaufruf
        # des Reviewers erneut Tokens, gebraucht werden nur die Befunde und die Korrektur.
        return (
            "# Nachreview\n\n"
            "Runde 1 hat den ganzen Diff gegen den Plan geprüft und die folgenden Befunde geliefert. Der Fixer hat sie "
            "bearbeitet. Prüfe nur den Korrektur-Diff: Ist jeder Befund behoben, und bringt der Korrektur-Diff neue "
            "Fehler oder Regelverstöße? Melde zu unverändertem Code nichts Neues. Lies Dateien nur, wenn der Diff "
            "zum Urteilen nicht reicht. Ein nicht behobener Befund wird erneut gemeldet. "
            "Antworte nur mit JSON nach dem vorgegebenen Schema.\n\n"
            "## Befunde der Vorrunde\n\n"
            f"{_befunde_text(offene)}\n\n"
            f"## Diff ({art})\n\n"
            f"```diff\n{diff_text.strip()}\n```\n"
        )
    return (
        "# Review\n\n"
        "Prüfe den folgenden Diff gegen den Plan und die Regeln aus CLAUDE.md. "
        "Antworte nur mit JSON nach dem vorgegebenen Schema.\n\n"
        "## Plan\n\n"
        f"{plan_text.strip()}\n\n"
        f"## Diff ({art})\n\n"
        f"```diff\n{diff_text.strip()}\n```\n"
    )


def _befunde_aus_ausgabe(text: str) -> list[dict]:
    daten = None
    roh = text.strip()
    if roh:
        try:
            daten = json.loads(roh)
        except json.JSONDecodeError:
            for zeile in reversed(roh.splitlines()):
                zeile = zeile.strip()
                if not zeile:
                    continue
                try:
                    daten = json.loads(zeile)
                except json.JSONDecodeError:
                    continue
                break
    if not isinstance(daten, dict):
        raise ValueError("Reviewer-Ausgabe ist kein JSON-Objekt")
    if daten.get("is_error"):
        meldung = daten.get("result") or daten.get("subtype") or "Reviewer meldet einen Fehler"
        raise ValueError(str(meldung))

    objekt = daten.get("structured_output")
    if not isinstance(objekt, dict) or "befunde" not in objekt:
        inhalt = daten.get("result")
        if isinstance(inhalt, str):
            # Mit --agent liefert claude -p kein structured_output, das Modell verpackt das JSON
            # dann oft in einen Codeblock mit Text drumherum.
            block = re.search(r"```(?:json)?\s*(\{.*\})\s*```", inhalt, re.S)
            try:
                objekt = json.loads(block.group(1) if block else inhalt)
            except json.JSONDecodeError as fehler:
                raise ValueError("Reviewer-Ergebnis ist kein gültiges JSON") from fehler
        elif isinstance(inhalt, dict):
            objekt = inhalt
    if not isinstance(objekt, dict) or not isinstance(objekt.get("befunde"), list):
        raise ValueError("Reviewer-Ergebnis enthält keine Liste 'befunde'")
    return [b for b in objekt["befunde"] if isinstance(b, dict)]


def _rufe_reviewer(
    root: Path,
    slug: str,
    worktree: Path,
    plan_text: str,
    diff_text: str,
    art: str,
    runde: int,
    offene: list[dict] | None = None,
) -> list[dict]:
    programm = os.environ.get("MELDI_HARNESS_CLAUDE", "claude")
    befehl = [
        programm,
        "-p",
        "--agent",
        "reviewer",
        "--model",
        "opus",
        "--output-format",
        "json",
        "--json-schema",
        json.dumps(SCHEMA, ensure_ascii=False),
    ]
    prompt = _review_prompt(plan_text, diff_text, art, offene)
    try:
        ergebnis = subprocess.run(
            befehl,
            cwd=worktree,
            input=prompt,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=ablauf._timeout(),
        )
    except subprocess.TimeoutExpired:
        raise ValueError("Reviewer hat das Zeitlimit überschritten")
    logs = root / ".harness" / slug / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    (logs / f"review-{runde}.log").write_text(
        "\n".join(t for t in (ergebnis.stdout, ergebnis.stderr) if t), encoding="utf-8"
    )
    if ergebnis.returncode != 0:
        auszug = "\n".join(t for t in (ergebnis.stdout, ergebnis.stderr) if t)[-2000:]
        raise ValueError(f"Reviewer-Aufruf gescheitert (Exit {ergebnis.returncode}): {auszug}")
    return _befunde_aus_ausgabe(ergebnis.stdout)


def _relevante(befunde: list[dict]) -> list[dict]:
    return [
        b
        for b in befunde
        if isinstance(b.get("schwere"), str) and b["schwere"].strip().lower() in SCHWERE_BEHOBEN
    ]


def _befunde_text(befunde: list[dict]) -> str:
    teile: list[str] = []
    for befund in befunde:
        teile.append(
            f"- {befund.get('schwere', '')}: {befund.get('datei', '')}:{befund.get('zeile', '')}"
        )
        teile.append(f"  Befund: {befund.get('text', '')}")
        vorschlag = befund.get("vorschlag")
        if vorschlag:
            teile.append(f"  Vorschlag: {vorschlag}")
    return "\n".join(teile)


def _fixer_auftrag(befunde: list[dict]) -> str:
    return "\n".join(
        [
            "# Review-Befunde",
            "",
            "Behebe die folgenden Befunde mit kleinstem Diff. Ändere keine Tests, außer ein "
            "Befund verlangt es ausdrücklich, und schwäche sie nie ab.",
            "",
            _befunde_text(befunde),
            "",
        ]
    )


def _pruefungen(worktree: Path) -> list[gates.Pruefung]:
    return [
        gates.testschutz(worktree, BASIS_REF),
        gates.leak(worktree, gates.geaendert(worktree, BASIS_REF)),
        gates.regression(worktree, "voll"),
    ]


def _schreibe_review(pfad: Path, slug: str, runden: list[dict], befunde: list[dict]) -> None:
    daten = {"slug": slug, "runden": runden, "befunde": befunde}
    ablauf._atomar_schreiben(
        pfad, json.dumps(daten, ensure_ascii=False, indent=2, sort_keys=True)
    )


def _eskaliere(root: Path, plan, branch: str, ausloeser: str, auszug: str) -> int:
    slug = plan.slug
    zustand = ablauf._lade_zustand_optional(root, slug)
    if not zustand:
        zustand = {"slug": slug, "branch": branch, "steps": {}, "wellen": {}, "hinweise": {}}
    lauf = ablauf.Lauf(slug, plan, root, branch, zustand)
    rc = ablauf.eskaliere(lauf, ausloeser, None, auszug)
    # Für Review gibt es keinen Step, der mit einem Hinweis weiterlaufen könnte.
    return rc if rc != 0 else 10


def review(plan_pfad: Path, *, root: Path | None = None) -> int:
    root = Path(root).resolve() if root is not None else ROOT
    plan = lade_plan(Path(plan_pfad))
    slug = plan.slug
    branch = f"harness/{slug}"
    worktree = _worktree(root, slug, branch)
    plan_text = plan.pfad.read_text(encoding="utf-8")
    review_pfad = root / ".harness" / slug / "review.json"

    alle_befunde: list[dict] = []
    runden_daten: list[dict] = []
    pruef_fehler: list[str] = []
    diff_voll = _git_text(worktree, "diff", f"{BASIS_REF}...{branch}")
    korrektur_diff = ""
    offen: list[dict] = []

    for runde in range(1, MAX_RUNDEN + 1):
        if runde == 1:
            diff_text, art = diff_voll, "voll"
        else:
            diff_text, art = korrektur_diff, "Korrektur-Diff"
        try:
            befunde = _rufe_reviewer(root, slug, worktree, plan_text, diff_text, art, runde, offen)
        except ValueError as fehler:
            _schreibe_review(review_pfad, slug, runden_daten, alle_befunde)
            return _eskaliere(root, plan, branch, "Review fehlgeschlagen", str(fehler))

        for befund in befunde:
            eintrag = dict(befund)
            eintrag["runde"] = runde
            alle_befunde.append(eintrag)
        runden_daten.append({"runde": runde, "art": art, "befunde": befunde})
        _schreibe_review(review_pfad, slug, runden_daten, alle_befunde)

        offen = _relevante(befunde)
        if not offen:
            if pruef_fehler:
                return _eskaliere(
                    root, plan, branch, "Prüfungen nach Review rot", "\n\n".join(pruef_fehler)
                )
            return 0
        if runde >= MAX_RUNDEN:
            auszug = _befunde_text(offen)
            if pruef_fehler:
                auszug = "\n\n".join([auszug, *pruef_fehler])
            return _eskaliere(
                root, plan, branch, "Review-Befunde nach 2 Runden offen", auszug
            )

        vorher = _git_text(worktree, "rev-parse", "HEAD").strip()
        log_pfad = root / ".harness" / slug / "logs" / f"review-fixer-{runde}.log"
        ergebnis = opencode.rufe_auf(
            "fixer",
            _fixer_auftrag(offen),
            worktree,
            opencode.STANDARD_MODELL,
            ablauf._timeout(),
            log_pfad,
        )
        if not ergebnis.ok:
            auszug = ergebnis.text or ("Timeout" if ergebnis.timeout else "Agent ohne Ausgabe")
            return _eskaliere(root, plan, branch, "Agent-Fehler (Fixer)", auszug)

        _commit(worktree, f"harness: Review-Korrekturen {slug} Runde {runde}")
        pruef_fehler = [
            f"{p.name}:\n{p.auszug}".strip() if p.auszug else p.name
            for p in _pruefungen(worktree)
            if not p.ok
        ]
        korrektur_diff = _git_text(worktree, "diff", f"{vorher}..HEAD")

    return 0


def _befehl_review(args) -> int:
    return review(args.plan_pfad, root=ROOT)


def einrichten(parser) -> None:
    parser.add_argument("plan_pfad", type=Path, help="Pfad der Plan-Markdown-Datei")
    parser.set_defaults(func=_befehl_review)


BEFEHL = ("review", einrichten)
