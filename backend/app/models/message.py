import enum
from datetime import datetime, timedelta

from sqlalchemy import JSON, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base, UTCDateTime, str_enum, utcnow


class Status(enum.StrEnum):
    NEU = "neu"
    GESICHTET = "gesichtet"
    ERLEDIGT = "erledigt"


class Eingabeart(enum.StrEnum):
    TEXT = "text"
    SPRACHE = "sprache"


# Normale Übertragung dauert Sekunden. Erst eine Minute darüber gilt eine Nachricht als nachgereicht.
NACHGEREICHT_NACH = timedelta(seconds=60)


def ist_nachgereicht(eingang_at: datetime, abgesendet_at: datetime | None, uhr_abweichung_s: int | None) -> bool:
    """Absenden am Handy (mit der Abweichung der Handy-Uhr auf Serverzeit umgerechnet) liegt über eine Minute zurück."""
    if abgesendet_at is None:
        return False
    return eingang_at - (abgesendet_at + timedelta(seconds=uhr_abweichung_s or 0)) > NACHGEREICHT_NACH


class Nachricht(Base):
    """Eine Nachricht eines Melders an eine Funktion, mit laufender Nummer je Einsatz."""

    __tablename__ = "nachricht"
    __table_args__ = (
        UniqueConstraint("einsatz_id", "lfd_nr"),
        UniqueConstraint("einsatz_id", "von_user_id", "sende_id", name="uq_nachricht_sende_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    einsatz_id: Mapped[int] = mapped_column(ForeignKey("einsatz.id"), index=True)
    lfd_nr: Mapped[int]

    # Wer
    von_funktion: Mapped[str] = mapped_column(String(80))
    von_user_id: Mapped[int] = mapped_column(ForeignKey("user.id"))
    anmeldung_id: Mapped[int] = mapped_column(ForeignKey("anmeldung.id"))
    # An wen
    an: Mapped[str] = mapped_column(String(120))
    an_funktion_id: Mapped[int | None] = mapped_column(ForeignKey("funktion.id"))
    # Was
    inhalt: Mapped[str] = mapped_column(Text)
    # Wann – eingang_at (Server) ist maßgeblich, erfasst_at (Handy-Uhr) nur informativ.
    erfasst_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    eingang_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    # Handy-Uhr beim Tipp auf Absenden. uhr_abweichung_s = eingang_at − Handy-Uhr beim Eingang, damit sich
    # erfasst_at und abgesendet_at auf die Serverzeit umrechnen lassen.
    abgesendet_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    uhr_abweichung_s: Mapped[int | None]

    status: Mapped[Status] = mapped_column(str_enum(Status), default=Status.NEU)

    # Herkunft der Feldinhalte für spätere Auswertung der Spracherkennung:
    # {"an": {"art": "sprache", "rohtext": "...", "modell": "large-v3-turbo"}, "inhalt": {...}}
    eingabe: Mapped[dict] = mapped_column(JSON, default=dict)

    # Vom Handy je Formular erzeugt: Ein wiederholtes Absenden (Antwort verloren, auch über eine neue Anmeldung
    # derselben Person) legt keine zweite Nachricht an.
    sende_id: Mapped[str | None] = mapped_column(String(64))
    # Ordner in der Einsatzablage, relativ zu MELDI_ABLAGE_DIR. Gespeichert statt berechnet, damit er sich nie
    # ändert (Zeitzone, Bezeichnung).
    ablage_ordner: Mapped[str | None] = mapped_column(String(300))

    @property
    def nachgereicht(self) -> bool:
        return ist_nachgereicht(self.eingang_at, self.abgesendet_at, self.uhr_abweichung_s)

    von_user = relationship("User", lazy="joined")
    einsatz = relationship("Einsatz", lazy="joined")
    anhaenge = relationship("Anhang", order_by="Anhang.id", lazy="selectin")
