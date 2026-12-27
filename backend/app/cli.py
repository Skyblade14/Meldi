"""Verwaltung per Kommandozeile: `uv run meldi --help`."""

import argparse
import getpass
import sys

import segno

from app import passwort
from app.config import get_settings
from app.db import init_engine, new_session
from app.migrations import upgrade_database
from app.models import Rolle
from app.services import zugang_service
from app.services.auth_service import aktiver_einsatz
from app.services.seed import neuer_einsatz


def cmd_einsatz(args: argparse.Namespace) -> None:
    with new_session() as db:
        e = neuer_einsatz(db, args.bezeichnung)
        print(f"Einsatz #{e.id} „{e.bezeichnung}“ angelegt ({len(e.funktionen)} Funktionen). Vorherige beendet.")


def cmd_demo(_: argparse.Namespace) -> None:
    with new_session() as db:
        if aktiver_einsatz(db) is None:
            neuer_einsatz(db, "Übung")
    print("Demo-Daten: Einsatz „Übung“.")


def cmd_zugang(args: argparse.Namespace) -> None:
    """Für die Entwicklung und die Testskripte. Im Betrieb zeigt das Startfenster die Codes."""
    with new_session() as db:
        einsatz = aktiver_einsatz(db)
        if einsatz is None:
            sys.exit("Kein aktiver Einsatz. Erst `meldi demo` oder `meldi einsatz-neu` ausführen.")
        links = zugang_service.links(zugang_service.sicherstellen(db, einsatz), args.adresse)
    for rolle in zugang_service.ROLLEN:
        print(f"{rolle.value:<11} {links[rolle]}")
    if args.qr:
        print("\nMelder-Code zum Scannen:")
        segno.make(links[Rolle.MELDER], error="m").terminal(compact=True)


def cmd_download_model(args: argparse.Namespace) -> None:
    """Alias für `modell laden`. Nimmt zusätzlich eigene Whisper-Namen (Übergang), für die es keine Prüfsumme gibt."""
    from pathlib import Path

    from app.stt import fabrik, katalog

    settings = get_settings()
    for name in args.models or [fabrik.gewaehltes_modell(settings)]:
        if Path(name).is_dir():
            print(f"{name} ist ein lokaler Modellordner, da gibt es nichts herunterzuladen.")
            continue
        if katalog.finde(name) is not None:
            _modell_laden(name, settings.models_dir)  # Katalogmodelle nur mit Prüfsumme
            continue
        print(f"Lade {name} nach {settings.models_dir} (nicht im Katalog, ohne Prüfsumme) …")
        try:
            fabrik.lade_herunter(name, settings)
        except (fabrik.ModellNichtVerfuegbar, ValueError) as exc:
            sys.exit(f"Modell {name!r} lässt sich nicht herunterladen: {exc}")
    print("Fertig. Für den Einsatzbetrieb MELDI_STT_LOCAL_FILES_ONLY=true setzen.")


def _modell_laden(kennung: str, models_dir) -> None:
    from app.stt import laden

    try:
        laden.lade(kennung, models_dir)
    except laden.LadeFehler as exc:
        sys.exit(f"Fehler: {exc}")


def cmd_modell_laden(args: argparse.Namespace) -> None:
    """Einziger Weg, ein Modell aus dem Katalog zu laden. Stdout: Zeilen `FORTSCHRITT <prozent>` für das Startfenster."""
    _modell_laden(args.kennung, get_settings().models_dir)
    print(f"Fertig: {args.kennung} liegt in {get_settings().models_dir}.")


def cmd_passwort(args: argparse.Namespace) -> None:
    """Kommt ohne Datenbank aus und wirkt sofort, auch wenn der Server läuft."""
    if args.stdin:
        # Bytes statt Text: Unter Windows gälte sonst die Codepage der Konsole, und Umlaute wären still andere Zeichen.
        try:
            neu = sys.stdin.buffer.readline().decode("utf-8-sig").rstrip("\r\n")
        except UnicodeDecodeError:
            sys.exit("Die Eingabe ist kein UTF-8. Ohne --stdin fragt der Befehl das Passwort ab.")
    else:
        neu = getpass.getpass("Neues ELW-Passwort: ")
        if getpass.getpass("Wiederholen: ") != neu:
            sys.exit("Die Eingaben stimmen nicht überein.")
    try:
        passwort.setze(get_settings().data_dir, neu)
    except passwort.PasswortFehler as exc:
        sys.exit(str(exc))
    print("ELW-Passwort gesetzt. Wer mit einem früheren Passwort angemeldet war, ist abgemeldet.")


def cmd_server(_: argparse.Namespace) -> None:
    """Betrieb ohne Startfenster. Die Datenbank öffnet erst der Server, je Einsatz eine eigene."""
    import signal

    from app.starter.aufsicht import Aufsicht

    aufsicht = Aufsicht(get_settings().data_dir)
    for zeichen in (signal.SIGTERM, signal.SIGINT):
        signal.signal(zeichen, lambda *_: aufsicht.beenden())
    sys.exit(aufsicht.lauf())


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="meldi")
    sub = parser.add_subparsers(required=True)

    p = sub.add_parser("einsatz-neu", help="Neuen Einsatz anlegen (beendet den aktuellen)")
    p.add_argument("bezeichnung")
    p.set_defaults(func=cmd_einsatz)

    p = sub.add_parser("demo", help="Übungseinsatz anlegen")
    p.set_defaults(func=cmd_demo)

    p = sub.add_parser("zugang", help="Links mit den Zugangscodes des aktiven Einsatzes ausgeben")
    p.add_argument(
        "--adresse",
        default=get_settings().adresse or "http://localhost:8000",
        help="Basis der Links, z.B. http://localhost:5173 für npm run dev (Standard: MELDI_ADRESSE)",
    )
    p.add_argument("--qr", action="store_true", help="Melder-Link zusätzlich als QR-Code im Terminal")
    p.set_defaults(func=cmd_zugang)

    p = sub.add_parser("passwort", help="ELW-Passwort für weitere ELW-Plätze setzen oder ändern")
    p.add_argument("--stdin", action="store_true", help="Erste Zeile der Standardeingabe (UTF-8) nehmen statt zu fragen")
    p.set_defaults(func=cmd_passwort)

    p = sub.add_parser("server", help="Meldi ohne Startfenster betreiben, Einsätze im Browser unter /verwaltung/")
    p.set_defaults(func=cmd_server)

    p = sub.add_parser("download-model", help="Alias für `modell laden`, nimmt auch eigene Whisper-Namen (ohne Prüfsumme)")
    p.add_argument("models", nargs="*", help="Kennung oder Whisper-Name, Standard: MELDI_STT_MODELL")
    p.set_defaults(func=cmd_download_model)

    p = sub.add_parser("modell", help="Sprachmodelle verwalten")
    modell_sub = p.add_subparsers(required=True)
    p = modell_sub.add_parser("laden", help="Modell aus dem Katalog herunterladen und die Prüfsumme prüfen")
    p.add_argument("kennung", help="Kennung aus dem Katalog, z. B. whisper-turbo oder cohere-2-nano")
    p.set_defaults(func=cmd_modell_laden)

    args = parser.parse_args(argv)
    if args.func not in (cmd_download_model, cmd_modell_laden, cmd_passwort, cmd_server):
        init_engine()
        upgrade_database()
    args.func(args)


if __name__ == "__main__":
    sys.exit(main())
