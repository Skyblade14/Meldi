"""`app/passwort.py` für sich: Datei, Prüfung, Bremse."""

import json
import logging
import sys
import unicodedata

import pytest

from app import passwort
from app.passwort import DATEI, PasswortFehler, Passwortbremse

GUT = "Löschzug-Geheim 2026"


@pytest.mark.parametrize("laenge", [12, 128])
def test_erlaubte_laengen(tmp_path, laenge):
    passwort.setze(tmp_path, "x" * laenge)
    assert passwort.pruefe(tmp_path, "x" * laenge) == passwort.stand(tmp_path) is not None


@pytest.mark.parametrize("laenge", [0, 11, 129])
def test_falsche_laenge_laesst_das_alte_passwort_stehen(tmp_path, laenge):
    passwort.setze(tmp_path, GUT)
    vorher = (tmp_path / DATEI).read_bytes()
    with pytest.raises(PasswortFehler) as fehler:
        passwort.setze(tmp_path, "x" * laenge)
    assert str(fehler.value) == "Das ELW-Passwort braucht 12 bis 128 Zeichen."
    assert (tmp_path / DATEI).read_bytes() == vorher


def test_laenge_zaehlt_nach_dem_zusammensetzen(tmp_path):
    """„ü“ in zwei Zeichen zerlegt zählt einmal, sonst hinge die Grenze am Gerät."""
    zerlegt = unicodedata.normalize("NFD", "ü" * 11)
    assert len(zerlegt) == 22
    with pytest.raises(PasswortFehler):
        passwort.setze(tmp_path, zerlegt)
    passwort.setze(tmp_path, unicodedata.normalize("NFD", "ü" * 128))
    assert passwort.pruefe(tmp_path, "ü" * 128)


def test_gespeichertes_passwort_gilt_nach_einem_update_weiter(tmp_path):
    """Andere scrypt-Parameter machten jedes gesetzte Passwort ungültig."""
    pruefwert = (
        "9a4c3e44c09a91472eab8797f4e3069e17ccea262cddb2fc0b1292ce28941d59"
        "c8bd31258cf5c84beabceeb2ba3ac8b5bc60440322fb9e9273311af4ea93d614"
    )
    daten = {"salz": bytes(range(16)).hex(), "hash": pruefwert, "stand": "a" * 32}
    (tmp_path / DATEI).write_text(json.dumps(daten), encoding="utf-8")
    assert passwort.pruefe(tmp_path, GUT) == "a" * 32


def test_falsches_passwort_und_kein_passwort(tmp_path):
    assert passwort.stand(tmp_path) is None and passwort.pruefe(tmp_path, GUT) is None
    passwort.setze(tmp_path, GUT)
    for falsch in ("", GUT.lower(), f" {GUT}", GUT[:-1]):
        assert passwort.pruefe(tmp_path, falsch) is None


def test_neuer_stand_und_neues_salz_auch_bei_gleichem_passwort(tmp_path):
    staende, salze = set(), set()
    for _ in range(2):
        passwort.setze(tmp_path, GUT)
        daten = json.loads((tmp_path / DATEI).read_text(encoding="utf-8"))
        assert passwort.pruefe(tmp_path, GUT) == passwort.stand(tmp_path) == daten["stand"]
        assert len(daten["stand"]) == 32 and len(bytes.fromhex(daten["salz"])) == 16
        staende.add(daten["stand"])
        salze.add(daten["salz"])
    assert len(staende) == len(salze) == 2


@pytest.mark.parametrize(
    "inhalt",
    [
        "", "{", "[]", "null", "{}", '"text"', '{"salz": "00", "hash": "00"}', '{"salz": "zz", "hash": "00", "stand": "a"}',
        '{"salz": 1, "hash": "00", "stand": "a"}', '{"salz": "00", "hash": "00", "stand": 5}',
        '{"salz": "00", "hash": "00", "stand": ""}', '{"salz": "00", "hash": "00", "stand": null}',
    ],
)
def test_kaputte_datei_heisst_kein_passwort_und_laesst_sich_neu_setzen(tmp_path, inhalt):
    (tmp_path / DATEI).write_text(inhalt, encoding="utf-8")
    assert passwort.stand(tmp_path) is None and passwort.pruefe(tmp_path, GUT) is None
    passwort.setze(tmp_path, GUT)
    assert passwort.pruefe(tmp_path, GUT)


def test_unlesbare_datei_heisst_kein_passwort(tmp_path):
    (tmp_path / DATEI).mkdir()
    assert passwort.stand(tmp_path) is None
    (tmp_path / DATEI).rmdir()
    (tmp_path / DATEI).write_bytes(b"\xff\xfe\x00")
    assert passwort.stand(tmp_path) is None


def _lesen_scheitert(monkeypatch, wie_oft: int) -> None:
    echt = passwort.Path.read_text
    offen = [wie_oft]

    def lese(pfad, *args, **kwargs):
        if pfad.name == DATEI and offen[0]:
            offen[0] -= 1
            raise PermissionError("Zugriff verweigert")
        return echt(pfad, *args, **kwargs)

    monkeypatch.setattr(passwort.Path, "read_text", lese)
    monkeypatch.setattr(passwort.time, "sleep", lambda _: None)


def test_kurz_gesperrte_datei_beendet_keine_anmeldung(tmp_path, monkeypatch, caplog):
    passwort.setze(tmp_path, GUT)
    stand = passwort.stand(tmp_path)
    _lesen_scheitert(monkeypatch, 3)
    assert passwort.stand(tmp_path) == stand
    assert not caplog.records


def test_dauerhaft_unlesbare_datei_steht_einmal_im_log(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(passwort, "_gemeldet", set())
    passwort.setze(tmp_path, GUT)
    _lesen_scheitert(monkeypatch, 1000)
    assert [passwort.stand(tmp_path) for _ in range(3)] == [None] * 3
    assert [z.getMessage() for z in caplog.records] == ["ELW-Passwort nicht lesbar: PermissionError"]


def test_fehlende_datei_ist_kein_fehler_im_log(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(passwort, "_gemeldet", set())
    assert passwort.stand(tmp_path) is None and not caplog.records


def test_setzen_legt_den_ordner_an_und_laesst_keine_temp_datei(tmp_path):
    ordner = tmp_path / "neu" / "daten"
    passwort.setze(ordner, GUT)
    assert [p.name for p in ordner.iterdir()] == [DATEI]


@pytest.mark.skipif(sys.platform == "win32", reason="Windows kennt diese Rechte nicht")
def test_nur_der_besitzer_darf_lesen(tmp_path):
    passwort.setze(tmp_path, GUT)
    assert (tmp_path / DATEI).stat().st_mode & 0o777 == 0o600


def _ersetzen_scheitert(monkeypatch, wie_oft: int) -> list[float]:
    pausen: list[float] = []
    echt = passwort.os.replace
    offen = [wie_oft]

    def ersetze(quelle, ziel):
        assert quelle.stat().st_mode & 0o077 == 0 or sys.platform == "win32"  # auch die Temp-Datei ist nie offen lesbar
        if offen[0]:
            offen[0] -= 1
            raise PermissionError
        echt(quelle, ziel)

    monkeypatch.setattr(passwort.os, "replace", ersetze)
    monkeypatch.setattr(passwort.time, "sleep", pausen.append)
    return pausen


def test_kurz_gesperrte_datei_wird_doch_ersetzt(tmp_path, monkeypatch):
    pausen = _ersetzen_scheitert(monkeypatch, 5)
    passwort.setze(tmp_path, GUT)
    assert len(pausen) == 5 and passwort.pruefe(tmp_path, GUT)


def test_dauerhaft_gesperrte_datei_ist_ein_fehler_ohne_reste(tmp_path, monkeypatch):
    _ersetzen_scheitert(monkeypatch, 100)
    with pytest.raises(PermissionError):
        passwort.setze(tmp_path, GUT)
    assert list(tmp_path.iterdir()) == []


# --- Bremse ---


@pytest.fixture
def uhr():
    return [1000.0]


@pytest.fixture
def bremse(uhr):
    return Passwortbremse(uhr=lambda: uhr[0])


def test_fuenf_versuche_dann_sechzig_sekunden_sperre(bremse, uhr):
    assert [bremse.versuch("a") for _ in range(6)] == [True] * 5 + [False]
    uhr[0] += 59.9
    assert not bremse.versuch("a")  # und dieser Versuch verlängert nichts
    uhr[0] += 0.1
    assert [bremse.versuch("a") for _ in range(6)] == [True] * 5 + [False]  # danach zählt es von vorn


def test_sperre_beginnt_mit_dem_fuenften_versuch(bremse, uhr):
    for _ in range(5):
        assert bremse.versuch("a")
        uhr[0] += 10  # der fünfte bei 1040, die Sperre endet bei 1100
    uhr[0] = 1099.9
    assert not bremse.versuch("a")
    uhr[0] = 1100
    assert bremse.versuch("a")


def test_versuche_ausserhalb_des_fensters_zaehlen_nicht(bremse, uhr):
    for _ in range(20):
        assert bremse.versuch("a")
        uhr[0] += 15  # höchstens vier in 60 s


def test_erfolg_vergisst_nur_die_eigene_adresse(bremse):
    for adresse in ("a", "b"):
        for _ in range(5):
            assert bremse.versuch(adresse)
    bremse.erfolg("a")
    bremse.erfolg("nie-gesehen")
    assert bremse.versuch("a") and not bremse.versuch("b")


def test_sperre_steht_einmal_im_log_ohne_adresse(bremse, uhr, caplog):
    for runde in range(1, 3):
        for _ in range(9):
            bremse.versuch("192.168.8.51")
        assert [(z.levelno, z.getMessage()) for z in caplog.records] == [
            (logging.WARNING, "Zu viele Versuche mit dem ELW-Passwort, Absender gesperrt")
        ] * runde
        uhr[0] += 60


def test_hoechstens_tausend_adressen_die_aelteste_faellt_heraus(bremse):
    for _ in range(5):
        bremse.versuch("alt")
    for _ in range(5):
        bremse.versuch("zweite")
    for i in range(998):
        bremse.versuch(f"n{i}")
    assert not bremse.versuch("alt")  # tausend passen
    bremse.versuch("neu")
    assert len(bremse._absender) == 1000
    assert not bremse.versuch("zweite")  # nur die älteste ist vergessen
    assert bremse.versuch("alt")


def test_ein_neuer_versuch_macht_die_adresse_wieder_jung(bremse):
    bremse.versuch("a")
    for i in range(999):
        bremse.versuch(f"n{i}")
    for _ in range(4):
        bremse.versuch("a")
    bremse.versuch("neu")  # verdrängt n0, nicht die gerade gesperrte Adresse
    assert not bremse.versuch("a") and "n0" not in bremse._absender


def test_abgelaufene_fallen_zuerst_heraus(bremse, uhr):
    for _ in range(5):
        bremse.versuch("gesperrt")  # am ältesten, aber noch gesperrt bis 1060
    uhr[0] = 1000.5
    bremse.sperre = 10
    for _ in range(5):
        bremse.versuch("kurz-gesperrt")  # bis 1010.5
    for i in range(998):
        bremse.versuch(f"n{i}")  # Fenster endet bei 1060.5
    uhr[0] = 1010.5
    bremse.versuch("neu")
    assert "kurz-gesperrt" not in bremse._absender and len(bremse._absender) == 1000
    assert not bremse.versuch("gesperrt")
    uhr[0] = 1060.5
    bremse.versuch("spaeter")
    assert set(bremse._absender) == {"neu", "spaeter"}
