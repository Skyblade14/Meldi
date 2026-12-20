#!/usr/bin/env python3
"""Eskalation an Opus (nur Standardbibliothek).

Schreibt die Eskalation nach .harness/<slug>/eskalation.md, ruft Claude Opus (als Fork der
Planungssitzung, wenn eine Sitzungs-ID bekannt ist) und liest danach Zustand und Plan neu.
Ein gesetzter Hinweis oder eine gültige Planänderung liefert 0 (der Lauf macht weiter),
jeder Abbruch liefert einen Fehlercode. Jede Eskalation wird samt Ergebnis an
.harness/<slug>/eskalationen.md angehängt und geht so in weitere Eskalationen mit.
"""

import os
import subprocess
import sys
from pathlib import Path

MAX_ESKALATIONEN = 5
PROGRAMM_ENV = "MELDI_HARNESS_CLAUDE"
STANDARD_TIMEOUT_S = 3600


def _ablauf():
    try:
        from . import ablauf
    except ImportError:
        import ablauf
    return ablauf


def _timeout() -> int:
    roh = os.environ.get("MELDI_HARNESS_ESKALATION_TIMEOUT", str(STANDARD_TIMEOUT_S))
    try:
        return max(1, int(roh))
    except ValueError:
        return STANDARD_TIMEOUT_S


def _claude_befehl(sitzung: str | None, prompt: str, slug: str) -> list[str]:
    programm = os.environ.get(PROGRAMM_ENV, "claude")
    befehl = [programm, "-p"]
    if sitzung:
        befehl.extend(["--resume", sitzung, "--fork-session"])
    befehl.extend(
        [
            "--model",
            "opus",
            "--allowedTools",
            "Bash(python tools/harness/harness.py hinweis:*)",
            "Bash(python tools/harness/harness.py abbrechen:*)",
            "Bash(python tools/harness/harness.py check:*)",
            f"Edit(docs/plaene/{slug}.md)",
            prompt,
        ]
    )
    return befehl


def _erlaubte_aktionen(slug: str) -> str:
    return "\n".join(
        [
            "## Erlaubte Aktionen",
            "",
            "Du darfst genau eine dieser Aktionen ausführen:",
            "",
            f'- `python tools/harness/harness.py hinweis {slug} <step> "<text>"`: Hinweis für den '
            "nächsten Versuch, setzt die Runden einmal zurück.",
            "- Den Plan (docs/plaene/…) nur für noch offene Steps ändern; `python "
            "tools/harness/harness.py check <plan.md>` muss danach grün sein. Jede Änderung unter "
            "„Änderungen während des Laufs“ am Ende des Plans notieren.",
            f'- `python tools/harness/harness.py abbrechen {slug} "<grund>"`: Lauf beenden, der '
            "Bericht geht nach .harness/<slug>/bericht.md.",
            "",
            "Immer abbrechen statt entscheiden, wenn ein Test entfernt oder abgeschwächt werden "
            "müsste, eine Regel aus CLAUDE.md verletzt würde oder eine Architekturentscheidung "
            "ansteht, die nicht im Plan steht.",
        ]
    )


def _prompt(lauf, sitzung: str | None, eskalation_md: str, plan_text: str) -> str:
    teile: list[str] = []
    if not sitzung:
        teile.extend(["# Plan", "", plan_text.strip(), ""])
    teile.extend([eskalation_md.strip(), "", _erlaubte_aktionen(lauf.slug), ""])
    return "\n".join(teile)


def _eskalation_md(lauf, ausloeser: str, step: str | None, auszug: str, bisher: str) -> str:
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
    if bisher.strip():
        teile.extend(["## Bisherige Eskalationen", "", bisher.strip(), ""])
    return "\n".join(teile)


def _eintrag(nummer: int, ausloeser: str, step: str | None, auszug: str, ergebnis: str) -> str:
    return "\n".join(
        [
            f"## Eskalation {nummer}",
            "",
            f"- Auslöser: {ausloeser}",
            f"- Step: {step or '-'}",
            "",
            "### Auszug",
            "",
            "```",
            (auszug or "").strip(),
            "```",
            "",
            "### Ergebnis",
            "",
            (ergebnis or "(keine Ausgabe)").strip(),
            "",
        ]
    )


def _anhaengen(pfad: Path, text: str, atomar) -> None:
    pfad.parent.mkdir(parents=True, exist_ok=True)
    alt = pfad.read_text(encoding="utf-8") if pfad.is_file() else ""
    if alt and not alt.endswith("\n"):
        alt += "\n"
    if alt:
        alt += "\n"
    atomar(pfad, alt + text.rstrip() + "\n")


def _hinweise(roh) -> dict[str, str]:
    if not isinstance(roh, dict):
        return {}
    return {str(k): str(v) for k, v in roh.items()}


def _hinweis_gesetzt(vorher, nachher) -> bool:
    alt = _hinweise(vorher)
    neu = _hinweise(nachher)
    return neu != alt and any(wert.strip() for wert in neu.values())


def _plan_fehler(ablauf, plan_pfad: Path, root: Path) -> list[str]:
    try:
        plan = ablauf.lade_plan(plan_pfad)
    except (OSError, ValueError) as fehler:
        return [f"Plan nicht lesbar: {fehler}"]
    return ablauf.pruefe_plan(plan, root)


def eskaliere(lauf, ausloeser: str, step: str | None, auszug: str) -> int:
    """Fragt Opus um Rat; 0 heißt weiter (Hinweis oder gültige Planänderung), sonst Ende."""
    ablauf = _ablauf()
    atomar = ablauf._atomar_schreiben

    with lauf.lock:
        zustand = ablauf._lade_zustand_optional(lauf.root, lauf.slug) or lauf.zustand
        lauf.zustand = zustand
        anzahl = int(zustand.get("eskalationen_anzahl", 0) or 0)

    if anzahl >= MAX_ESKALATIONEN:
        grund = f"Obergrenze von {MAX_ESKALATIONEN} Eskalationen erreicht ({ausloeser})"
        ablauf.brich_ab(lauf.root, lauf.slug, grund)
        print(grund, file=sys.stderr)
        return 10

    plan_pfad = Path(lauf.plan.pfad)
    plan_vorher = plan_pfad.read_text(encoding="utf-8")
    verlauf_pfad = lauf.ordner / "eskalationen.md"
    bisher = verlauf_pfad.read_text(encoding="utf-8") if verlauf_pfad.is_file() else ""

    eskalation_md = _eskalation_md(lauf, ausloeser, step, auszug, bisher)
    atomar(lauf.ordner / "eskalation.md", eskalation_md)
    print(
        f"Eskalation ({ausloeser}) beim Step {step or '-'} siehe {lauf.ordner / 'eskalation.md'}",
        file=sys.stderr,
    )

    with lauf.lock:
        zustand["eskalationen_anzahl"] = anzahl + 1
        zustand["status"] = "eskaliert"
        zustand["eskalation"] = {"ausloeser": ausloeser, "step": step, "auszug": auszug}
        lauf.speichere()
        sitzung = zustand.get("sitzung")
        sitzung = str(sitzung) if sitzung else None
        hinweise_vorher = zustand.get("hinweise")

    prompt = _prompt(lauf, sitzung, eskalation_md, plan_vorher)
    timeout = False
    try:
        prozess = subprocess.run(
            _claude_befehl(sitzung, prompt, lauf.slug),
            cwd=str(lauf.root),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=_timeout(),
        )
        rc_prozess = prozess.returncode
        stdout = (prozess.stdout or "").strip()
        stderr = (prozess.stderr or "").strip()
    except subprocess.TimeoutExpired:
        timeout = True
        rc_prozess = -1
        stdout = ""
        stderr = "Timeout der Eskalation"
    except OSError as fehler:
        rc_prozess = -1
        stdout = ""
        stderr = f"claude konnte nicht gestartet werden: {fehler}"

    ergebnis_text = stdout
    if stderr:
        ergebnis_text = f"{stdout}\n{stderr}".strip() if stdout else stderr
    if not ergebnis_text:
        ergebnis_text = f"Exit-Code {rc_prozess}"

    with lauf.lock:
        neu = ablauf._lade_zustand_optional(lauf.root, lauf.slug) or {}
    plan_nachher = plan_pfad.read_text(encoding="utf-8")
    plan_geaendert = plan_nachher != plan_vorher

    fehler_texte: list[str] = []
    abbruch_grund: str | None = None
    weiter = False

    if timeout or rc_prozess != 0:
        abbruch_grund = "Timeout der Eskalation" if timeout else f"claude ist gescheitert (Exit-Code {rc_prozess})"
    elif neu.get("status") == "abgebrochen":
        abbruch_grund = str(neu.get("abbruch_grund") or "Eskalation abgebrochen")
    else:
        if plan_geaendert:
            fehler_texte = _plan_fehler(ablauf, plan_pfad, lauf.root)
            if fehler_texte:
                abbruch_grund = "Plan nach Eskalation ungültig"
                for text in fehler_texte:
                    print(text, file=sys.stderr)
            else:
                weiter = True
        if abbruch_grund is None and not weiter:
            if _hinweis_gesetzt(hinweise_vorher, neu.get("hinweise")):
                weiter = True
            else:
                abbruch_grund = "Eskalation hat weder Hinweis noch gültige Planänderung noch Abbruch geliefert"

    _anhaengen(
        verlauf_pfad,
        _eintrag(anzahl + 1, ausloeser, step, auszug, ergebnis_text),
        atomar,
    )

    if weiter:
        with lauf.lock:
            lauf.zustand = neu if neu else lauf.zustand
        return 0

    if abbruch_grund and neu.get("status") != "abgebrochen":
        ablauf.brich_ab(lauf.root, lauf.slug, abbruch_grund)
    print(f"Eskalation beendet den Lauf: {abbruch_grund}", file=sys.stderr)
    return 10
