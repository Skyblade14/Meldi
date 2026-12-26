"""ELW-Zugang per Passwort, alte ELW-Codes beenden

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-26 12:00:00.000000

ELW-QR-Codes gibt es nicht mehr. Gedruckte oder fotografierte eines laufenden Einsatzes gälten sonst weiter. Den neuen
Code fürs Startfenster legt der Serverstart an (zugang_service.sicherstellen). audit_event bleibt unberührt.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

from app.db import UTCDateTime, utcnow


revision: str = '0009'
down_revision: Union[str, Sequence[str], None] = '0008'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('anmeldung', sa.Column('passwort_stand', sa.String(length=32), nullable=True))

    jetzt = sa.bindparam('jetzt', utcnow(), type_=UTCDateTime())
    op.execute(sa.text(
        "UPDATE anmeldung SET abgemeldet_at = :jetzt WHERE abgemeldet_at IS NULL "
        "AND zugang_id IN (SELECT id FROM zugang WHERE rolle = 'elw')"
    ).bindparams(jetzt))
    op.execute(sa.text(
        "UPDATE zugang SET ersetzt_at = :jetzt WHERE ersetzt_at IS NULL AND rolle = 'elw'"
    ).bindparams(jetzt))


def downgrade() -> None:
    op.drop_column('anmeldung', 'passwort_stand')
