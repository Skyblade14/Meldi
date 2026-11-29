"""Zugang per Code je Einsatz und Rolle, offene Anmeldungen beenden

Revision ID: 0006
Revises: 0005
Create Date: 2026-11-29 14:35:30.492198

Die Codes selbst legt der Server beim Start an (zugang_service.sicherstellen), keine Geheimnisse in Migrationen.
audit_event bleibt unberührt, seine Trigger bestehen weiter.
"""
from datetime import UTC, datetime
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

import app.db


# revision identifiers, used by Alembic.
revision: str = '0006'
down_revision: Union[str, Sequence[str], None] = '0005'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

ROLLE = sa.Enum('melder', 'elw', 'beobachter', name='rolle', native_enum=False, length=20)
FK_ANMELDUNG_ZUGANG = 'fk_anmeldung_zugang_id'


def upgrade() -> None:
    op.create_table('zugang',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('einsatz_id', sa.Integer(), nullable=False),
    sa.Column('rolle', ROLLE, nullable=False),
    sa.Column('code', sa.String(length=64), nullable=False),
    sa.Column('erstellt_at', app.db.UTCDateTime(), nullable=False),
    sa.Column('ersetzt_at', app.db.UTCDateTime(), nullable=True),
    sa.Column('ersetzt_von_anmeldung_id', sa.Integer(), nullable=True),
    sa.ForeignKeyConstraint(['einsatz_id'], ['einsatz.id'], ),
    sa.ForeignKeyConstraint(['ersetzt_von_anmeldung_id'], ['anmeldung.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_zugang_aktiv', 'zugang', ['einsatz_id', 'rolle'], unique=True,
                    sqlite_where=sa.text('ersetzt_at IS NULL'))

    with op.batch_alter_table('anmeldung', schema=None) as batch_op:
        batch_op.add_column(sa.Column('zugang_id', sa.Integer(), nullable=True))
        batch_op.create_foreign_key(FK_ANMELDUNG_ZUGANG, 'zugang', ['zugang_id'], ['id'])

    # Bisher war die Rolle frei wählbar. Nach dem Update muss sich jede Anmeldung mit einem Code ausweisen.
    jetzt = datetime.now(UTC).replace(tzinfo=None).isoformat(sep=' ')
    op.execute(sa.text('UPDATE anmeldung SET abgemeldet_at = :jetzt WHERE abgemeldet_at IS NULL').bindparams(jetzt=jetzt))


def downgrade() -> None:
    with op.batch_alter_table('anmeldung', schema=None) as batch_op:
        batch_op.drop_constraint(FK_ANMELDUNG_ZUGANG, type_='foreignkey')
        batch_op.drop_column('zugang_id')

    op.drop_index('ix_zugang_aktiv', table_name='zugang', sqlite_where=sa.text('ersetzt_at IS NULL'))
    op.drop_table('zugang')
