"""Zugangscodes als Links und QR-Codes. Das ELW gibt alle aus, Melder nur den Melder-Code."""

import io
import secrets
from typing import Annotated

import segno
from fastapi import APIRouter, BackgroundTasks, Header, HTTPException, Request, Response, status

from app.api.deps import DB, CurrentAnmeldung, ElwAnmeldung, adresse
from app.config import get_settings
from app.models import Anmeldung, Rolle
from app.schemas.zugang import StarterZugangOut, ZertifikatZugangOut, ZugangOut
from app.services import auth_service, ca, zugang_service

router = APIRouter(prefix="/api/zugang", tags=["zugang"])

KEINE_ADRESSE = (
    "Keine öffentliche Adresse eingestellt. QR-Codes gibt es, sobald im Datenordner in einstellungen.json "
    "»adresse« gesetzt ist."
)


def _ohne_adresse() -> bool:
    einstellungen = get_settings()
    return einstellungen.adresse_fehlt and not einstellungen.adresse


def _adresse_noetig() -> None:
    """409 statt Links, die auf Handys nicht funktionieren. Die ELW-Ansicht zeigt dann die Meldung."""
    if _ohne_adresse():
        raise HTTPException(status.HTTP_409_CONFLICT, KEINE_ADRESSE)


def _darf_zeigen(anmeldung: Anmeldung) -> tuple[Rolle, ...]:
    rollen = zugang_service.WEITERGABE[anmeldung.rolle]
    if not rollen:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Beobachter können keinen Zugang weitergeben")
    return rollen


def _liste(request: Request, db: DB, anmeldung: Anmeldung) -> list[ZugangOut]:
    rollen = _darf_zeigen(anmeldung)
    _adresse_noetig()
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


def _svg(link: str) -> Response:
    """Lokal erzeugt, kein externer Dienst. Schwarz auf Weiß, damit jede Kamera ihn auch im Dunkelmodus liest."""
    puffer = io.BytesIO()
    segno.make(link, error="m").save(
        puffer, kind="svg", border=4, dark="#000", light="#fff", omitsize=True, xmldecl=False
    )
    return Response(puffer.getvalue(), media_type="image/svg+xml")


def _zertifikat_link(request: Request) -> str:
    """Nur im lokalen Modus. Mit deSEC brauchen die Handys kein eigenes Zertifikat."""
    if not get_settings().ca_root.strip():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Kein lokales Zertifikat. Meldi läuft mit deSEC.")
    return ca.anleitung_link(adresse(request))


# Vor /{rolle}/…, sonst landet „zertifikat“ dort als ungültige Rolle.
@router.get("/zertifikat", response_model=ZertifikatZugangOut | None)
def zertifikat(anmeldung: ElwAnmeldung, request: Request) -> ZertifikatZugangOut | None:
    """None bei deSEC: Dann zeigt die ELW-Ansicht keinen Zertifikat-Code."""
    if not get_settings().ca_root.strip():
        return None
    link = _zertifikat_link(request)
    try:
        fingerabdruck: str | None = ca.lade_root(get_settings().ca_root).fingerabdruck
    except ca.KeinZertifikat:
        fingerabdruck = None
    return ZertifikatZugangOut(link=link, fingerabdruck=fingerabdruck)


@router.get("/zertifikat/qr.svg", response_class=Response)
def zertifikat_qr(anmeldung: ElwAnmeldung, request: Request) -> Response:
    return _svg(_zertifikat_link(request))


@router.get("/{rolle}/qr.svg", response_class=Response)
def qr(rolle: Rolle, anmeldung: CurrentAnmeldung, request: Request, db: DB) -> Response:
    if rolle not in _darf_zeigen(anmeldung):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Diesen Code gibt nur das ELW aus")
    _adresse_noetig()
    zugang = zugang_service.aktive(db, anmeldung.einsatz_id).get(rolle)
    if zugang is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Kein Code für diese Rolle")
    return _svg(zugang_service.link(zugang, adresse(request)))


@router.post("/{rolle}/ersetzen", response_model=list[ZugangOut] | None)
def ersetzen(
    rolle: Rolle, anmeldung: ElwAnmeldung, request: Request, background: BackgroundTasks, db: DB
) -> list[ZugangOut] | Response:
    """Neuer Code. Wer mit dem alten angemeldet ist, fliegt sofort hinaus, auch aus dem Live-Kanal.

    Auch ohne öffentliche Adresse möglich, ein Widerruf hängt nicht an ihr. Dann `204` ohne Links.
    """
    _, beendet = zugang_service.ersetzen(db, anmeldung.einsatz_id, rolle, anmeldung)
    for anmeldung_id in beendet:
        background.add_task(request.app.state.notifier.trenne_anmeldung, anmeldung_id)
    if _ohne_adresse():
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    return _liste(request, db, anmeldung)
