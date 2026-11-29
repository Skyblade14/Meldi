from datetime import datetime

from sqlalchemy import ForeignKey, Index, String, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base, UTCDateTime, str_enum, utcnow
from app.models.user import Rolle


class Zugang(Base):
    """Zugangscode eines Einsatzes für eine Rolle, verteilt per QR-Code. Ersetzte Codes bleiben als Nachweis stehen."""

    __tablename__ = "zugang"
    # Höchstens ein gültiger Code je Einsatz und Rolle.
    __table_args__ = (
        Index("ix_zugang_aktiv", "einsatz_id", "rolle", unique=True, sqlite_where=text("ersetzt_at IS NULL")),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    einsatz_id: Mapped[int] = mapped_column(ForeignKey("einsatz.id"))
    rolle: Mapped[Rolle] = mapped_column(str_enum(Rolle))
    # Klartext statt Hash: Das ELW muss den QR-Code jederzeit wieder anzeigen können. Der Code liegt auf demselben
    # Rechner wie die Nachrichten, die er schützt, und verfällt mit dem Einsatz.
    code: Mapped[str] = mapped_column(String(64))
    erstellt_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    ersetzt_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    # use_alter: anmeldung verweist ihrerseits auf zugang. Ohne die Angabe warnt SQLAlchemy vor dem Zyklus.
    ersetzt_von_anmeldung_id: Mapped[int | None] = mapped_column(ForeignKey("anmeldung.id", use_alter=True))

    def erlaubt(self, rolle: Rolle) -> bool:
        """Der ELW-Code öffnet alle Ansichten, die übrigen nur die eigene."""
        return self.rolle == Rolle.ELW or self.rolle == rolle
