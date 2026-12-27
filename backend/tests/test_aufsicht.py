"""Die Aufsicht von `meldi server` mit unechtem Serverprozess und unechter Uhr. Den echten prüft `test_server_modus.py`."""

import shutil
import threading
import time
from datetime import UTC, datetime

import pytest

from app.starter import aufsicht as a
from app.starter import ordner, serverstand
from app.starter.serverstand import Serverstand

KENNUNG = "a" * 32


class Welt:
    """Drehbuch: je Start ein Eintrag. `ende` ist (Sekunden bis zum Ende, Exitcode), `bereit_nach` Sekunden oder None."""

    def __init__(self, monkeypatch) -> None:
        self.zeit = 0.0
        self.drehbuch: list[dict] = []
        self.starts: list[dict[str, str]] = []
        self.pausen: list[float] = []
        self.gestoppt = 0
        self.bei_warten = lambda: None
        self.kind: UnechtesKind | None = None
        monkeypatch.setattr(a, "Kind", lambda befehl, _log: UnechtesKind(self, befehl))
        monkeypatch.setattr(a.prozesse, "health", lambda _url: self._health())
        monkeypatch.setattr(a.Aufsicht, "_uhr", lambda _self: self.zeit)
        monkeypatch.setattr(a.Aufsicht, "_warte", lambda _self, s: self._warte(s))

    def _health(self) -> dict | None:
        kind = self.kind
        if kind is None or not kind.laeuft or kind.bereit_nach is None:
            return None
        return {"ok": True} if self.zeit - kind.beginn >= kind.bereit_nach else None

    def _warte(self, sekunden: float) -> None:
        self.pausen.append(sekunden)
        self.zeit += sekunden
        assert self.zeit < 5000, "Die Aufsicht kommt nicht zum Ende"
        self.bei_warten()


class UnechtesKind:
    def __init__(self, welt: Welt, befehl) -> None:
        self.welt, self.befehl = welt, befehl

    def starte(self) -> None:
        szene = self.welt.drehbuch.pop(0)
        self.beginn = self.welt.zeit
        self.bereit_nach = szene.get("bereit_nach")
        self.ende = szene.get("ende")
        self.gestoppt = False
        self.welt.kind = self
        self.welt.starts.append(self.befehl.umgebung)

    @property
    def laeuft(self) -> bool:
        return not self.gestoppt and (self.ende is None or self.welt.zeit - self.beginn < self.ende[0])

    @property
    def exitcode(self) -> int | None:
        return None if self.laeuft else self.ende[1]

    def stoppe(self, _frist: float) -> None:
        self.gestoppt = True
        self.welt.gestoppt += 1


@pytest.fixture
def welt(monkeypatch):
    return Welt(monkeypatch)


@pytest.fixture
def einsatz(tmp_path):
    """Ein bekannter Einsatz, der laut `server.json` laufen soll. Gibt seinen Ordner zurück."""
    akte = tmp_path / "nas" / "akte"
    akte.mkdir(parents=True)
    beginn = datetime(2026, 11, 7, 14, 32, tzinfo=UTC)
    ordner.schreibe_kennung(akte, KENNUNG, "Brand", beginn)
    ordner.merke_einsatz(tmp_path, KENNUNG, akte, "Brand", beginn)
    serverstand.schreibe(tmp_path, Serverstand(KENNUNG))
    return akte


LAEUFT = {"bereit_nach": 1}
STIRBT = {"ende": (1, 3)}
WECHSELT = {"bereit_nach": 1, "ende": (5, a.WECHSEL)}


def _bis(welt: Welt, aufsicht: a.Aufsicht, bedingung) -> None:
    """Beendet die Aufsicht, sobald `bedingung` gilt."""
    vorher = welt.bei_warten

    def pruefe() -> None:
        vorher()
        if bedingung():
            aufsicht.beenden()

    welt.bei_warten = pruefe


def _lief(umgebung: dict[str, str]) -> tuple[str, str]:
    assert umgebung["MELDI_VERWALTUNG"] == "true"
    return umgebung["MELDI_EINSATZ_KENNUNG"], umgebung["MELDI_VERWALTUNG_HINWEIS"]


def test_umgebung_mit_und_ohne_einsatz(tmp_path, welt, einsatz, monkeypatch):
    monkeypatch.setenv("MELDI_STT_ENABLED", "true")
    welt.drehbuch = [WECHSELT, LAEUFT]
    aufsicht = a.Aufsicht(tmp_path)
    welt.bei_warten = lambda: serverstand.schreibe(tmp_path, Serverstand())
    _bis(welt, aufsicht, lambda: len(welt.starts) == 2)
    assert aufsicht.lauf() == 0
    mit, ohne = welt.starts
    assert _lief(mit) == (KENNUNG, "") and _lief(ohne) == ("", "")
    assert (mit["MELDI_EINSATZ_BEZEICHNUNG"], mit["MELDI_ABLAGE_DIR"]) == ("Brand", str(einsatz))
    assert (mit["MELDI_STT_ENABLED"], ohne["MELDI_STT_ENABLED"]) == ("true", "false")
    assert ohne["MELDI_EINSATZ_BEZEICHNUNG"] == ""
    assert ohne["MELDI_ABLAGE_DIR"] == str(tmp_path / "ohne-einsatz" / "ablage")
    assert mit["MELDI_STARTER_TOKEN"] == "" and mit["MELDI_DATA_DIR"] == str(tmp_path)
    assert welt.gestoppt == 2  # auch das letzte Kind ist weg


def test_wechsel_startet_sofort_neu(tmp_path, welt, einsatz):
    welt.drehbuch = [WECHSELT, LAEUFT]
    aufsicht = a.Aufsicht(tmp_path)
    _bis(welt, aufsicht, lambda: len(welt.starts) == 2)
    assert aufsicht.lauf() == 0
    assert a.NACH_ABSTURZ not in welt.pausen


def test_absturz_nach_bereit_startet_denselben_einsatz_nach_kurzer_pause_neu(tmp_path, welt, einsatz):
    welt.drehbuch = [{"bereit_nach": 1, "ende": (5, 1)}, LAEUFT]
    aufsicht = a.Aufsicht(tmp_path)
    _bis(welt, aufsicht, lambda: len(welt.starts) == 2)
    assert aufsicht.lauf() == 0
    assert [_lief(u) for u in welt.starts] == [(KENNUNG, "")] * 2
    assert welt.pausen.count(a.NACH_ABSTURZ) == 1


def test_nie_bereit_mit_einsatz_laeuft_ohne_einsatz_weiter(tmp_path, welt, einsatz):
    welt.drehbuch = [STIRBT, LAEUFT]
    aufsicht = a.Aufsicht(tmp_path)
    _bis(welt, aufsicht, lambda: len(welt.starts) == 2)
    assert aufsicht.lauf() == 0
    assert [_lief(u) for u in welt.starts] == [(KENNUNG, ""), ("", "start_fehlgeschlagen")]
    assert serverstand.lese(tmp_path) == Serverstand(KENNUNG)  # beim nächsten Hochfahren ein neuer Versuch


def test_denselben_einsatz_noch_einmal_waehlen_ist_ein_neuer_versuch(tmp_path, welt, einsatz):
    welt.drehbuch = [STIRBT, WECHSELT, LAEUFT]
    aufsicht = a.Aufsicht(tmp_path)
    _bis(welt, aufsicht, lambda: len(welt.starts) == 3)
    assert aufsicht.lauf() == 0
    assert _lief(welt.starts[2]) == (KENNUNG, "")


def test_nie_bereit_ohne_einsatz_endet_mit_1(tmp_path, welt, capsys):
    welt.drehbuch = [STIRBT]
    assert a.Aufsicht(tmp_path).lauf() == 1
    assert "server.log" in capsys.readouterr().err


def test_nach_120_sekunden_ohne_antwort_gescheitert(tmp_path, welt, einsatz):
    welt.drehbuch = [{}, LAEUFT]
    aufsicht = a.Aufsicht(tmp_path)
    _bis(welt, aufsicht, lambda: len(welt.starts) == 2)
    assert aufsicht.lauf() == 0
    assert _lief(welt.starts[1]) == ("", "start_fehlgeschlagen")
    assert 120 < welt.kind.beginn <= 121
    assert welt.gestoppt == 2  # das hängende Kind wurde beendet


def test_neuaufbau_darf_laenger_dauern_und_wird_erst_danach_geloescht(tmp_path, welt, einsatz):
    offen = Serverstand(KENNUNG, neu_aufbauen=True)
    serverstand.schreibe(tmp_path, offen)
    welt.drehbuch = [{"bereit_nach": 300}]
    staende = []
    welt.bei_warten = lambda: staende.append((welt.zeit, serverstand.lese(tmp_path)))
    aufsicht = a.Aufsicht(tmp_path)
    _bis(welt, aufsicht, lambda: welt.zeit > 302)
    assert aufsicht.lauf() == 0
    assert len(welt.starts) == 1 and welt.starts[0]["MELDI_ABLAGE_NEU_AUFBAUEN"] == "true"
    assert {stand for zeit, stand in staende if zeit <= 300} == {offen}
    assert serverstand.lese(tmp_path) == Serverstand(KENNUNG)


def test_ein_inzwischen_gewaehlter_einsatz_wird_nicht_ueberschrieben(tmp_path, welt, einsatz):
    serverstand.schreibe(tmp_path, Serverstand(KENNUNG, neu_aufbauen=True))
    anderer = Serverstand("b" * 32)
    welt.drehbuch = [LAEUFT]
    welt.bei_warten = lambda: serverstand.schreibe(tmp_path, anderer)
    aufsicht = a.Aufsicht(tmp_path)
    _bis(welt, aufsicht, lambda: welt.zeit > 5)
    assert aufsicht.lauf() == 0
    assert serverstand.lese(tmp_path) == anderer


def test_fehlender_ordner_wird_abgewartet_und_nie_angelegt(tmp_path, welt, einsatz):
    weg = tmp_path / "weg"
    einsatz.rename(weg)
    welt.drehbuch = [LAEUFT, LAEUFT]

    def nas_kommt() -> None:
        assert welt.zeit >= 25 or not einsatz.exists()
        if welt.zeit >= 25 and weg.exists():
            weg.rename(einsatz)

    welt.bei_warten = nas_kommt
    aufsicht = a.Aufsicht(tmp_path)
    _bis(welt, aufsicht, lambda: len(welt.starts) == 2)
    assert aufsicht.lauf() == 0
    assert [_lief(u) for u in welt.starts] == [("", "ordner_fehlt"), (KENNUNG, "")]
    assert welt.kind.beginn <= 25 + a.ORDNER_TAKT + 1
    assert welt.gestoppt == 2


def test_nicht_beschreibbarer_ordner_zaehlt_als_fehlend(tmp_path, welt, einsatz, monkeypatch):
    def gesperrt(_pfad):
        raise PermissionError

    monkeypatch.setattr(ordner, "pruefe_beschreibbar", gesperrt)
    welt.drehbuch = [LAEUFT]
    aufsicht = a.Aufsicht(tmp_path)
    _bis(welt, aufsicht, lambda: welt.zeit > 30)
    assert aufsicht.lauf() == 0
    assert [_lief(u) for u in welt.starts] == [("", "ordner_fehlt")]


def test_haengende_nas_bekommt_nur_eine_pruefung_zugleich(tmp_path, einsatz, monkeypatch):
    frei, begonnen = threading.Event(), []

    def haengt(pfad, _kennung):
        begonnen.append(pfad)
        return frei.wait(30)

    monkeypatch.setattr(ordner, "kennung_vorhanden", haengt)
    monkeypatch.setattr(a, "ORDNER_FRIST", 0.05)
    aufsicht = a.Aufsicht(tmp_path)
    assert [aufsicht._ordner_bereit(einsatz, KENNUNG) for _ in range(3)] == [False] * 3
    assert begonnen == [einsatz]
    assert aufsicht._ordner_bereit(tmp_path / "anderer", KENNUNG) is False
    assert len(begonnen) == 2  # ein anderer Ordner ist davon nicht betroffen
    frei.set()
    ende = time.monotonic() + 5
    while not aufsicht._ordner_bereit(einsatz, KENNUNG):
        assert time.monotonic() < ende, "nach dem Ende der hängenden Prüfung muss eine neue möglich sein"


def test_offener_neuaufbau_bleibt_gemerkt_bis_der_server_bereit_ist(tmp_path, welt, einsatz):
    ordner.merke_neuaufbau(tmp_path, KENNUNG)
    serverstand.schreibe(tmp_path, Serverstand(KENNUNG, neu_aufbauen=True))
    welt.drehbuch = [STIRBT, WECHSELT, LAEUFT]
    offen = []

    def pruefe() -> None:
        if len(welt.starts) < 3:
            offen.append(ordner.neuaufbau_offen(tmp_path, KENNUNG))

    welt.bei_warten = pruefe
    aufsicht = a.Aufsicht(tmp_path)
    _bis(welt, aufsicht, lambda: not ordner.neuaufbau_offen(tmp_path, KENNUNG))
    assert aufsicht.lauf() == 0
    assert len(welt.starts) == 3 and all(offen)


def test_unbekannter_einsatz_startet_ohne_einsatz(tmp_path, welt, einsatz):
    shutil.rmtree(tmp_path / "einsaetze")
    welt.drehbuch = [LAEUFT]
    aufsicht = a.Aufsicht(tmp_path)
    _bis(welt, aufsicht, lambda: welt.zeit > 30)
    assert aufsicht.lauf() == 0
    assert [_lief(u) for u in welt.starts] == [("", "start_fehlgeschlagen")]


def test_hinweis_auf_das_fehlende_passwort(tmp_path, welt, capsys):
    welt.drehbuch = [LAEUFT]
    aufsicht = a.Aufsicht(tmp_path)
    _bis(welt, aufsicht, lambda: True)
    assert aufsicht.lauf() == 0
    assert "meldi passwort" in capsys.readouterr().out
