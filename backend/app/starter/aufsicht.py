"""`meldi server`: hält den Server ohne Bildschirm am Laufen und startet ihn bei jedem Einsatzwechsel neu.

Welcher Einsatz laufen soll, steht in `server.json` (`serverstand.py`). Lässt er sich nicht starten, läuft der Server
ohne Einsatz, damit das ELW im Browser einen anderen wählen kann.
"""

import sys
import time
from dataclasses import dataclass
from pathlib import Path

from app import passwort
from app.config import BACKEND_DIR
from app.starter import einstellungen, ordner, prozesse, serverstand
from app.starter.ordner import Startauftrag
from app.starter.prozesse import Befehl, Kind, StarterSperre
from app.starter.proxy import EigenerProxy, ProxyFehler
from app.starter.serverstand import Serverstand

WECHSEL = 75  # Exitcode des Servers, wenn er für einen Einsatzwechsel endet

ORDNER_FEHLT = "ordner_fehlt"
START_FEHLGESCHLAGEN = "start_fehlgeschlagen"

TAKT = 0.5
BEREIT_FRIST = 120
ORDNER_TAKT = 10
ORDNER_FRIST = 5
NACH_ABSTURZ = 2
STOPP_FRIST = 15  # länger als die 10 s, die der Server auf laufende Anfragen wartet


@dataclass(frozen=True)
class _Start:
    """Was als Nächstes läuft: ein Einsatz oder, mit `auftrag` None, der Server ohne Einsatz."""

    stand: Serverstand
    auftrag: Startauftrag | None = None
    hinweis: str = ""


class Aufsicht:
    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir.absolute()
        self._proxy = EigenerProxy()
        # Ein einfacher Schalter statt `threading.Event`: Dessen `set()` kann im Signal-Handler auf sich selbst warten.
        self._beendet = False
        self._gescheitert: Serverstand | None = None
        self._in_pruefung: set[Path] = set()

    def beenden(self) -> None:
        self._beendet = True

    def lauf(self) -> int:
        sperre = StarterSperre(self.data_dir)
        if not sperre.erwerben():
            return self._fehler("Meldi läuft auf diesem Rechner schon (Startfenster oder »meldi server«).")
        try:
            try:
                self._proxy = prozesse.eigener_proxy(self.data_dir)
                einstellungen.lade_hauptordner(self.data_dir)
            except (ProxyFehler, einstellungen.EinstellungFehler) as exc:
                return self._fehler(str(exc))
            if self._antwortet():
                return self._fehler(f"Auf {self._proxy.server_url} antwortet schon ein Server.")
            self._begruesse()
            while not self._beendet:
                code = self._ein_lauf(self._bestimme())
                if code is not None:
                    return code
            return 0
        finally:
            sperre.freigeben()

    def _fehler(self, text: str) -> int:
        print(text, file=sys.stderr, flush=True)
        return 1

    def _begruesse(self) -> None:
        print(f"Meldi läuft auf {self._proxy.server_url}. Log: {self._logdatei}", flush=True)
        if passwort.stand(self.data_dir) is None:
            print("Es ist noch kein ELW-Passwort gesetzt. Mit »meldi passwort« setzen.", flush=True)
        if not self._proxy.adresse:
            print("In einstellungen.json fehlt »adresse«. Bis dahin gibt es keine QR-Codes.", flush=True)

    @property
    def _logdatei(self) -> Path:
        return self.data_dir / "logs" / "server.log"

    # --- Was starten? ---

    def _bestimme(self) -> _Start:
        stand = serverstand.lese(self.data_dir)
        if stand.kennung is None:
            return _Start(stand)
        info = ordner.bekannter_einsatz(self.data_dir, stand.kennung)
        if stand == self._gescheitert or info is None:
            return _Start(stand, hinweis=START_FEHLGESCHLAGEN)
        if info.ordner is None or not self._ordner_bereit(info.ordner, stand.kennung):
            return _Start(stand, hinweis=ORDNER_FEHLT)
        return _Start(stand, Startauftrag(info.kennung, info.bezeichnung, info.ordner, stand.neu_aufbauen))

    def _ordner_bereit(self, pfad: Path, kennung: str) -> bool:
        if pfad in self._in_pruefung:
            return False  # die vorige Prüfung hängt noch an der NAS, sonst sammelten sich die Threads

        def pruefe() -> bool:
            try:
                return beschreibbar()
            finally:
                self._in_pruefung.discard(pfad)

        def beschreibbar() -> bool:
            # Erst die Kennung: `pruefe_beschreibbar` legte einen fehlenden Ordner an, auch unter einem leeren Mountpunkt.
            if not ordner.kennung_vorhanden(pfad, kennung):
                return False
            try:
                ordner.pruefe_beschreibbar(pfad)
            except OSError:
                return False
            return True

        self._in_pruefung.add(pfad)
        return ordner.mit_frist(pruefe, ORDNER_FRIST) is True

    def _befehl(self, start: _Start) -> Befehl:
        auftrag = start.auftrag or Startauftrag("", "", self.data_dir / "ohne-einsatz" / "ablage")
        umgebung = prozesse.server_umgebung(self.data_dir, auftrag, adresse=self._proxy.adresse or None)
        umgebung |= {
            "MELDI_DATA_DIR": str(self.data_dir),  # absolut: Das Kind hat ein anderes Arbeitsverzeichnis
            "MELDI_VERWALTUNG": "true",
            "MELDI_VERWALTUNG_HINWEIS": start.hinweis,
        }
        if start.auftrag is None:
            umgebung["MELDI_STT_ENABLED"] = "false"  # das Modell lüde sonst umsonst
        return Befehl("server", prozesse.serverlauf_kommando(self._proxy), umgebung, BACKEND_DIR)

    # --- Überwachen ---

    def _ein_lauf(self, start: _Start) -> int | None:
        """Ein Serverprozess von Start bis Ende. None: neu bestimmen und wieder starten, sonst der Exitcode."""
        kind = Kind(self._befehl(start), self._logdatei.parent)
        try:
            kind.starte()
            return self._ueberwache(kind, start)
        finally:
            kind.stoppe(STOPP_FRIST)

    def _ueberwache(self, kind: Kind, start: _Start) -> int | None:
        beginn = ordner_geprueft = self._uhr()
        bereit = False
        while not self._beendet:
            if not kind.laeuft:
                if kind.exitcode == WECHSEL:
                    self._gescheitert = None  # wer denselben Einsatz noch einmal wählt, bekommt einen neuen Versuch
                    return None
                if not bereit:
                    return self._nie_bereit(start)
                self._warte(NACH_ABSTURZ)
                return None
            if not bereit:
                if self._antwortet() and kind.laeuft:
                    bereit = True
                    self._neuaufbau_erledigt(start)
                elif self._uhr() - beginn > BEREIT_FRIST and not start.stand.neu_aufbauen:
                    return self._nie_bereit(start)
            elif start.hinweis == ORDNER_FEHLT and self._uhr() - ordner_geprueft >= ORDNER_TAKT:
                if self._einsatzordner_wieder_da(start):
                    return None
                ordner_geprueft = self._uhr()
            self._warte(TAKT)
        return 0

    def _nie_bereit(self, start: _Start) -> int | None:
        if start.auftrag is None:
            return self._fehler(f"Der Server startet nicht. Ursache im Log: {self._logdatei}")
        self._gescheitert = start.stand
        return None

    def _neuaufbau_erledigt(self, start: _Start) -> None:
        """Erst nach dem Start: Bricht der Neuaufbau ab, soll der nächste Start ihn wiederholen."""
        if start.auftrag is not None and start.stand.neu_aufbauen:
            ordner.neuaufbau_erledigt(self.data_dir, start.auftrag.kennung)
            if serverstand.lese(self.data_dir) == start.stand:  # sonst hat das ELW schon den nächsten gewählt
                serverstand.schreibe(self.data_dir, Serverstand(start.stand.kennung))

    def _einsatzordner_wieder_da(self, start: _Start) -> bool:
        kennung = start.stand.kennung
        info = ordner.bekannter_einsatz(self.data_dir, kennung) if kennung else None
        return info is not None and info.ordner is not None and self._ordner_bereit(info.ordner, info.kennung)

    def _antwortet(self) -> bool:
        return prozesse.health(f"{self._proxy.server_url}/api/health") is not None

    def _warte(self, sekunden: float) -> None:
        time.sleep(sekunden)

    def _uhr(self) -> float:
        return time.monotonic()
