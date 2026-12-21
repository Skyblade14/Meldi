#!/usr/bin/env python3
"""Harness für Planung, Umsetzung, Review und PR (siehe docs/plaene/harness.md).

Unterbefehle stehen in BEFEHLE: je Name ein Einrichter, der die Argumente am Subparser ergänzt und
`func` setzt. Weitere Module in tools/harness/ melden sich selbst an, indem sie
`BEFEHL = ("name", einrichter)` definieren. So muss kein Step diese Datei ändern, und Steps einer
Welle kommen sich nicht in die Quere. Nur Standardbibliothek.
"""

import argparse
import importlib
import sys
from pathlib import Path
from typing import Callable

if __package__:
    from . import ablauf
    from .plan import lade_plan, pruefe_plan
else:  # direkt als Skript gestartet (python tools/harness/harness.py)
    import ablauf
    from plan import lade_plan, pruefe_plan

ROOT = Path(__file__).resolve().parents[2]


def _befehl_check(args: argparse.Namespace) -> int:
    plan = lade_plan(args.plan_pfad)
    fehler = pruefe_plan(plan, ROOT)
    if fehler:
        for text in fehler:
            print(text, file=sys.stderr)
        return 1
    return 0


def einrichten_check(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("plan_pfad", type=Path, help="Pfad der Plan-Markdown-Datei")
    parser.set_defaults(func=_befehl_check)


def _befehl_run(args: argparse.Namespace) -> int:
    return ablauf.run(args.plan_pfad, args.sitzung, args.ab_welle, root=ROOT)


def einrichten_run(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("plan_pfad", type=Path, help="Pfad der Plan-Markdown-Datei")
    parser.add_argument("--sitzung", default=None, help="Sitzungs-ID der Planung für Eskalationen")
    parser.add_argument("--ab-welle", type=int, default=1, help="ab dieser Welle starten")
    parser.set_defaults(func=_befehl_run)


def _befehl_status(args: argparse.Namespace) -> int:
    return ablauf.gib_status(ROOT, args.slug)


def einrichten_status(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("slug", help="Kurzname des Plans")
    parser.set_defaults(func=_befehl_status)


def _befehl_hinweis(args: argparse.Namespace) -> int:
    return ablauf.setze_hinweis(ROOT, args.slug, args.step, args.text)


def einrichten_hinweis(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("slug", help="Kurzname des Plans")
    parser.add_argument("step", help="Step-ID")
    parser.add_argument("text", help="Hinweis für den nächsten Versuch")
    parser.set_defaults(func=_befehl_hinweis)


def _befehl_abbrechen(args: argparse.Namespace) -> int:
    return ablauf.brich_ab(ROOT, args.slug, args.grund)


def einrichten_abbrechen(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("slug", help="Kurzname des Plans")
    parser.add_argument("grund", help="Grund für den Abbruch")
    parser.set_defaults(func=_befehl_abbrechen)


BEFEHLE: dict[str, Callable[[argparse.ArgumentParser], None]] = {
    "check": einrichten_check,
    "run": einrichten_run,
    "status": einrichten_status,
    "hinweis": einrichten_hinweis,
    "abbrechen": einrichten_abbrechen,
}


def lade_erweiterungen(ordner: Path, paket: str | None) -> dict[str, Callable[[argparse.ArgumentParser], None]]:
    """Sammelt `BEFEHL` aus allen Modulen im Ordner, die nicht schon fest eingetragen sind."""
    gefunden: dict[str, Callable[[argparse.ArgumentParser], None]] = {}
    for datei in sorted(ordner.glob("*.py")):
        if datei.stem.startswith("_") or datei.stem in EIGENE_MODULE:
            continue
        modul = importlib.import_module(f".{datei.stem}", paket) if paket else importlib.import_module(datei.stem)
        befehl = getattr(modul, "BEFEHL", None)
        if befehl is None:
            continue
        name, einrichter = befehl
        if name in BEFEHLE or name in gefunden:
            raise ValueError(f"Unterbefehl {name!r} doppelt (in {datei.name})")
        gefunden[name] = einrichter
    return gefunden


EIGENE_MODULE = {"harness", "plan", "ablauf", "opencode", "gates"}


def main(argv: list[str] | None = None) -> int:
    befehle = {**BEFEHLE, **lade_erweiterungen(Path(__file__).resolve().parent, __package__ or None)}
    parser = argparse.ArgumentParser(prog="harness.py", description=__doc__)
    unterbefehle = parser.add_subparsers(dest="befehl", required=True)
    for name, einrichter in befehle.items():
        einrichter(unterbefehle.add_parser(name))
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (OSError, ValueError) as fehler:
        print(f"Fehler: {fehler}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
