import hashlib
import logging
import secrets
from datetime import timedelta

from sqlalchemy import ColumnElement, and_, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import passwort
from app.config import get_settings
from app.db import utcnow
from app.models import Anmeldung, Einsatz, Rolle, User, Zugang
from app.services import ablage

log = logging.getLogger(__name__)

KEIN_EINSATZ = "Kein aktiver Einsatz – bitte im ELW das Startfenster prüfen"


class LoginError(Exception):
    pass


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def gueltig() -> ColumnElement[bool]:
    """SQL-Bedingung für gültige Anmeldungen, die einzige Stelle mit dieser Regel.

    Das Passwort setzt ein anderer Prozess, der die Datenbank nicht kennt. Deshalb zählt bei jeder Abfrage der Stand aus
    der Datei. Fehlt sie, gilt keine Anmeldung per Passwort.
    """
    ohne_passwort = Anmeldung.passwort_stand.is_(None)
    stand = passwort.stand(get_settings().data_dir)
    return and_(
        Anmeldung.abgemeldet_at.is_(None),
        Anmeldung.gueltig_bis >= utcnow(),
        ohne_passwort if stand is None else or_(ohne_passwort, Anmeldung.passwort_stand == stand),
    )


def aktiver_einsatz(db: Session) -> Einsatz | None:
    return db.scalars(select(Einsatz).where(Einsatz.ende.is_(None)).order_by(Einsatz.beginn.desc())).first()


def _user_zum_namen(db: Session, name: str) -> User:
    user = db.scalars(select(User).where(User.name == name)).first()
    if user is not None:
        return user
    user = User(name=name)
    db.add(user)
    try:
        db.commit()
    except IntegrityError:
        # Derselbe Name meldete sich gleichzeitig zum ersten Mal an.
        db.rollback()
        return db.scalars(select(User).where(User.name == name)).one()
    return user


def login(
    db: Session,
    name: str,
    funktion: str,
    rolle: Rolle,
    session_hours: int,
    zugang: Zugang | None = None,
    passwort_stand: str | None = None,
) -> tuple[Anmeldung, str]:
    """Legt eine Anmeldung im aktiven Einsatz an. Gibt (Anmeldung, Token) zurück.

    Code oder Passwort prüft vorher die API (`api/deps.py`). Name und Funktion sind Angaben der Person, sie
    dokumentieren, wer was geschrieben hat.
    """
    einsatz = aktiver_einsatz(db)
    if einsatz is None:
        raise LoginError(KEIN_EINSATZ)
    if zugang is not None and zugang.einsatz_id != einsatz.id:
        raise LoginError("Der Einsatz wurde gerade gewechselt. Bitte den neuen QR-Code im ELW scannen.")

    token = secrets.token_urlsafe(32)
    now = utcnow()
    anmeldung = Anmeldung(
        user=_user_zum_namen(db, name),
        einsatz_id=einsatz.id,
        rolle=rolle,
        funktion=funktion,
        token_hash=_token_hash(token),
        angemeldet_at=now,
        gueltig_bis=now + timedelta(hours=session_hours),
        zugang_id=zugang.id if zugang is not None else None,
        passwort_stand=passwort_stand,
    )
    db.add(anmeldung)
    db.commit()
    _raeume_beendete_auf(db)
    return anmeldung, token


def _raeume_beendete_auf(db: Session) -> None:
    """Löscht vorläufige Uploads abgemeldeter und abgelaufener Anmeldungen, sonst bleiben sie bis zum Serverstart."""
    try:
        # Erst die Ordner auflisten, dann die gültigen Anmeldungen abfragen: Andersherum träfe es eine Anmeldung, die
        # dazwischen entsteht und schon hochlädt.
        vorhanden = ablage.vorlaeufige_anmeldungen()
        gueltige = set(db.scalars(select(Anmeldung.id).where(gueltig())))
        for anmeldung_id in vorhanden:
            if anmeldung_id not in gueltige:
                ablage.verwerfen(anmeldung_id)
    except OSError as exc:
        log.warning("Alte Uploads nicht aufgeräumt: %s", type(exc).__name__)  # die Anmeldung geht vor


def resolve_session(db: Session, token: str | None) -> Anmeldung | None:
    if not token:
        return None
    return db.scalars(select(Anmeldung).where(Anmeldung.token_hash == _token_hash(token), gueltig())).first()


def logout(db: Session, anmeldung: Anmeldung) -> None:
    anmeldung.abgemeldet_at = utcnow()
    db.commit()
    ablage.verwerfen(anmeldung.id)  # nicht abgesendete Aufnahmen und Fotos


def aktive_anmeldungen(db: Session, einsatz_id: int) -> list[Anmeldung]:
    return list(
        db.scalars(
            select(Anmeldung)
            .where(Anmeldung.einsatz_id == einsatz_id, gueltig())
            .order_by(Anmeldung.angemeldet_at.desc())
        )
    )
