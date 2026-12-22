"""Ein einzelnes Gerät darf den Server nicht lahmlegen: Warteschlange der Erkennung und Grenzen für Anfragen.

Die Zahlen stehen hier absichtlich als feste Werte und nicht aus dem Produktivcode: Wer eine Grenze verschiebt, soll
das an einem roten Test merken.
"""

import asyncio
import contextlib
import io
import json
import wave

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.config import get_settings
from app.db import get_engine
from app.main import create_app
from app.stt.base import AudioDecodeError, AudioTooLongError
from tests.conftest import login_daten
from tests.test_audio import encode
from tests.test_rechte import FREMDE_ABLEHNUNG
from tests.test_stt_engine import TestEngine

KB = 1024
MB = 1024 * KB
JSON_GRENZE = 512 * KB
UPLOAD_GRENZE = 12 * MB  # größte erlaubte Datei (10 MB) plus 2 MB
STUECK = 16 * KB

VOLL = "Zu viele Aufnahmen warten auf die Erkennung"
AUDIO = b"synthetische-aufnahme"  # FakeSTT liest den Inhalt nicht
TRENNER = "meldi-test-grenze"


# --- Mehrere Anfragen gleichzeitig, alle im selben Event-Loop wie beim echten Server ---


@contextlib.asynccontextmanager
async def angemeldet(app, name: str, funktion: str):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver", timeout=None
    ) as client:
        r = await client.post("/api/auth/login", json=login_daten(name, "melder", funktion))
        assert r.status_code == 200, r.text
        yield client


def erkenne(client, data: bytes = AUDIO, field: str = "inhalt"):
    return client.post(
        "/api/speech/transcribe", files={"audio": ("a.webm", data, "audio/webm")}, data={"field": field}
    )


async def warte(bedingung, sekunden: float = 10) -> None:
    async with asyncio.timeout(sekunden):
        while not bedingung():
            await asyncio.sleep(0.01)


async def belege(stt, client, anzahl: int) -> list[asyncio.Task]:
    """Startet Erkennungen und kehrt zurück, sobald alle bei der (angehaltenen) Erkennung angekommen sind."""
    vorher = len(stt.calls)
    offen = [asyncio.create_task(erkenne(client)) for _ in range(anzahl)]
    await warte(lambda: len(stt.calls) == vorher + anzahl)
    return offen


async def sofort(anfrage) -> httpx.Response:
    """Die Antwort muss kommen, während die Erkennung noch hängt."""
    aufgabe = asyncio.create_task(anfrage)
    fertig, _ = await asyncio.wait({aufgabe}, timeout=5)
    assert fertig, "Keine Antwort, solange die Erkennung hängt: Die Anfrage wurde angenommen oder wartet"
    return aufgabe.result()


def pruefe_voll(antwort: httpx.Response) -> None:
    assert antwort.status_code == 503, antwort.text
    assert antwort.json()["detail"] == VOLL


def test_waehrend_der_erkennung_ist_keine_datenbankverbindung_ausgeliehen(app, stt):
    stt.antworten = ["Einsatzleitung"]

    async def ablauf():
        async with angemeldet(app, "Melder 1", "EA Brand") as client:
            assert get_engine().pool.checkedout() == 0
            stt.anhalten()
            try:
                aufgabe = asyncio.create_task(erkenne(client, field="an"))
                await warte(lambda: len(stt.calls) == 1)
                assert get_engine().pool.checkedout() == 0
                assert not aufgabe.done()
            finally:
                stt.freigeben()
            r = await aufgabe
            assert r.status_code == 200, r.text
            antwort = r.json()
            assert antwort["text"] == "Einsatzleitung"
            assert antwort["vorschlaege"][0]["name"] == "Einsatzleitung"
            assert antwort["aufnahme_id"]
            # Die Aufnahme gehört weiterhin zu dieser Anmeldung und hängt an ihrer Nachricht.
            r = await client.post(
                "/api/messages", json={"an": "ELW", "inhalt": "Lage", "anhaenge": [antwort["aufnahme_id"]]}
            )
            assert r.status_code == 201, r.text
            assert r.json()["fehlende_anhaenge"] == 0
            assert [a["feld"] for a in r.json()["anhaenge"]] == ["an"]

    asyncio.run(ablauf())


def test_vierte_erkennung_einer_anmeldung_wird_abgelehnt_eine_andere_kommt_durch(app, stt):
    async def ablauf():
        async with (
            angemeldet(app, "Melder 1", "EA Brand") as eins,
            angemeldet(app, "Melder 2", "EA Wasserversorgung") as zwei,
        ):
            offen = []
            stt.anhalten()
            try:
                offen += await belege(stt, eins, 3)
                pruefe_voll(await sofort(erkenne(eins)))
                assert len(stt.calls) == 3  # die abgelehnte Aufnahme wird nicht erkannt
                offen += await belege(stt, zwei, 1)
            finally:
                stt.freigeben()
            assert [r.status_code for r in await asyncio.gather(*offen)] == [200] * 4
            r = await erkenne(eins)
            assert r.status_code == 200, r.text  # nach dem Erfolg sind die Plätze wieder frei

    asyncio.run(ablauf())


def test_dreizehnte_erkennung_insgesamt_wird_abgelehnt_und_anderes_laeuft_weiter(app, stt):
    funktionen = ["EA Brand", "EA Wasserversorgung", "EA Atemschutz", "ELW", "Einsatzleitung"]

    async def ablauf():
        async with contextlib.AsyncExitStack() as stapel:
            clients = [
                await stapel.enter_async_context(angemeldet(app, f"Melder {i}", funktion))
                for i, funktion in enumerate(funktionen, 1)
            ]
            offen = []
            stt.anhalten()
            try:
                for client in clients[:4]:
                    offen += await belege(stt, client, 3)
                assert get_engine().pool.checkedout() == 0
                pruefe_voll(await sofort(erkenne(clients[4])))
                r = await sofort(clients[4].get("/api/auth/me"))
                assert r.status_code == 200, r.text
                assert r.json()["name"] == "Melder 5"
                assert len(stt.calls) == 12
            finally:
                stt.freigeben()
            assert [r.status_code for r in await asyncio.gather(*offen)] == [200] * 12
            r = await erkenne(clients[4])
            assert r.status_code == 200, r.text

    asyncio.run(ablauf())


@pytest.mark.parametrize(
    ("data", "fehler", "status", "detail"),
    [
        (AUDIO, AudioDecodeError("kaputt"), 400, "Audioformat nicht lesbar"),
        (AUDIO, AudioTooLongError("Aufnahme zu lang (max. 90 s)"), 400, "Aufnahme zu lang (max. 90 s)"),
        (AUDIO, RuntimeError("Modell weg"), 503, "Spracherkennung nicht verfügbar – bitte tippen"),
        (b"", None, 400, "Leere Aufnahme"),
        (bytes(10 * MB + 1), None, 413, "Aufnahme zu groß"),
    ],
    ids=["unlesbar", "zu-lang", "absturz", "leer", "zu-gross"],
)
def test_nach_einem_fehler_ist_der_platz_wieder_frei(app, stt, data, fehler, status, detail):
    async def ablauf():
        async with angemeldet(app, "Melder 1", "EA Brand") as client:
            # Öfter als beide Grenzen: Bleibt je Fehler ein Platz belegt, kommt irgendwann die Ablehnung.
            for _ in range(13):
                if fehler:
                    stt.antworten = [fehler]
                r = await erkenne(client, data)
                assert (r.status_code, r.json()["detail"]) == (status, detail)
            offen = []
            stt.anhalten()
            try:
                offen += await belege(stt, client, 3)
                pruefe_voll(await sofort(erkenne(client)))  # und es gibt auch nicht mehr Plätze als vorher
            finally:
                stt.freigeben()
            assert [r.status_code for r in await asyncio.gather(*offen)] == [200] * 3

    asyncio.run(ablauf())


# --- Lange Aufnahmen ---


def stille_wav(sekunden: int) -> bytes:
    """8 kHz, 8 Bit, mono: klein als Datei, groß nach dem Dekodieren."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(1)
        wf.setframerate(8_000)
        wf.writeframes(b"\x80" * (8_000 * sekunden))
    return buf.getvalue()


def test_lange_aufnahme_wird_beim_einlesen_abgebrochen(db_url):
    engine = TestEngine()  # Basisklasse aller Engines, Grenze 90 s
    with TestClient(create_app(stt=engine, migrate=False)) as client:
        assert client.post("/api/auth/login", json=login_daten("Melder 1", "melder", "EA Brand")).status_code == 200

        def sende(data: bytes):
            return client.post(
                "/api/speech/transcribe", files={"audio": ("a.wav", data, "audio/wav")}, data={"field": "inhalt"}
            )

        r = sende(stille_wav(20 * 60))
        assert r.status_code == 400, r.text
        # Ohne die gemessene Länge: Es wird nicht erst alles dekodiert, um dann die Sekunden zu nennen.
        assert r.json()["detail"] == "Aufnahme zu lang (max. 90 s)"
        assert engine.gesehen == []
        r = sende(encode("ogg", "libopus", seconds=1.0))
        assert r.status_code == 200, r.text


# --- Grenzen für den Request-Body, direkt über ASGI: Der TestClient liest den Body vorher ganz ein ---


def rohe_anfrage(
    app,
    pfad: str,
    typ: str,
    kopf: bytes,
    kappe: int,
    content_length: int | None = None,
    zusatz: tuple[tuple[bytes, bytes], ...] = (),
    antwort: bytearray | None = None,
):
    """Liefert Status und die Zahl der Bytes, die der Server abgenommen hat.

    Der Body ist aus Sicht des Servers endlos. `kappe` beendet ihn trotzdem, damit ein Server ohne Grenze den Test
    scheitern lässt, statt den Speicher zu füllen. `zusatz` sind weitere Header, `antwort` sammelt den Antwort-Body.
    """
    abgenommen = 0
    status: list[int] = []
    header = [(b"host", b"testserver"), (b"content-type", typ.encode()), *zusatz]
    if content_length is None:
        header.append((b"transfer-encoding", b"chunked"))
    else:
        header.append((b"content-length", str(content_length).encode()))

    async def receive():
        nonlocal abgenommen
        if abgenommen >= kappe:
            return {"type": "http.disconnect"}
        stueck = (b"" if abgenommen else kopf).ljust(STUECK, b"a")
        abgenommen += len(stueck)
        return {"type": "http.request", "body": stueck, "more_body": abgenommen < kappe}

    async def send(message):
        if message["type"] == "http.response.start":
            status.append(message["status"])
        elif message["type"] == "http.response.body" and antwort is not None:
            antwort.extend(message.get("body", b""))

    scope = {
        "type": "http", "asgi": {"version": "3.0", "spec_version": "2.3"}, "http_version": "1.1", "method": "POST",
        "scheme": "http", "path": pfad, "raw_path": pfad.encode(), "query_string": b"", "root_path": "",
        "headers": header, "client": ("127.0.0.1", 50000), "server": ("testserver", 80),
    }
    asyncio.run(asyncio.wait_for(app(scope, receive, send), 60))
    assert len(status) == 1
    return status[0], abgenommen


def datei_kopf(feld: str) -> bytes:
    return (
        f'--{TRENNER}\r\nContent-Disposition: form-data; name="{feld}"; filename="a.bin"\r\n'
        "Content-Type: application/octet-stream\r\n\r\n"
    ).encode()


JSON = "application/json"
FORMULAR = f"multipart/form-data; boundary={TRENNER}"
ENDPUNKTE = [
    pytest.param("/api/auth/login", JSON, b'{"name": "', JSON_GRENZE, id="login"),
    pytest.param("/api/messages", JSON, b'{"an": "', JSON_GRENZE, id="nachricht"),
    pytest.param("/api/speech/transcribe", FORMULAR, datei_kopf("audio"), UPLOAD_GRENZE, id="aufnahme"),
    pytest.param("/api/uploads/foto", FORMULAR, datei_kopf("datei"), UPLOAD_GRENZE, id="foto"),
]


@pytest.mark.parametrize(("pfad", "typ", "kopf", "grenze"), ENDPUNKTE)
def test_endloser_body_ohne_anmeldung_wird_an_der_grenze_abgebrochen(app, stt, pfad, typ, kopf, grenze):
    status, abgenommen = rohe_anfrage(app, pfad, typ, kopf, kappe=3 * grenze)
    assert status == 413
    assert grenze < abgenommen <= grenze + STUECK
    assert stt.calls == []


@pytest.mark.parametrize(("pfad", "typ", "kopf", "grenze"), ENDPUNKTE)
def test_zu_grosse_content_length_wird_ohne_lesen_abgelehnt(app, pfad, typ, kopf, grenze):
    status, abgenommen = rohe_anfrage(app, pfad, typ, kopf, kappe=3 * grenze, content_length=grenze + 1)
    assert status == 413
    assert abgenommen == 0


@pytest.mark.parametrize("content_length", [None, 100 * KB], ids=["endlos", "mit-laenge"])
@pytest.mark.parametrize(("pfad", "typ", "kopf", "grenze"), ENDPUNKTE)
def test_fremde_seite_wird_ohne_lesen_abgelehnt(app, stt, pfad, typ, kopf, grenze, content_length):
    antwort = bytearray()
    status, abgenommen = rohe_anfrage(
        app,
        pfad,
        typ,
        kopf,
        kappe=3 * grenze,
        content_length=content_length,
        zusatz=((b"sec-fetch-site", b"same-site"),),
        antwort=antwort,
    )
    assert status == 403
    assert json.loads(bytes(antwort)) == {"detail": FREMDE_ABLEHNUNG}
    assert abgenommen == 0
    assert stt.calls == []


def test_groesste_zulaessige_nachricht_wird_angenommen(melder):
    emoji = "\U0001f692"  # als JSON \uXXXX\uXXXX, also 12 Byte je Zeichen
    nachricht = {
        "an": emoji * 120,
        "inhalt": emoji * 5000,
        "erfasst_at": "2026-12-22T10:00:00.000000+01:00",
        "abgesendet_at": "2026-12-22T10:00:01.000000+01:00",
        "uhr_handy": "2026-12-22T10:00:02.000000+01:00",
        "eingabe": {
            feld: {"art": "sprache", "rohtext": emoji * 5000, "modell": emoji * 100, "geprueft": False}
            for feld in ("an", "inhalt", "drei", "vier", "fuenf")
        },
        "anhaenge": [f"{i:032x}" for i in range(40)],
        "sende_id": "s" * 64,
        "anhaenge_streng": False,
    }
    body = json.dumps(nachricht, ensure_ascii=True).encode()
    assert 360 * KB < len(body) < JSON_GRENZE

    r = melder.post("/api/messages", content=body, headers={"content-type": "application/json"})

    assert r.status_code == 201, r.text
    assert r.json()["an"] == emoji * 120
    assert r.json()["inhalt"] == emoji * 5000
    assert r.json()["eingabe"]["fuenf"]["rohtext"] == emoji * 5000
    assert r.json()["fehlende_anhaenge"] == 40


def aufnahme(client, groesse: int):
    return client.post(
        "/api/speech/transcribe",
        files={"audio": ("a.webm", bytes(groesse), "audio/webm")},
        data={"field": "inhalt", "aufnahme": "x" * 500, "sende_id": "s" * 64},
    )


def foto(client, groesse: int):
    """Echtes JPEG, hinter dem Bildende auf die gewünschte Größe aufgefüllt."""
    buf = io.BytesIO()
    Image.new("RGB", (64, 48), "orange").save(buf, "JPEG")
    return client.post(
        "/api/uploads/foto",
        files={"datei": ("f.jpg", buf.getvalue().ljust(groesse, b"\0"), "image/jpeg")},
        data={"gps_lat": "52.5", "gps_lon": "13.4", "sende_id": "s" * 64},
    )


def test_groesste_aufnahme_und_groesstes_foto_passen_durch(melder):
    r = aufnahme(melder, 10 * MB)
    assert r.status_code == 200, r.text
    r = foto(melder, 8 * MB)
    assert r.status_code == 201, r.text
    assert (r.json()["breite"], r.json()["hoehe"]) == (64, 48)

    # Knapp darüber antwortet weiter der Endpunkt mit seiner deutschen Meldung, nicht die Body-Grenze.
    r = aufnahme(melder, 10 * MB + 1)
    assert (r.status_code, r.json()["detail"]) == (413, "Aufnahme zu groß")
    r = foto(melder, 8 * MB + 1)
    assert (r.status_code, r.json()["detail"]) == (413, "Foto zu groß")


@pytest.mark.parametrize(
    ("variable", "sende", "status", "pfad", "feld"),
    [
        ("MELDI_STT_MAX_UPLOAD_BYTES", aufnahme, 200, "/api/speech/transcribe", "audio"),
        ("MELDI_MAX_FOTO_BYTES", foto, 201, "/api/uploads/foto", "datei"),
    ],
    ids=["aufnahme", "foto"],
)
def test_erhoehte_einstellung_hebt_die_upload_grenze_mit_an(
    db_url, stt, monkeypatch, variable, sende, status, pfad, feld
):
    monkeypatch.setenv(variable, str(20 * MB))
    get_settings.cache_clear()
    app = create_app(stt=stt, migrate=False)
    with TestClient(app) as client:
        assert client.post("/api/auth/login", json=login_daten("Melder 1", "melder", "EA Brand")).status_code == 200
        r = sende(client, 15 * MB)
        assert r.status_code == status, r.text

    # Die Grenze wächst mit, sie entfällt nicht: 20 MB plus 2 MB.
    antwort, abgenommen = rohe_anfrage(app, pfad, FORMULAR, datei_kopf(feld), kappe=MB, content_length=22 * MB + 1)
    assert (antwort, abgenommen) == (413, 0)
