#!/usr/bin/env python3
"""Harness für Planung, Umsetzung, Review und PR (siehe docs/plaene/harness.md).

Weitere Unterbefehle registrieren sich in BEFEHLE: je Name ein Einrichter, der die Argumente
am Subparser ergänzt und `func` setzt. Nur Standardbibliothek.
"""

import argparse
import sys
from pathlib import Path
from typing import Callable

if __package__:
    from .plan import lade_plan, pruefe_plan
else:  # direkt als Skript gestartet (python tools/harness/harness.py)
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


BEFEHLE: dict[str, Callable[[argparse.ArgumentParser], None]] = {
    "check": einrichten_check,
}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="harness.py", description=__doc__)
    unterbefehle = parser.add_subparsers(dest="befehl", required=True)
    for name, einrichter in BEFEHLE.items():
        einrichter(unterbefehle.add_parser(name))
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (OSError, ValueError) as fehler:
        print(f"Fehler: {fehler}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
