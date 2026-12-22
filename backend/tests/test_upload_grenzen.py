"""Vorläufige Uploads dürfen den ELW-Rechner nicht füllen: Grenzen je Anmeldung und freier Platz auf dem Laufwerk.

Die Zahlen (500 MB, 300 Uploads, 1 GB frei) stehen hier absichtlich als feste Werte und nicht aus dem Produktivcode:
Wer eine Grenze verschiebt, soll das an einem roten Test merken. Die echte Platte wird nie gefüllt: Der freie Platz
ist ersetzt, und die 500 MB sind eine Datei ohne Inhalt.
"""

import asyncio
import contextlib
import io
import secrets
import threading
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.config import get_settings
from app.db import new_session, utcnow
from app.models import Anmeldung
from app.services import ablage
from tests.conftest import login_daten

MB = 1024**2
GB = 1024**3
ZU_VIELE = "Zu viele Anhänge offen"
VOLL = "Speicher im ELW voll"
AUDIO = b"a" * 10_000  # FakeSTT liest den Inhalt nicht


# --- Ersetzter Datenträger und ersetzte Grenzen ---------------------------------------------------------------


class Platte:
    """Der Datenträger des ELW-Rechners, wie ihn `ablage.freier_platz` meldet.

    Wie beim echten Laufwerk scheitert die Abfrage für einen Ordner, den es noch nicht gibt. Knapp ist nur das Laufwerk
    der vorläufigen Uploads, die NAS hat immer Platz. Mit `kapazitaet` belegen die vorläufigen Uploads wirklich Platz:
    Was gelöscht wird, ist danach wieder frei.
    """

    def __init__(self) -> None:
        self.frei = 100 * GB
        self.kapazitaet: int | None = None

    def __call__(self, pfad: Path) -> tuple[int, int]:
        if not pfad.exists():
            raise FileNotFoundError(pfad)
        ordner = get_settings().vorlaeufig_dir
        if not (pfad.is_relative_to(ordner) or ordner.is_relative_to(pfad)):
            return 100 * GB, 500 * GB
        if self.kapazitaet is None:
            return self.frei, 500 * GB
        belegt = sum(p.stat().st_size for p in ordner.rglob("*") if p.is_file())
        return self.kapazitaet - belegt, 500 * GB


@pytest.fixture(autouse=True)
def platte(monkeypatch) -> Platte:
    p = Platte()
    monkeypatch.setattr(ablage, "freier_platz", p, raising=False)
    return p


def grenze(monkeypatch, name: str, wert: int) -> None:
    # raising=False: Ohne die Funktion soll der Test an der fehlenden Ablehnung scheitern, nicht schon hier.
    monkeypatch.setattr(ablage, name, wert, raising=False)


# --- Bedienung ------------------------------------------------------------------------------------------------


def jpeg_bytes() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (64, 48), "orange").save(buf, "JPEG")
    return buf.getvalue()


def aufnahme(client, data: bytes = AUDIO, sende_id: str | None = None):
    daten = {"field": "inhalt", **({"sende_id": sende_id} if sende_id else {})}
    return client.post("/api/speech/transcribe", files={"audio": ("a.webm", data, "audio/webm")}, data=daten)


def foto(client, sende_id: str | None = None):
    daten = {"sende_id": sende_id} if sende_id else {}
    return client.post("/api/uploads/foto", files={"datei": ("f.jpg", jpeg_bytes(), "image/jpeg")}, data=daten)


def anmeldung_id(name: str) -> int:
    with new_session() as db:
        (a,) = [a for a in db.query(Anmeldung).all() if a.user.name == name and a.abgemeldet_at is None]
        return a.id


def ordner(anmeldung: int) -> Path:
    return get_settings().vorlaeufig_dir / str(anmeldung)


def dateien(anmeldung: int) -> list[str]:
    d = ordner(anmeldung)
    return sorted(p.name for p in d.iterdir()) if d.is_dir() else []


def belegung(anmeldung: int) -> int:
    return sum(p.stat().st_size for p in ordner(anmeldung).iterdir())


def stand() -> dict[str, bytes | int]:
    """Alles in `vorlaeufig/`: Inhalt je Datei, bei sehr großen nur die Größe."""
    wurzel = get_settings().vorlaeufig_dir
    return {
        p.relative_to(wurzel).as_posix(): p.read_bytes() if p.stat().st_size < 20 * MB else p.stat().st_size
        for p in wurzel.rglob("*")
        if p.is_file()
    }


def abgelehnt(sende, detail: str) -> None:
    """507 mit dieser Meldung, und in `vorlaeufig/` hat sich nichts getan."""
    vorher = stand()
    r = sende()
    assert (r.status_code, r.json().get("detail")) == (507, detail), r.text
    assert stand() == vorher, "Nach einer Ablehnung darf keine Datei dazukommen oder sich ändern"


def beide_abgelehnt(client, detail: str) -> None:
    abgelehnt(lambda: aufnahme(client), detail)
    abgelehnt(lambda: foto(client), detail)


def nachricht(client, anhaenge: list[str], sende_id: str | None = None):
    body = {"an": "ELW", "inhalt": "Lage stabil", "anhaenge": anhaenge, "anhaenge_streng": True}
    if sende_id:
        body["sende_id"] = sende_id
    return client.post("/api/messages", json=body)


def fotogroesse(client) -> int:
    """Größe des Fotos, wie der ELW es ablegt (neu kodiert). Räumt danach wieder auf."""
    r = foto(client)
    assert r.status_code == 201, r.text
    upload = r.json()["foto_id"]
    (datei,) = get_settings().vorlaeufig_dir.rglob(f"{upload}.jpg")
    groesse = datei.stat().st_size
    assert nachricht(client, [upload]).status_code == 201
    return groesse


def neu_angemeldet(app, name: str) -> TestClient:
    """Eine weitere Anmeldung mitten im Test. Ohne `with`: Das wäre ein Serverstart, und der räumt `vorlaeufig/` leer."""
    c = TestClient(app)
    r = c.post("/api/auth/login", json=login_daten(name, "melder", "EA Atemschutz"))
    assert r.status_code == 200, r.text
    return c


@contextlib.asynccontextmanager
async def angemeldet(app, name: str, funktion: str):
    """Für gleichzeitige Anfragen, alle im selben Event-Loop wie beim echten Server."""
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver", timeout=None
    ) as client:
        r = await client.post("/api/auth/login", json=login_daten(name, "melder", funktion))
        assert r.status_code == 200, r.text
        yield client


async def warte(bedingung, sekunden: float = 10) -> None:
    async with asyncio.timeout(sekunden):
        while not bedingung():
            await asyncio.sleep(0.01)


# --- 1: Bytegrenze je Anmeldung -------------------------------------------------------------------------------


def test_bytegrenze_je_anmeldung_genau_auf_der_grenze_geht_eine_aufnahme_durch(melder, melder2, monkeypatch):
    eins = anmeldung_id("Melder 1")
    grenze(monkeypatch, "MAX_BYTES_JE_ANMELDUNG", len(AUDIO) - 1)
    abgelehnt(lambda: aufnahme(melder), ZU_VIELE)
    assert dateien(eins) == []

    grenze(monkeypatch, "MAX_BYTES_JE_ANMELDUNG", len(AUDIO))
    assert aufnahme(melder).status_code == 200
    assert len(dateien(eins)) == 2

    # Schon Belegtes zählt mit, Aufnahmen und Fotos zusammen.
    grenze(monkeypatch, "MAX_BYTES_JE_ANMELDUNG", belegung(eins) + 50)
    abgelehnt(lambda: aufnahme(melder, b"b" * 51), ZU_VIELE)
    abgelehnt(lambda: foto(melder), ZU_VIELE)
    assert aufnahme(melder, b"b" * 50).status_code == 200

    # Die Grenze gilt je Anmeldung: Eine andere kann weiter hochladen.
    grenze(monkeypatch, "MAX_BYTES_JE_ANMELDUNG", len(AUDIO))
    abgelehnt(lambda: aufnahme(melder), ZU_VIELE)
    assert aufnahme(melder2).status_code == 200


def test_bytegrenze_je_anmeldung_genau_auf_der_grenze_geht_ein_foto_durch(melder, melder2, elw, monkeypatch):
    groesse = fotogroesse(elw)

    grenze(monkeypatch, "MAX_BYTES_JE_ANMELDUNG", groesse - 1)
    abgelehnt(lambda: foto(melder), ZU_VIELE)
    assert dateien(anmeldung_id("Melder 1")) == []

    grenze(monkeypatch, "MAX_BYTES_JE_ANMELDUNG", groesse)
    r = foto(melder)
    assert r.status_code == 201, r.text
    abgelehnt(lambda: foto(melder), ZU_VIELE)
    assert foto(melder2).status_code == 201


def test_ohne_ersetzte_grenze_sind_es_500_mb_je_anmeldung(melder, melder2):
    eins = anmeldung_id("Melder 1")
    ordner(eins).mkdir(parents=True)
    gross = ordner(eins) / f"{secrets.token_hex(16)}.webm"
    try:
        with gross.open("wb") as f:
            f.truncate(500 * MB - len(AUDIO) + 1)
        abgelehnt(lambda: aufnahme(melder), ZU_VIELE)
        with gross.open("r+b") as f:
            f.truncate(500 * MB - len(AUDIO))
        assert aufnahme(melder).status_code == 200
        beide_abgelehnt(melder, ZU_VIELE)
        assert aufnahme(melder2).status_code == 200
    finally:
        gross.unlink(missing_ok=True)


# --- 2: Anzahl je Anmeldung -----------------------------------------------------------------------------------


def test_anzahlgrenze_je_anmeldung_gilt_fuer_aufnahmen_und_fotos_zusammen(melder, melder2, monkeypatch):
    grenze(monkeypatch, "MAX_UPLOADS_JE_ANMELDUNG", 3)
    assert aufnahme(melder).status_code == 200
    assert foto(melder).status_code == 201
    assert aufnahme(melder).status_code == 200
    beide_abgelehnt(melder, ZU_VIELE)
    assert len(dateien(anmeldung_id("Melder 1"))) == 6  # je Upload Datei und JSON
    assert aufnahme(melder2).status_code == 200
    assert foto(melder2).status_code == 201


def test_ohne_ersetzte_grenze_sind_es_300_uploads_je_anmeldung(melder, melder2):
    eins = anmeldung_id("Melder 1")
    ordner(eins).mkdir(parents=True)
    for _ in range(299):
        upload = secrets.token_hex(16)
        (ordner(eins) / f"{upload}.jpg").write_bytes(b"x")
        (ordner(eins) / f"{upload}.json").write_text("{}", encoding="utf-8")
    assert foto(melder).status_code == 201
    beide_abgelehnt(melder, ZU_VIELE)
    assert aufnahme(melder2).status_code == 200


def test_zu_viele_anhaenge_wird_vor_dem_vollen_speicher_gemeldet(melder, platte, monkeypatch):
    grenze(monkeypatch, "MAX_UPLOADS_JE_ANMELDUNG", 1)
    assert aufnahme(melder).status_code == 200
    platte.frei = 0
    beide_abgelehnt(melder, ZU_VIELE)


# --- 3 und 4: Freier Platz ------------------------------------------------------------------------------------


def test_genau_1_gb_muss_nach_dem_upload_frei_bleiben(melder, elw, platte):
    groesse = fotogroesse(elw)

    platte.frei = GB + len(AUDIO) - 1
    abgelehnt(lambda: aufnahme(melder), VOLL)
    platte.frei = GB + len(AUDIO)
    assert aufnahme(melder).status_code == 200

    platte.frei = GB + groesse - 1
    abgelehnt(lambda: foto(melder), VOLL)
    platte.frei = GB + groesse
    r = foto(melder)
    assert r.status_code == 201, r.text


def test_voller_speicher_trifft_alle_anmeldungen_text_und_schon_hochgeladenes_gehen_weiter(app, melder, platte):
    r1 = aufnahme(melder, sende_id="formular01")
    r2 = foto(melder, sende_id="formular01")
    assert (r1.status_code, r2.status_code) == (200, 201)
    platte.frei = 500 * MB

    beide_abgelehnt(melder, VOLL)
    neu = neu_angemeldet(app, "Ganz Neu")  # die Anmeldung selbst geht weiter
    beide_abgelehnt(neu, VOLL)
    r = neu.post("/api/messages", json={"an": "ELW", "inhalt": "Nur Text"})
    assert r.status_code == 201, r.text
    assert r.json()["inhalt"] == "Nur Text"

    r = nachricht(melder, [r1.json()["aufnahme_id"], r2.json()["foto_id"]], sende_id="formular01")
    assert r.status_code == 201, r.text
    assert r.json()["fehlende_anhaenge"] == 0
    assert sorted(a["dateiname"] for a in r.json()["anhaenge"]) == ["foto_1.jpg", "inhalt_1.webm"]


# --- 5: Keine Erkennung ohne Platz ----------------------------------------------------------------------------


@pytest.mark.parametrize("grund", [ZU_VIELE, VOLL], ids=["zu-viele", "voll"])
def test_ohne_platz_wird_nicht_erkannt_und_der_platz_in_der_warteschlange_ist_wieder_frei(
    melder, stt, platte, monkeypatch, grund
):
    if grund == VOLL:
        platte.frei = 500 * MB
    else:
        grenze(monkeypatch, "MAX_BYTES_JE_ANMELDUNG", len(AUDIO) - 1)
    # Öfter als beide Grenzen der Warteschlange (3 je Anmeldung, 12 insgesamt): Bliebe ein Platz belegt, käme 503.
    for _ in range(13):
        abgelehnt(lambda: aufnahme(melder), grund)
    assert stt.calls == []

    platte.frei = 100 * GB
    grenze(monkeypatch, "MAX_BYTES_JE_ANMELDUNG", 500 * MB)
    assert aufnahme(melder).status_code == 200
    assert len(stt.calls) == 1


@pytest.mark.parametrize("grund", [ZU_VIELE, VOLL], ids=["zu-viele", "voll"])
def test_wird_der_platz_erst_waehrend_der_erkennung_knapp_kommt_auch_507(melder, stt, platte, monkeypatch, grund):
    erkennen = stt.transcribe

    async def erkenne_und_fuelle(audio, hint):
        ergebnis = await erkennen(audio, hint)
        if grund == VOLL:
            platte.frei = 500 * MB
        else:
            grenze(monkeypatch, "MAX_BYTES_JE_ANMELDUNG", len(AUDIO) - 1)
        return ergebnis

    monkeypatch.setattr(stt, "transcribe", erkenne_und_fuelle)
    r = aufnahme(melder)
    assert (r.status_code, r.json().get("detail")) == (507, grund), r.text
    assert "text" not in r.json()  # ohne gespeicherte Aufnahme kein Text, sonst verwirft das Handy das Audio
    assert len(stt.calls) == 1
    assert stand() == {}


# --- 6: Gleichzeitig ------------------------------------------------------------------------------------------


def test_zehn_gleichzeitige_uploads_bei_platz_fuer_drei_genau_drei_kommen_durch(app, platte, monkeypatch):
    grenze(monkeypatch, "MAX_UPLOADS_JE_ANMELDUNG", 3)
    # Alle zehn treffen sich beim Messen des freien Platzes, also nach dem Zählen und vor dem Schreiben. Ohne Sperre
    # zählen alle null Uploads und kommen durch. Mit Sperre kommt nur einer so weit, das Warten bricht nach 2 s ab.
    treffpunkt = threading.Barrier(10)

    def messen(pfad):
        with contextlib.suppress(threading.BrokenBarrierError):
            treffpunkt.wait(timeout=2)
        return platte(pfad)

    monkeypatch.setattr(ablage, "freier_platz", messen, raising=False)

    async def ablauf():
        async with angemeldet(app, "Melder 1", "EA Brand") as client:
            return await asyncio.gather(*(foto(client) for _ in range(10)))

    antworten = asyncio.run(ablauf())
    assert sorted(r.status_code for r in antworten) == [201] * 3 + [507] * 7
    assert {r.json()["detail"] for r in antworten if r.status_code == 507} == {ZU_VIELE}
    uploads = dateien(anmeldung_id("Melder 1"))
    assert [p.rsplit(".", 1)[1] for p in uploads].count("jpg") == 3
    assert [p.rsplit(".", 1)[1] for p in uploads].count("json") == 3


def test_drei_gleichzeitige_aufnahmen_bei_platz_fuer_eine_nur_eine_wird_gespeichert(app, stt, monkeypatch):
    grenze(monkeypatch, "MAX_UPLOADS_JE_ANMELDUNG", 1)

    async def ablauf():
        async with angemeldet(app, "Melder 1", "EA Brand") as client:
            stt.anhalten()
            try:
                offen = [asyncio.create_task(aufnahme(client)) for _ in range(3)]
                await warte(lambda: len(stt.calls) == 3)  # beim Start der Erkennung war noch Platz
            finally:
                stt.freigeben()
            return await asyncio.gather(*offen)

    antworten = asyncio.run(ablauf())
    assert sorted(r.status_code for r in antworten) == [200, 507, 507]
    assert len(dateien(anmeldung_id("Melder 1"))) == 2


# --- 7: Platz wird frei ---------------------------------------------------------------------------------------


def test_absenden_gibt_den_platz_der_anmeldung_frei(melder, monkeypatch):
    grenze(monkeypatch, "MAX_UPLOADS_JE_ANMELDUNG", 1)
    r = aufnahme(melder, sende_id="formular01")
    assert r.status_code == 200, r.text
    abgelehnt(lambda: aufnahme(melder), ZU_VIELE)
    assert nachricht(melder, [r.json()["aufnahme_id"]], sende_id="formular01").status_code == 201
    assert aufnahme(melder).status_code == 200


@pytest.mark.parametrize("weg", ["absenden", "abmelden", "code_ersetzen"])
def test_absenden_abmelden_und_code_ersetzen_geben_speicher_fuer_andere_frei(melder, elw, platte, weg):
    platte.kapazitaet = GB + len(AUDIO) + 5_000  # Platz für eine Aufnahme über dem freizuhaltenden Gigabyte
    r = aufnahme(melder, sende_id="formular01")
    assert r.status_code == 200, r.text
    abgelehnt(lambda: aufnahme(elw), VOLL)

    if weg == "absenden":
        assert nachricht(melder, [r.json()["aufnahme_id"]], sende_id="formular01").status_code == 201
    elif weg == "abmelden":
        assert melder.post("/api/auth/logout").status_code == 204
    else:
        assert elw.post("/api/zugang/melder/ersetzen").status_code in (200, 204)

    r = aufnahme(elw)
    assert r.status_code == 200, r.text


# --- 8: Nachsenden --------------------------------------------------------------------------------------------


@pytest.mark.parametrize("art", ["anzahl", "bytes"])
def test_reicht_die_grenze_nur_fuer_eine_nachricht_kommen_zehn_nacheinander_vollstaendig_an(
    melder, elw, monkeypatch, art
):
    ton = b"c" * 5_000
    if art == "anzahl":
        grenze(monkeypatch, "MAX_UPLOADS_JE_ANMELDUNG", 2)
    else:
        groesse = fotogroesse(elw)
        grenze(monkeypatch, "MAX_BYTES_JE_ANMELDUNG", groesse + len(ton) + 1_000)

    for i in range(10):
        sende_id = f"nachsenden{i:02d}"
        r1 = foto(melder, sende_id=sende_id)
        r2 = aufnahme(melder, ton, sende_id=sende_id)
        assert (r1.status_code, r2.status_code) == (201, 200), f"Nachricht {i + 1}: {r1.text} {r2.text}"
        abgelehnt(lambda: aufnahme(melder, ton), ZU_VIELE)  # mehr passt wirklich nicht, ehe abgesendet ist
        r = nachricht(melder, [r1.json()["foto_id"], r2.json()["aufnahme_id"]], sende_id=sende_id)
        assert r.status_code == 201, r.text
        assert r.json()["fehlende_anhaenge"] == 0
        assert sorted(a["art"] for a in r.json()["anhaenge"]) == ["audio", "foto"]


# --- 9: Abgelaufene Anmeldungen -------------------------------------------------------------------------------


def laufe_ab(name: str) -> None:
    with new_session() as db:
        for a in db.query(Anmeldung).all():
            if a.user.name == name:
                a.gueltig_bis = utcnow() - timedelta(minutes=1)
        db.commit()


def test_neue_anmeldung_loescht_uploads_abgelaufener_und_laesst_gueltige(app, melder, melder2):
    eins, zwei = anmeldung_id("Melder 1"), anmeldung_id("Melder 2")
    assert aufnahme(melder).status_code == 200
    r = foto(melder2, sende_id="formular02")
    assert r.status_code == 201, r.text
    bleibt = dateien(zwei)
    laufe_ab("Melder 1")
    assert len(dateien(eins)) == 2

    neu_angemeldet(app, "Irgendwer")

    assert dateien(eins) == []
    assert dateien(zwei) == bleibt
    r = nachricht(melder2, [r.json()["foto_id"]], sende_id="formular02")
    assert r.status_code == 201, r.text
    assert r.json()["fehlende_anhaenge"] == 0


def test_neue_anmeldung_loescht_einen_upload_der_erst_nach_dem_abmelden_fertig_wurde(app, stt):
    async def ablauf():
        async with angemeldet(app, "Melder 1", "EA Brand") as client:
            eins = anmeldung_id("Melder 1")
            stt.anhalten()
            try:
                offen = asyncio.create_task(aufnahme(client))
                await warte(lambda: len(stt.calls) == 1)
                assert (await client.post("/api/auth/logout")).status_code == 204
            finally:
                stt.freigeben()
            await offen
            assert len(dateien(eins)) == 2  # die Erkennung lief noch und hat nach dem Abmelden gespeichert
            async with angemeldet(app, "Melder 2", "EA Wasserversorgung"):
                assert dateien(eins) == []

    asyncio.run(ablauf())
