import logging
import re
from dataclasses import dataclass
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import Depends, Header, HTTPException, Request, WebSocket, status
from sqlalchemy.orm import Session
from starlette.requests import HTTPConnection

from app import elw_sitzungen
from app import passwort as elw_passwort
from app.config import get_settings
from app.db import get_db
from app.models import Anmeldung, Rolle, Zugang
from app.services import auth_service, zugang_service

log = logging.getLogger(__name__)

SESSION_COOKIE = "meldi_session"
# Host-Header, der sich gefahrlos in CSP und Links übernehmen lässt
GUELTIGER_HOST = re.compile(r"[A-Za-z0-9.\-]+(:\d+)?|\[[0-9A-Fa-f:]+\](:\d+)?")

# Wer alle Nachrichten des Einsatzes sieht bzw. wer Nachrichten erfassen darf (das ELW über die Melder-Ansicht).
LESE_ROLLEN = frozenset({Rolle.ELW, Rolle.BEOBACHTER})
MELDE_ROLLEN = frozenset({Rolle.MELDER, Rolle.ELW})

DB = Annotated[Session, Depends(get_db)]

WARTET = "Meldi wartet auf den Einsatzordner. Bitte kurz warten oder im ELW prüfen."
GEWECHSELT = "Der Einsatz wurde gewechselt. Die Seite lädt neu."


def current_anmeldung(
    request: Request, db: DB, einsatz_uid: Annotated[str | None, Header(alias="X-Meldi-Einsatz", max_length=64)] = None
) -> Anmeldung:
    # Vor 401: Der Einsatz läuft gleich weiter, sonst flögen beim Warten auf die NAS alle Handys zum Login.
    if get_settings().verwaltung_hinweis == "ordner_fehlt":
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, WARTET)
    anmeldung = auth_service.resolve_session(db, request.cookies.get(SESSION_COOKIE))
    if anmeldung is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Nicht angemeldet")
    # Das Cookie gilt nach einem Wechsel weiter. Ohne die Prüfung landete die Nachricht eines offenen Tabs im falschen
    # Einsatz. 412 statt 409, weil die Melder-Seite bei 409 Anhänge neu hochlädt und erneut sendet.
    if einsatz_uid is not None and einsatz_uid != anmeldung.einsatz.uid:
        raise HTTPException(status.HTTP_412_PRECONDITION_FAILED, GEWECHSELT)
    return anmeldung


def require_elw(anmeldung: Annotated[Anmeldung, Depends(current_anmeldung)]) -> Anmeldung:
    if anmeldung.rolle != Rolle.ELW:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Nur für ELW-Personal")
    return anmeldung


def require_lesen(anmeldung: Annotated[Anmeldung, Depends(current_anmeldung)]) -> Anmeldung:
    if anmeldung.rolle not in LESE_ROLLEN:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Nur für ELW-Personal und Beobachter")
    return anmeldung


def require_melden(anmeldung: Annotated[Anmeldung, Depends(current_anmeldung)]) -> Anmeldung:
    if anmeldung.rolle not in MELDE_ROLLEN:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Beobachter können keine Nachrichten erfassen")
    return anmeldung


@dataclass(frozen=True)
class Verwalter:
    name: str
    funktion: str


def finde_verwalter(request: Request, db: Session) -> Verwalter | None:
    """Wer die Einsätze verwalten darf. None ohne Anmeldung oder mit einer anderen Rolle.

    Ohne Einsatz gibt es keine Anmeldung in der Datenbank, dann zählt nur die Sitzung per Passwort.
    """
    token, settings = request.cookies.get(SESSION_COOKIE), get_settings()
    if token and settings.verwaltung:
        if sitzung := elw_sitzungen.finde(settings.data_dir, auth_service.token_hash(token)):
            return Verwalter(sitzung.name, sitzung.funktion)
    anmeldung = auth_service.resolve_session(db, token)
    if anmeldung is None or anmeldung.rolle != Rolle.ELW:
        return None
    return Verwalter(anmeldung.user.name, anmeldung.funktion)


def require_verwaltung(request: Request, db: DB) -> Verwalter:
    if verwalter := finde_verwalter(request, db):
        return verwalter
    if auth_service.resolve_session(db, request.cookies.get(SESSION_COOKIE)) is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Nicht angemeldet")
    raise HTTPException(status.HTTP_403_FORBIDDEN, "Nur für ELW-Personal")


_STANDARDPORTS = {"http": 80, "https": 443}


def _herkunft(url: str) -> tuple[str, str, int] | None:
    """Schema, Name und Port einer http(s)-Adresse. None, wenn sie nicht lesbar ist."""
    try:
        teile = urlsplit(url)
        port = teile.port
    except ValueError:
        return None
    if teile.scheme not in _STANDARDPORTS or not teile.hostname:
        return None
    return teile.scheme, teile.hostname, _STANDARDPORTS[teile.scheme] if port is None else port


def eigene_herkunft(verbindung: HTTPConnection) -> bool:
    """Kommt die Anfrage (Verbindungsaufbau oder HTTP) von einer Seite von Meldi selbst?

    Beim WebSocket greift weder CORS noch `SameSite` zwischen Diensten derselben Domain, das Cookie ginge mit.
    Ohne `Origin` kommt kein Browser, sondern ein Programm, das kein fremdes Cookie hat.
    """
    origin = verbindung.headers.get("origin")
    if origin is None:
        return True
    herkunft = _herkunft(origin)
    if herkunft is None:
        return False
    # Der Host deckt localhost, `npm run dev` und LAN-Test ab, die Adresse einen Proxy, der den Port aus dem Host streicht.
    host = f"{herkunft[0]}://{verbindung.headers.get('host', '')}"
    return herkunft in (_herkunft(host), _herkunft(get_settings().adresse))


LESENDE_METHODEN = frozenset({"GET", "HEAD", "OPTIONS"})
# Ohne Punkt am Ende: Das Formular macht daraus „Nicht übermittelt: …. Bitte erneut senden.“
FREMDE_ANFRAGE = (
    "Anfrage abgelehnt, sie kommt nicht von Meldi selbst. Am ELW den Reverse Proxy und die Adresse für Handys prüfen"
)


def fremde_aenderung(request: Request) -> bool:
    """True, wenn eine fremde Seite im Browser Daten ändern will.

    `SameSite=Strict` hält nur fremde Domains ab, nicht andere Dienste derselben Domain. `Sec-Fetch-Site` setzt der
    Browser selbst, und er hängt weder vom Host-Header noch von der Adresse ab. Deshalb gilt er allein, `Origin` nur,
    wenn er fehlt (alte Browser, Aufruf ohne HTTPS).
    """
    if request.method in LESENDE_METHODEN:
        return False
    site = request.headers.get("sec-fetch-site")
    if site is not None:
        return site != "same-origin"
    return not eigene_herkunft(request)


def websocket_anmeldung(ws: WebSocket, db: Session) -> Anmeldung | None:
    return auth_service.resolve_session(db, ws.cookies.get(SESSION_COOKIE))


CurrentAnmeldung = Annotated[Anmeldung, Depends(current_anmeldung)]
ElwAnmeldung = Annotated[Anmeldung, Depends(require_elw)]
LeseAnmeldung = Annotated[Anmeldung, Depends(require_lesen)]
MeldeAnmeldung = Annotated[Anmeldung, Depends(require_melden)]
VerwaltungAnmeldung = Annotated[Verwalter, Depends(require_verwaltung)]


def zugang_pruefen(request: Request, db: Session, code: str, rolle: Rolle | None = None) -> Zugang:
    """Code prüfen. 403 statt 401, weil das Frontend 401 als abgelaufene Sitzung behandelt."""
    try:
        return zugang_service.pruefen(db, code, rolle)
    except zugang_service.ZugangError as exc:
        if exc.fehlversuch and request.app.state.fehlversuche.zaehle():
            raise HTTPException(
                status.HTTP_429_TOO_MANY_REQUESTS, "Zu viele falsche Zugangscodes. Bitte in einer Minute erneut versuchen."
            ) from None
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc)) from None


def passwort_pruefen(request: Request, db: Session, passwort: str, *, einsatz_noetig: bool = True) -> str:
    """ELW-Passwort prüfen, gibt dessen Stand zurück. 403 statt 401 wie bei `zugang_pruefen`."""
    data_dir = get_settings().data_dir
    if elw_passwort.stand(data_dir) is None:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Es ist noch kein ELW-Passwort gesetzt. Am Server mit »meldi passwort« oder im Startfenster setzen.",
        )
    bremse: elw_passwort.Passwortbremse = request.app.state.passwort_bremse
    # uvicorn wertet X-Forwarded-For nur vom eigenen Proxy aus, hier steht also die Adresse des Geräts.
    absender = request.client.host if request.client is not None else "unbekannt"
    if not bremse.versuch(absender):
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS, "Zu viele Versuche. Bitte in einer Minute erneut versuchen."
        )
    stand = elw_passwort.pruefe(data_dir, passwort)
    if stand is None:
        log.warning("Falsches ELW-Passwort")
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Das ELW-Passwort ist falsch.")
    bremse.erfolg(absender)
    if einsatz_noetig and auth_service.aktiver_einsatz(db) is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, auth_service.kein_einsatz())
    return stand


def adresse(request: Request) -> str:
    """Basis der Links: MELDI_ADRESSE, sonst der Host der Anfrage (Entwicklung)."""
    if gesetzt := get_settings().adresse:
        return gesetzt.rstrip("/")
    host = request.headers.get("host", "")
    if not GUELTIGER_HOST.fullmatch(host):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Adresse unbekannt. Bitte MELDI_ADRESSE setzen.")
    return f"{request.url.scheme}://{host}"
