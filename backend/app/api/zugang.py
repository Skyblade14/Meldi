"""Zugangscodes als Links und QR-Codes. Das ELW gibt alle aus, Melder nur den Melder-Code."""

import io
import secrets
from typing import Annotated

import segno
from fastapi import APIRouter, BackgroundTasks, Header, HTTPException, Request, Response, status

from app.api.deps import DB, CurrentAnmeldung, ElwAnmeldung, adresse
from app.config import get_settings
from app.models import Anmeldung, Rolle
from app.schemas.zugang import StarterZugangOut, ZugangOut
from app.services import auth_service, zugang_service

router = APIRouter(prefix="/api/zugang", tags=["zugang"])


def _darf_zeigen(anmeldung: Anmeldung) -> tuple[Rolle, ...]:
    rollen = zugang_service.WEITERGABE[anmeldung.rolle]
    if not rollen:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Beobachter können keinen Zugang weitergeben")
    return rollen


def _liste(request: Request, db: DB, anmeldung: Anmeldung) -> list[ZugangOut]:
    rollen = _darf_zeigen(anmeldung)
    basis = adresse(request)
    zugaenge = zugang_service.aktive(db, anmeldung.einsatz_id)
    return [
        ZugangOut(rolle=r, link=zugang_service.link(zugaenge[r], basis), erstellt_at=zugaenge[r].erstellt_at)
        for r in rollen
        if r in zugaenge
    ]


@router.get("", response_model=list[ZugangOut])
def zugaenge(anmeldung: CurrentAnmeldung, request: Request, db: DB) -> list[ZugangOut]:
    return _liste(request, db, anmeldung)


@router.get("/starter", response_model=StarterZugangOut, include_in_schema=False)
def starter(request: Request, db: DB, token: Annotated[str, Header(alias="X-Meldi-Starter")] = "") -> StarterZugangOut:
    """Nur für das Startfenster, das das Token beim Start an den Server gibt.

    Hinter Caddy kommt jede Anfrage von 127.0.0.1, die Absenderadresse taugt also nicht als Prüfung. Ohne Token
    sieht der Endpunkt aus, als gäbe es ihn nicht.
    """
    erwartet = get_settings().starter_token
    if not erwartet or not secrets.compare_digest(token.encode(), erwartet.encode()):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not Found")
    einsatz = auth_service.aktiver_einsatz(db)
    if einsatz is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Kein aktiver Einsatz")
    links = zugang_service.links(zugang_service.sicherstellen(db, einsatz), adresse(request))
    return StarterZugangOut(melder=links[Rolle.MELDER], elw=links[Rolle.ELW])


@router.get("/{rolle}/qr.svg", response_class=Response)
def qr(rolle: Rolle, anmeldung: CurrentAnmeldung, request: Request, db: DB) -> Response:
    """Lokal erzeugt, kein externer Dienst. Schwarz auf Weiß, damit jede Kamera ihn auch im Dunkelmodus liest."""
    if rolle not in _darf_zeigen(anmeldung):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Diesen Code gibt nur das ELW aus")
    zugang = zugang_service.aktive(db, anmeldung.einsatz_id).get(rolle)
    if zugang is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Kein Code für diese Rolle")
    puffer = io.BytesIO()
    segno.make(zugang_service.link(zugang, adresse(request)), error="m").save(
        puffer, kind="svg", border=4, dark="#000", light="#fff", omitsize=True, xmldecl=False
    )
    return Response(puffer.getvalue(), media_type="image/svg+xml")


@router.post("/{rolle}/ersetzen", response_model=list[ZugangOut])
def ersetzen(
    rolle: Rolle, anmeldung: ElwAnmeldung, request: Request, background: BackgroundTasks, db: DB
) -> list[ZugangOut]:
    """Neuer Code. Wer mit dem alten angemeldet ist, fliegt sofort hinaus, auch aus dem Live-Kanal."""
    _, beendet = zugang_service.ersetzen(db, anmeldung.einsatz_id, rolle, anmeldung)
    for anmeldung_id in beendet:
        background.add_task(request.app.state.notifier.trenne_anmeldung, anmeldung_id)
    return _liste(request, db, anmeldung)
