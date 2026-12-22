"""Technik im Blick: Zustand von Spracherkennung, Einsatzablage und Rechner, bewertet in Ampelstufen.

Hält den Laufzeitzustand (`app.state.technik`) und kennt FastAPI nicht. Die Schwellen stehen als Konstanten hier,
`bewerte()` ist eine reine Funktion und braucht kein Dateisystem.
"""

import asyncio
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from app.config import Settings, installierte_version
from app.db import get_engine, utcnow
from app.schemas.technik import AblageOut, Bereich, LokalOut, Meldung, SpracherkennungOut, Stufe, TechnikOut
from app.services import ablage
from app.services.ablage import freier_platz
from app.stt import katalog
from app.stt.base import SpeechToText, Transcript

GB = 1024**3
FREI_WARNUNG = 5 * GB
FREI_FEHLER = 1 * GB
WARTESCHLANGE_WARNUNG = 3  # ab so vielen wartenden Erkennungen
ANTWORTZEIT_WARNUNG_S = 10  # darüber, Mittel der letzten Erkennungen
ANZAHL_ANTWORTZEITEN = 10
ABLAGE_GUELTIG_S = 10
ABLAGE_WARTE_S = 2
ABLAGE_HAENGT_AB_S = 5

_RANG = {Stufe.OK: 0, Stufe.WARNUNG: 1, Stufe.FEHLER: 2}


def schlimmste(stufen: list[Stufe]) -> Stufe:
    return max(stufen, key=_RANG.__getitem__, default=Stufe.OK)


def _gb(n: int) -> str:
    return f"{n / GB:.1f}".replace(".", ",") + " GB"


# --- Prüfung der Einsatzablage -------------------------------------------------------------------------------


@dataclass
class AblageErgebnis:
    beschreibbar: bool
    frei_bytes: int | None
    gesamt_bytes: int | None
    fehler: str | None  # nur die Fehlerklasse, z.B. "PermissionError"
    zeitpunkt: float  # Wert von jetzt() beim Ende der Prüfung


def pruefe_ablage() -> AblageErgebnis:
    """Schreibprobe und freier Platz. Blockiert, wenn die NAS hängt: nur über `AblagePruefung` aufrufen."""
    beschreibbar, fehler, frei, gesamt = True, None, None, None
    try:
        ablage.pruefe_schreibbar()  # über das Modul, damit Tests es ersetzen können
    except OSError as exc:
        beschreibbar, fehler = False, type(exc).__name__
    try:
        frei, gesamt = freier_platz(ablage.wurzel())
    except OSError:
        pass
    return AblageErgebnis(beschreibbar, frei, gesamt, fehler, time.monotonic())


class AblagePruefung:
    """Prüft die Einsatzablage in einem Thread, höchstens eine Prüfung gleichzeitig.

    Eine hängende NAS blockiert so weder den Event-Loop noch andere Anfragen. Der Thread lässt sich nicht
    abbrechen, aber es kommt kein zweiter dazu. Alle Aufrufe von `stand()` gehören in dieselbe Event-Loop.
    """

    def __init__(
        self,
        pruefe: Callable[[], AblageErgebnis],
        jetzt: Callable[[], float] = time.monotonic,
        gueltig_s: float = ABLAGE_GUELTIG_S,
        warte_s: float = ABLAGE_WARTE_S,
        haengt_ab_s: float = ABLAGE_HAENGT_AB_S,
    ) -> None:
        self._pruefe = pruefe
        self._jetzt = jetzt
        self._gueltig_s = gueltig_s
        self._warte_s = warte_s
        self._haengt_ab_s = haengt_ab_s
        self._ergebnis: AblageErgebnis | None = None
        self._laeuft: asyncio.Future[AblageErgebnis] | None = None
        self._gestartet = 0.0

    def _im_thread(self) -> AblageErgebnis:
        try:
            return self._pruefe()
        except Exception as exc:
            return AblageErgebnis(False, None, None, type(exc).__name__, self._jetzt())

    def _uebernehme(self, laeuft: asyncio.Future[AblageErgebnis]) -> None:
        if self._laeuft is laeuft:  # parallele Aufrufer übernehmen nur einmal
            self._ergebnis = laeuft.result()
            self._laeuft = None

    async def stand(self, frisch: bool = False) -> tuple[AblageErgebnis | None, float | None]:
        """Letztes Ergebnis und ggf. seit wann die laufende Prüfung hängt (nur ab `haengt_ab_s`, sonst None)."""
        if self._laeuft is not None and self._laeuft.done():  # verspätet fertig: erst übernehmen, dann entscheiden
            self._uebernehme(self._laeuft)
        if self._laeuft is None and (
            self._ergebnis is None or frisch or self._jetzt() - self._ergebnis.zeitpunkt >= self._gueltig_s
        ):
            self._gestartet = self._jetzt()
            self._laeuft = asyncio.ensure_future(asyncio.to_thread(self._im_thread))
        laeuft = self._laeuft
        if laeuft is None:
            return self._ergebnis, None
        await asyncio.wait({laeuft}, timeout=self._warte_s)  # nie wait_for: Das bricht die Prüfung ab
        if laeuft.done():
            self._uebernehme(laeuft)
            return self._ergebnis, None
        haengt = self._jetzt() - self._gestartet
        return self._ergebnis, haengt if haengt >= self._haengt_ab_s else None


# --- Bewertung -----------------------------------------------------------------------------------------------


def _platz(bereich: Bereich, name: str, frei: int | None, hinweis: str) -> list[Meldung]:
    if frei is None or frei >= FREI_WARNUNG:
        return []
    stufe = Stufe.FEHLER if frei < FREI_FEHLER else Stufe.WARNUNG
    knapp = "fast voll" if stufe == Stufe.FEHLER else "wird knapp"
    return [Meldung(bereich=bereich, stufe=stufe, text=f"{name}: nur noch {_gb(frei)} frei, Speicher {knapp}. {hinweis}")]


def bewerte(
    sprache: SpracherkennungOut,
    nas: AblageOut,
    lokal: LokalOut,
    *,
    pruef_fehler: str | None = None,
    schreib_fehler: str | None = None,
) -> list[Meldung]:
    """Schwere zuerst. `pruef_fehler` und `schreib_fehler` sind Fehlerklassen (z.B. "PermissionError"), nie Inhalte."""
    m: list[Meldung] = []

    if not sprache.aktiv:
        m.append(Meldung(bereich="spracherkennung", stufe=Stufe.FEHLER,
                         text="Spracherkennung ist abgeschaltet. Die Melder müssen tippen."))
    elif sprache.ladefehler:
        m.append(Meldung(bereich="spracherkennung", stufe=Stufe.FEHLER,
                         text="Das Sprachmodell konnte nicht geladen werden. Die Melder müssen tippen. "
                              "Log prüfen, Modellordner vorhanden?"))
    elif not sprache.bereit:
        m.append(Meldung(bereich="spracherkennung", stufe=Stufe.WARNUNG,
                         text="Das Sprachmodell lädt noch. Bis dahin müssen die Melder tippen."))
    else:
        if sprache.warteschlange >= WARTESCHLANGE_WARNUNG:
            m.append(Meldung(bereich="spracherkennung", stufe=Stufe.WARNUNG,
                             text=f"{sprache.warteschlange} Aufnahmen warten auf die Erkennung. Das dauert länger als sonst."))
        if sprache.antwortzeit_s is not None and sprache.antwortzeit_s > ANTWORTZEIT_WARNUNG_S:
            m.append(Meldung(bereich="spracherkennung", stufe=Stufe.WARNUNG,
                             text=f"Die Erkennung braucht im Mittel {sprache.antwortzeit_s:.0f} s. "
                                  "Läuft auf dem Rechner etwas anderes, das viel Rechenleistung braucht?"))

    hinweis = "NAS prüfen: Kabel, Strom, Laufwerk verbunden?"
    if nas.haengt_seit_s is not None:
        m.append(Meldung(bereich="ablage", stufe=Stufe.FEHLER,
                         text=f"Die Einsatzablage antwortet seit {nas.haengt_seit_s:.0f} s nicht. {hinweis}"))
    elif nas.beschreibbar is False:
        klasse = f" ({pruef_fehler})" if pruef_fehler else ""
        m.append(Meldung(bereich="ablage", stufe=Stufe.FEHLER,
                         text=f"Einsatzablage nicht beschreibbar{klasse}. {hinweis}"))
    else:
        m += _platz("ablage", "Einsatzablage", nas.frei_bytes, "Platz schaffen: alte Einsätze von der NAS verschieben.")
    if nas.letzter_fehler_at is not None and (
        nas.letzter_erfolg_at is None or nas.letzter_fehler_at > nas.letzter_erfolg_at
    ):
        klasse = f" ({schreib_fehler})" if schreib_fehler else ""
        m.append(Meldung(bereich="ablage", stufe=Stufe.FEHLER,
                         text=f"Das letzte Absenden konnte nicht in die Einsatzablage geschrieben werden{klasse}. "
                              "Eine Nachricht kann fehlen. Die Melder senden erneut."))

    hinweis_lokal = "Platz auf dem ELW-Rechner schaffen."
    if lokal.frei_bytes is not None and lokal.frei_bytes < FREI_FEHLER:
        hinweis_lokal += (
            " Fotos und Aufnahmen werden abgelehnt, Textnachrichten gehen weiter. Bei Verdacht auf ein störendes Gerät "
            "unter „Zugang“ den Melder-Code ersetzen: Das meldet alle Melder ab und löscht ihre nicht abgesendeten "
            "Uploads."
        )
    m += _platz("lokal", "Rechner", lokal.frei_bytes, hinweis_lokal)

    return sorted(m, key=lambda x: -_RANG[x.stufe])


# --- Laufzeitzustand -----------------------------------------------------------------------------------------


def _groesse(datei: Path) -> int:
    try:
        return datei.stat().st_size
    except OSError:
        return 0


def _datenbank_bytes() -> int:
    name = get_engine().url.database  # None bei In-Memory
    if not name:
        return 0
    db = Path(name)
    return sum(_groesse(db.with_name(db.name + endung)) for endung in ("", "-wal"))


def _speicher(pfad: Path) -> tuple[int, int]:
    """Freier und gesamter Platz. Fehlt der Ordner noch, zählt der nächste vorhandene darüber."""
    for kandidat in (pfad, *pfad.parents):
        try:
            return freier_platz(kandidat)
        except OSError:
            continue
    return 0, 0


class Technik:
    def __init__(self, ablage_pruefung: AblagePruefung | None = None) -> None:
        self.ablage_pruefung = ablage_pruefung or AblagePruefung(pruefe_ablage)
        self.laeuft_seit = utcnow()
        self.stt_ladefehler = False
        self._antwortzeiten: deque[float] = deque(maxlen=ANZAHL_ANTWORTZEITEN)
        self._fehler_at: datetime | None = None
        self._fehler_klasse: str | None = None
        self._erfolg_at: datetime | None = None

    def merke_erkennung(self, transcript: Transcript) -> None:
        self._antwortzeiten.append(transcript.queue_seconds + transcript.processing_seconds)

    def merke_ablage_erfolg(self) -> None:
        self._erfolg_at = utcnow()

    def merke_ablage_fehler(self, exc: BaseException) -> None:
        """Nur Zeitpunkt und Klasse, nie der Text der Ausnahme."""
        self._fehler_at = utcnow()
        self._fehler_klasse = type(exc).__name__

    def _sprache(self, stt: SpeechToText | None) -> SpracherkennungOut:
        zeiten = list(self._antwortzeiten)
        bereit = bool(stt and stt.ready)
        return SpracherkennungOut(
            aktiv=stt is not None,
            bereit=bereit,
            ladefehler=self.stt_ladefehler and not bereit,  # die Engine lädt bei der nächsten Erkennung erneut
            # Anzeigename statt Hub-Name mit Revision. Transcript.model bleibt der Hub-Name, für die Nachvollziehbarkeit.
            modell=(katalog.anzeigename_fuer(stt.model_name) or stt.model_name) if stt else None,
            warteschlange=stt.pending if stt else 0,
            antwortzeit_s=sum(zeiten) / len(zeiten) if zeiten else None,
            anzahl_gemessen=len(zeiten),
        )

    async def bericht(
        self, settings: Settings, stt: SpeechToText | None, verbindungen: int, frisch: bool = False
    ) -> TechnikOut:
        ergebnis, haengt = await self.ablage_pruefung.stand(frisch)
        ablage_out = AblageOut(
            pfad=str(settings.ablage_root),
            beschreibbar=ergebnis.beschreibbar if ergebnis else None,
            haengt_seit_s=haengt,
            frei_bytes=ergebnis.frei_bytes if ergebnis else None,
            gesamt_bytes=ergebnis.gesamt_bytes if ergebnis else None,
            letzter_fehler_at=self._fehler_at,
            letzter_erfolg_at=self._erfolg_at,
        )
        frei, gesamt = _speicher(settings.lokal_dir)
        lokal = LokalOut(pfad=str(settings.lokal_dir), frei_bytes=frei, gesamt_bytes=gesamt, datenbank_bytes=_datenbank_bytes())
        sprache = self._sprache(stt)
        meldungen = bewerte(
            sprache, ablage_out, lokal,
            pruef_fehler=ergebnis.fehler if ergebnis else None, schreib_fehler=self._fehler_klasse,
        )
        return TechnikOut(
            stand=utcnow(),
            stufe=schlimmste([x.stufe for x in meldungen]),
            meldungen=meldungen,
            spracherkennung=sprache,
            ablage=ablage_out,
            lokal=lokal,
            verbindungen=verbindungen,
            version=installierte_version(),
            laeuft_seit=self.laeuft_seit,
        )
