"""Einsätze im Browser anlegen, fortsetzen, wechseln und beenden. Nur mit `meldi server`, sonst macht das Startfenster das.

Eigenes Präfix, damit ein Proxy die Verwaltung nach außen sperren kann. Synchrone Endpunkte: Sie greifen auf die NAS zu.
"""

import logging
from collections.abc import Callable
from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response, status

from app.api.auth import beende_bisherige, merke_elw_sitzung, setze_cookie
from app.api.deps import DB, SESSION_COOKIE, VerwaltungAnmeldung, Verwalter, finde_verwalter, passwort_pruefen
from app.config import get_settings
from app.db import utcnow
from app.models import Rolle
from app.schemas.verwaltung import (
    AnlegenRequest,
    AnmeldenRequest,
    EinsaetzeOut,
    EinsatzOut,
    FortsetzenRequest,
    HauptordnerOut,
    StatusOut,
    VerwalterOut,
    WechselOut,
)
from app.services import auth_service, einsatz_service

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/verwaltung", tags=["verwaltung"])

_STATUS = {
    einsatz_service.NichtGefunden: status.HTTP_404_NOT_FOUND,
    einsatz_service.Konflikt: status.HTTP_409_CONFLICT,
    einsatz_service.NichtErreichbar: status.HTTP_503_SERVICE_UNAVAILABLE,
}


def _nur_serverbetrieb() -> None:
    if not get_settings().verwaltung:
        raise HTTPException(status.HTTP_409_CONFLICT, "Die Einsätze verwaltet auf diesem Rechner das Startfenster.")


def _verwalter_im_serverbetrieb(verwalter: VerwaltungAnmeldung) -> Verwalter:
    _nur_serverbetrieb()  # erst nach der Rechteprüfung
    return verwalter


ServerVerwalter = Annotated[Verwalter, Depends(_verwalter_im_serverbetrieb)]


@router.get("/status", response_model=StatusOut)
def zustand(request: Request, db: DB) -> StatusOut:
    if not get_settings().verwaltung:
        return StatusOut(aktiv=False, einsatz_laeuft=False, angemeldet=False, start_id="")
    return StatusOut(
        aktiv=True,
        einsatz_laeuft=einsatz_service.laufende_kennung() is not None,
        angemeldet=finde_verwalter(request, db) is not None,
        start_id=request.app.state.start_id,
    )


@router.post("/anmelden", response_model=VerwalterOut, dependencies=[Depends(_nur_serverbetrieb)])
def anmelden(
    body: AnmeldenRequest, request: Request, response: Response, background: BackgroundTasks, db: DB
) -> VerwalterOut:
    stand = passwort_pruefen(request, db, body.passwort, einsatz_noetig=False)
    beende_bisherige(request, db, background)
    stunden = get_settings().session_hours
    if auth_service.aktiver_einsatz(db) is not None:
        anmeldung, token = auth_service.login(
            db, body.name, body.funktion, Rolle.ELW, stunden, passwort_stand=stand
        )
        gueltig_bis = anmeldung.gueltig_bis
    else:
        token, gueltig_bis = auth_service.neues_token(), utcnow() + timedelta(hours=stunden)
    merke_elw_sitzung(token, body.name, body.funktion, stand, gueltig_bis)
    setze_cookie(response, token)
    return VerwalterOut(name=body.name, funktion=body.funktion)


@router.post("/abmelden", status_code=204)
def abmelden(_: ServerVerwalter, request: Request, response: Response, background: BackgroundTasks, db: DB) -> None:
    beende_bisherige(request, db, background)
    response.delete_cookie(SESSION_COOKIE, path="/")


@router.get("/einsaetze", response_model=EinsaetzeOut)
def einsaetze(_: ServerVerwalter, request: Request) -> EinsaetzeOut:
    haupt = einsatz_service.hauptordner()
    return EinsaetzeOut(
        start_id=request.app.state.start_id,
        aktiv=einsatz_service.laufende_kennung(),
        hinweis=get_settings().verwaltung_hinweis,
        hauptordner=HauptordnerOut(pfad=str(haupt.pfad) if haupt.pfad else None, erreichbar=haupt.erreichbar),
        einsaetze=[
            EinsatzOut(
                kennung=e.kennung,
                bezeichnung=e.bezeichnung,
                beginn=e.beginn,
                nachrichten=e.nachrichten,
                ordner=str(e.ordner) if e.ordner else None,
                ordner_fehlt=e.ordner_fehlt,
                zuletzt=e.zuletzt,
            )
            for e in einsatz_service.liste(haupt)
        ],
    )


def _wechsle(
    request: Request, background: BackgroundTasks, verwalter: Verwalter, aktion: str, bereite_vor: Callable[[], str | None]
) -> WechselOut:
    """Höchstens ein Wechsel je Serverlauf: Nach Erfolg bleibt die Sperre belegt, der Server startet gleich neu."""
    sperre = request.app.state.wechsel_sperre
    if not sperre.acquire(blocking=False):
        raise HTTPException(status.HTTP_409_CONFLICT, "Es läuft schon ein Einsatzwechsel. Bitte kurz warten.")
    try:
        kennung = bereite_vor()
    except einsatz_service.EinsatzFehler as exc:
        sperre.release()
        raise HTTPException(_STATUS[type(exc)], str(exc)) from exc
    except BaseException:
        sperre.release()
        raise
    # Ohne Bezeichnung: Sie steht schon in der Akte, und das Log lesen auch andere.
    log.warning("Einsatz %s durch %s (%s), Server startet neu", aktion, verwalter.name, verwalter.funktion)
    background.add_task(request.app.state.neustart)
    return WechselOut(kennung=kennung, start_id=request.app.state.start_id)


@router.post("/einsaetze", response_model=WechselOut, status_code=202)
def anlegen(body: AnlegenRequest, verwalter: ServerVerwalter, request: Request, background: BackgroundTasks) -> WechselOut:
    return _wechsle(
        request, background, verwalter, "angelegt", lambda: einsatz_service.anlegen(body.bezeichnung, body.lokal)
    )


@router.post("/einsaetze/{kennung}/fortsetzen", response_model=WechselOut, status_code=202)
def fortsetzen(
    kennung: str, body: FortsetzenRequest, verwalter: ServerVerwalter, request: Request, background: BackgroundTasks
) -> WechselOut:
    return _wechsle(
        request, background, verwalter, "fortgesetzt",
        lambda: einsatz_service.fortsetzen(kennung, body.neuer_ordner, body.lokal),
    )


@router.post("/beenden", response_model=WechselOut, status_code=202)
def beenden(verwalter: ServerVerwalter, request: Request, background: BackgroundTasks) -> WechselOut:
    return _wechsle(request, background, verwalter, "beendet", einsatz_service.beenden)
