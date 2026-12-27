"""FastAPI-App. Start: `uv run uvicorn --factory app.main:create_app --host 127.0.0.1 --port 8000`."""

import asyncio
import logging
import secrets
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api import auth, health, messages, speech, technik, uploads, verwaltung, ws, zugang
from app.api.deps import FREMDE_ANFRAGE, GUELTIGER_HOST, fremde_aenderung
from app.config import Settings, get_settings
from app.db import init_engine, new_session
from app.migrations import upgrade_database
from app.passwort import Passwortbremse
from app.services import ablage, auth_service, message_service, seed, zugang_service
from app.services.erkennungen import Erkennungen
from app.services.notifier import Notifier
from app.services.technik import Technik
from app.services.zugang_service import Fehlversuche
from app.stt.base import SpeechToText
from app.stt.fabrik import ModellNichtVerfuegbar, erzeuge

log = logging.getLogger("meldi")

# Grenzen für den Request-Body. Sie greifen schon beim Lesen, also auch ohne Anmeldung. Die größte zulässige
# Nachricht hat rund 371 KB (alle Felder voll, jedes Zeichen als JSON-Escape).
MAX_JSON_BYTES = 512 * 1024
UPLOAD_RESERVE_BYTES = 2 * 1024 * 1024  # Multipart-Rahmen und Formularfelder neben der Datei


def content_security_policy(host: str) -> str:
    """Nur Ressourcen vom eigenen Server – keine CDNs, kein Tracking.

    Der eigene Host steht ausdrücklich für den WebSocket da: 'self' deckt ws:/wss: nicht in jedem Browser ab
    (ältere Safari). `wss:` allein würde Verbindungen zu beliebigen Hosts erlauben.
    """
    eigener_ws = f" ws://{host} wss://{host}" if GUELTIGER_HOST.fullmatch(host) else ""
    return (
        f"default-src 'self'; connect-src 'self'{eigener_ws}; img-src 'self' data: blob:; "
        "style-src 'self' 'unsafe-inline'; frame-ancestors 'none'"
    )


SECURITY_HEADERS = {
    "Permissions-Policy": "microphone=(self), camera=(), geolocation=()",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
}


def build_stt(settings: Settings) -> SpeechToText | None:
    """Ohne Spracherkennung, wenn das Modell unbekannt ist oder sein Extra fehlt. Tippen geht immer."""
    if not settings.stt_enabled:
        return None
    return erzeuge(settings.stt_modell, settings)


def _load_stt(stt: SpeechToText, zustand: Technik) -> None:
    try:
        stt.load()
    except Exception:
        zustand.stt_ladefehler = True
        log.exception("Sprachmodell konnte nicht geladen werden – Spracheingabe nicht verfügbar")


def _einsatz_vorbereiten(settings: Settings) -> None:
    with new_session() as db:
        einsatz = seed.einsatz_oeffnen(db, settings.einsatz_bezeichnung)
        log.info("Einsatz: %s (Nr. %d)", einsatz.bezeichnung, einsatz.id)
        if settings.verwaltung:
            auth_service.gleiche_elw_sitzungen_ab(db, einsatz)
        if settings.ablage_neu_aufbauen:
            log.warning("Einsatzablage wird neu aufgebaut: %d Nachrichten", message_service.ablage_neu_aufbauen(db, einsatz))


def _codes_sicherstellen() -> None:
    with new_session() as db:
        if einsatz := auth_service.aktiver_einsatz(db):
            zugang_service.sicherstellen(db, einsatz)


def create_app(settings: Settings | None = None, stt: SpeechToText | None = None, *, migrate: bool = True) -> FastAPI:
    settings = settings or get_settings()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if migrate:
            init_engine()
            upgrade_database()
        try:
            ablage.pruefe_schreibbar()
        except OSError:
            log.critical("Einsatzablage %s ist nicht beschreibbar, Server startet nicht", ablage.wurzel())
            raise
        ablage.aufraeumen()
        log.info("Einsatzablage: %s", ablage.wurzel())
        if settings.einsatz_bezeichnung:
            _einsatz_vorbereiten(settings)
        else:
            _codes_sicherstellen()  # Entwicklung ohne Startfenster: alte Datenbank ohne Codes
        if app.state.stt is not None and not app.state.stt.ready:
            # Modell im Hintergrund laden, damit der Server sofort erreichbar ist.
            asyncio.get_running_loop().run_in_executor(None, _load_stt, app.state.stt, app.state.technik)
        yield

    # Keine API-Doku: Sie wäre ohne Anmeldung offen, und ihre Oberflächen laden Skripte von CDNs.
    app = FastAPI(
        title="Meldi",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        max_body_size=MAX_JSON_BYTES,
    )
    app.state.technik = Technik()
    try:
        app.state.stt = stt if stt is not None else build_stt(settings)
    except ModellNichtVerfuegbar as exc:
        app.state.stt = None
        app.state.technik.stt_ladefehler = True
        log.error("Sprachmodell nicht verfügbar, Spracheingabe aus: %s", exc)
    app.state.notifier = Notifier()
    app.state.fehlversuche = Fehlversuche()
    app.state.passwort_bremse = Passwortbremse()
    app.state.erkennungen = Erkennungen()
    # Einsatzwechsel im Browser (`api/verwaltung.py`). `neustart` setzt `serverlauf.py`, die Seite erkennt den neuen
    # Server an der anderen `start_id`.
    app.state.neustart = lambda: None
    app.state.wechsel_sperre = threading.Lock()
    app.state.start_id = secrets.token_hex(8)

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        # Hier statt als Dependency: FastAPI liest den Body vor den Dependencies, und neue Endpunkte sind so dabei.
        if fremde_aenderung(request):
            log.warning(
                "Anfrage abgelehnt: %s %r, Sec-Fetch-Site %r, Origin %r, Host %r",
                request.method,
                request.url.path,
                request.headers.get("sec-fetch-site"),
                request.headers.get("origin"),
                request.headers.get("host"),
            )
            response = JSONResponse({"detail": FREMDE_ANFRAGE}, status.HTTP_403_FORBIDDEN)
        else:
            response = await call_next(request)
        response.headers.update(SECURITY_HEADERS)
        response.headers["Content-Security-Policy"] = content_security_policy(request.headers.get("host", ""))
        if request.url.path.startswith("/api/"):
            # Sensible Einsatzdaten nicht im Browser-Cache privater Handys ablegen.
            response.headers["Cache-Control"] = "no-store"
        elif request.url.path == "/melder/sw.js":
            # Der Service Worker muss bei jedem Prüfen des Browsers neu validiert werden, sonst käme ein Update zu spät an.
            response.headers["Cache-Control"] = "no-cache"
        return response

    app.include_router(auth.router)
    app.include_router(health.router)
    app.include_router(messages.router)
    upload_grenze = max(settings.stt_max_upload_bytes, settings.max_foto_bytes) + UPLOAD_RESERVE_BYTES
    app.include_router(speech.router, max_body_size=upload_grenze)
    app.include_router(technik.router)
    app.include_router(uploads.router, max_body_size=upload_grenze)
    app.include_router(verwaltung.router)
    app.include_router(ws.router)
    app.include_router(zugang.router)

    if settings.frontend_dist.is_dir():
        app.mount("/", StaticFiles(directory=settings.frontend_dist, html=True), name="frontend")
    else:
        log.warning("Frontend nicht gebaut (%s fehlt) – nur API verfügbar", settings.frontend_dist)

    return app
