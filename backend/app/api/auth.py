from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Header, HTTPException, Request, Response, status

from app.api.deps import DB, SESSION_COOKIE, CurrentAnmeldung, ElwAnmeldung, passwort_pruefen, zugang_pruefen
from app import elw_sitzungen
from app.config import get_settings
from app.schemas.auth import AnmeldungOut, FunktionOut, LoginRequest, MeOut
from app.services import auth_service

router = APIRouter(prefix="/api/auth", tags=["auth"])


def _me(anmeldung) -> MeOut:
    return MeOut(
        name=anmeldung.user.name,
        rolle=anmeldung.rolle,
        funktion=anmeldung.funktion,
        einsatz=anmeldung.einsatz.bezeichnung,
        einsatz_uid=anmeldung.einsatz.uid,
    )


def beende_bisherige(request: Request, db: DB, background: BackgroundTasks) -> None:
    """Meldet das Cookie dieses Browsers ab, im laufenden Einsatz und in der Verwaltung. Ohne Anmeldung passiert nichts."""
    settings, token = get_settings(), request.cookies.get(SESSION_COOKIE)
    if bisher := auth_service.resolve_session(db, token):
        auth_service.logout(db, bisher)
        background.add_task(request.app.state.notifier.trenne_anmeldung, bisher.id)
    elif token and settings.verwaltung:
        elw_sitzungen.entferne(settings.data_dir, auth_service.token_hash(token))  # ohne Einsatz steht sie nur dort


def setze_cookie(response: Response, token: str) -> None:
    settings = get_settings()
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=settings.session_hours * 3600,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="strict",
        path="/",
    )


def merke_elw_sitzung(token: str, name: str, funktion: str, stand: str, gueltig_bis: datetime) -> None:
    """Nur im Serverbetrieb: Die Anmeldung per Passwort übersteht so den nächsten Einsatzwechsel."""
    settings = get_settings()
    if settings.verwaltung:
        sitzung = elw_sitzungen.ElwSitzung(auth_service.token_hash(token), name, funktion, stand, gueltig_bis)
        elw_sitzungen.merke(settings.data_dir, sitzung)


@router.get("/funktionen", response_model=list[FunktionOut])
def funktionen(
    request: Request, db: DB, code: Annotated[str | None, Header(alias="X-Meldi-Zugang", max_length=64)] = None
) -> list[FunktionOut]:
    """Funktionen des aktiven Einsatzes für die Auswahl beim Login.

    Vor der Anmeldung nur mit gültigem Code. Er kommt als Header, damit er in keinem Zugriffslog landet.
    """
    if auth_service.resolve_session(db, request.cookies.get(SESSION_COOKIE)) is None:
        if not code:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Nicht angemeldet")
        zugang_pruefen(request, db, code)
    einsatz = auth_service.aktiver_einsatz(db)
    return [FunktionOut(id=f.id, name=f.name) for f in einsatz.funktionen] if einsatz else []


@router.post("/login", response_model=MeOut)
def login(body: LoginRequest, request: Request, response: Response, background: BackgroundTasks, db: DB) -> MeOut:
    settings = get_settings()
    # Beides vor dem Abmelden: Ein falscher Code und ein falsches Passwort ändern nichts.
    zugang = zugang_pruefen(request, db, body.zugang, body.rolle) if body.zugang is not None else None
    stand = passwort_pruefen(request, db, body.passwort) if body.passwort is not None else None
    # Wer die Ansicht wechselt, meldet sich neu an. Die alte Anmeldung darf nicht als aktiv stehen bleiben.
    beende_bisherige(request, db, background)
    try:
        anmeldung, token = auth_service.login(
            db, body.name, body.funktion, body.rolle, settings.session_hours, zugang, stand
        )
    except auth_service.LoginError as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, str(exc)) from None
    if stand is not None:
        merke_elw_sitzung(token, anmeldung.user.name, anmeldung.funktion, stand, anmeldung.gueltig_bis)
    setze_cookie(response, token)
    return _me(anmeldung)


@router.get("/me", response_model=MeOut)
def me(anmeldung: CurrentAnmeldung) -> MeOut:
    return _me(anmeldung)


@router.post("/logout", status_code=204)
def logout(anmeldung: CurrentAnmeldung, request: Request, response: Response, background: BackgroundTasks, db: DB) -> None:
    auth_service.logout(db, anmeldung)
    background.add_task(request.app.state.notifier.trenne_anmeldung, anmeldung.id)
    response.delete_cookie(SESSION_COOKIE, path="/")


@router.get("/anmeldungen", response_model=list[AnmeldungOut])
def anmeldungen(anmeldung: ElwAnmeldung, db: DB) -> list[AnmeldungOut]:
    """Wer gerade angemeldet ist. Wer nicht hierher gehört, fliegt über „Code ersetzen“ hinaus."""
    return [
        AnmeldungOut(name=a.user.name, rolle=a.rolle, funktion=a.funktion, angemeldet_at=a.angemeldet_at)
        for a in auth_service.aktive_anmeldungen(db, anmeldung.einsatz_id)
    ]
