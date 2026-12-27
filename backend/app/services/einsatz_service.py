"""Einsätze im Browser verwalten (`meldi server`): auflisten, anlegen, fortsetzen, beenden.

Hier wechselt nichts den laufenden Einsatz. Die Funktionen bereiten Ordner und `server.json` vor, danach startet der
Server neu, und die Aufsicht (`starter/aufsicht.py`) startet ihn mit dem neuen Einsatz.
"""

import contextlib
from dataclasses import dataclass
from datetime import datetime
from itertools import count
from pathlib import Path

from app.config import get_settings
from app.services import ablage
from app.starter import einstellungen, ordner, serverstand
from app.starter.ordner import EinsatzInfo, OrdnerArt, Startauftrag
from app.starter.serverstand import Serverstand


class EinsatzFehler(Exception):
    """Der Text geht an das ELW."""


class NichtGefunden(EinsatzFehler):
    pass


class Konflikt(EinsatzFehler):
    pass


class NichtErreichbar(EinsatzFehler):
    pass


ORDNER_FEHLT = "Der Ordner dieses Einsatzes ist nicht erreichbar."


@dataclass(frozen=True)
class Hauptordner:
    """`pfad` None und `erreichbar`: Es ist keiner eingestellt, Einsätze liegen lokal."""

    pfad: Path | None
    erreichbar: bool


def laufende_kennung() -> str | None:
    return get_settings().einsatz_kennung or None


def hauptordner() -> Hauptordner:
    try:
        pfad = einstellungen.lade_hauptordner(get_settings().data_dir)
    except einstellungen.EinstellungFehler:  # im Betrieb verstellt: nicht still lokal ablegen
        return Hauptordner(None, False)
    return Hauptordner(pfad, pfad is None or ordner.mit_frist(pfad.is_dir) is True)


def liste(haupt: Hauptordner) -> list[EinsatzInfo]:
    # Eine tote NAS soll nicht je Einsatz einzeln die Frist kosten.
    tot = {haupt.pfad} if haupt.pfad is not None and not haupt.erreichbar else set()

    def ordner_da(pfad: Path, kennung: str) -> bool:
        if pfad.parent in tot:
            return False
        da = ordner.mit_frist(lambda: ordner.kennung_vorhanden(pfad, kennung))
        if da is None:
            tot.add(pfad.parent)
        return da is True

    return ordner.bekannte_einsaetze(get_settings().data_dir, ordner_da)


def _neuer_ordner(bezeichnung: str, lokal: bool) -> Path:
    """Legt einen leeren Ordner an. Den Hauptordner nie: Fehlt er, ist wohl die NAS nicht eingehängt."""
    haupt = hauptordner()
    if lokal or (haupt.pfad is None and haupt.erreichbar):
        basis = get_settings().data_dir / "akten"
        basis.mkdir(parents=True, exist_ok=True)
    elif haupt.pfad is None or not haupt.erreichbar:
        raise NichtErreichbar("Der Hauptordner ist nicht erreichbar. NAS prüfen oder lokal anlegen.")
    else:
        basis = haupt.pfad
    name = f"{datetime.now():%Y-%m-%d_%H%M}_{ablage.ordnername(bezeichnung)}"
    for nr in count(1):
        ziel = basis / (name if nr == 1 else f"{name}_{nr}")
        with contextlib.suppress(FileExistsError):
            ziel.mkdir()
            return ziel
    raise AssertionError("unerreichbar")


@contextlib.contextmanager
def _schreibfehler():
    try:
        yield
    except OSError as exc:
        raise NichtErreichbar("Der Ordner lässt sich nicht anlegen oder beschreiben.") from exc


def _uebergib(auftrag: Startauftrag) -> str:
    # Ein früher gescheiterter Neuaufbau wird nachgeholt. Fertige Nachrichten fasst er nicht an.
    neu_aufbauen = auftrag.neu_aufbauen or ordner.neuaufbau_offen(get_settings().data_dir, auftrag.kennung)
    serverstand.schreibe(get_settings().data_dir, Serverstand(auftrag.kennung, neu_aufbauen))
    return auftrag.kennung


def anlegen(bezeichnung: str, lokal: bool) -> str:
    with _schreibfehler():
        ziel = _neuer_ordner(bezeichnung, lokal)
        return _uebergib(ordner.neuer_einsatz(get_settings().data_dir, ziel, bezeichnung))


def fortsetzen(kennung: str, neuer_ordner: bool, lokal: bool) -> str:
    data_dir = get_settings().data_dir
    info = ordner.bekannter_einsatz(data_dir, kennung)
    if info is None:
        raise NichtGefunden("Einsatz nicht gefunden")
    if kennung == laufende_kennung():
        raise Konflikt("Dieser Einsatz läuft schon.")
    pfad = info.ordner
    if pfad is not None and ordner.mit_frist(lambda: ordner.kennung_vorhanden(pfad, kennung)):
        analyse = ordner.analysiere(data_dir, pfad)
        if analyse.art == OrdnerArt.DB_FEHLT:
            raise Konflikt("Die Datenbank dieses Einsatzes fehlt auf diesem Rechner.")
        if analyse.art != OrdnerArt.VORHANDEN:
            raise Konflikt(ORDNER_FEHLT)
        with _schreibfehler():
            return _uebergib(ordner.einsatz_fortsetzen(data_dir, analyse))
    if not neuer_ordner:
        raise Konflikt(ORDNER_FEHLT)
    with _schreibfehler():
        ziel = _neuer_ordner(info.bezeichnung, lokal)
        ordner.merke_neuaufbau(data_dir, kennung)  # vor der Kennungsdatei, sonst ginge er bei einem Abbruch verloren
        return _uebergib(ordner.in_neuem_ordner_fortsetzen(data_dir, info, ziel))


def beenden() -> None:
    """In der Datenbank ändert sich nichts: Mit gesetztem Ende legte der nächste Start einen neuen Einsatz an."""
    if laufende_kennung() is None:
        raise Konflikt("Es läuft kein Einsatz.")
    with _schreibfehler():
        serverstand.schreibe(get_settings().data_dir, Serverstand())
