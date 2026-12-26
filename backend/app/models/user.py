import enum
from datetime import datetime

from sqlalchemy import ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base, UTCDateTime, str_enum, utcnow


class Rolle(enum.StrEnum):
    MELDER = "melder"
    ELW = "elw"
    BEOBACHTER = "beobachter"  # liest mit (z.B. Einsatzleiter am Handy), erfasst und ändert nichts


class User(Base):
    """Eine Person, nur über den selbst angegebenen Namen bekannt. Den Zugang regeln der Code (`Zugang`)
    und das gemeinsame ELW-Passwort (`app/passwort.py`), ein Passwort je Person gibt es nicht."""

    __tablename__ = "user"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)


class Anmeldung(Base):
    """Eine Anmeldung eines Users in einer Funktion während eines Einsatzes (= Session)."""

    __tablename__ = "anmeldung"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("user.id"))
    einsatz_id: Mapped[int] = mapped_column(ForeignKey("einsatz.id"))
    # Gehört zur Anmeldung: Dieselbe Person kann als Melder und im ELW arbeiten.
    rolle: Mapped[Rolle] = mapped_column(str_enum(Rolle))
    funktion: Mapped[str] = mapped_column(String(80))
    # SHA-256 des Session-Tokens; das Token selbst liegt nur im Cookie.
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    angemeldet_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    gueltig_bis: Mapped[datetime] = mapped_column(UTCDateTime)
    abgemeldet_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    # Mit welchem Code die Anmeldung entstand. Wird er ersetzt, endet sie. Leer nur bei Anmeldungen vor den Codes.
    zugang_id: Mapped[int | None] = mapped_column(ForeignKey("zugang.id", name="fk_anmeldung_zugang_id"))
    # Mit welchem ELW-Passwort die Anmeldung entstand. Wird es neu gesetzt, endet sie. Leer bei Anmeldungen per Code.
    passwort_stand: Mapped[str | None] = mapped_column(String(32))

    user: Mapped[User] = relationship(lazy="joined")
    einsatz = relationship("Einsatz", lazy="joined")
