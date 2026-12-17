"""Offline-Puffer: Einsatz-Kennung, Handy-Zeiten, Sende-ID über Anmeldungen hinweg

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-17 10:00:00.000000

Der Umbau von `nachricht` (batch_alter_table) lässt `audit_event` und seine Trigger unberührt: Die Trigger hängen an
`audit_event`, nicht an `nachricht`, und Fremdschlüssel sind während der Migration aus (siehe env.py).
"""
import secrets
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

import app.db


# revision identifiers, used by Alembic.
revision: str = '0007'
down_revision: Union[str, Sequence[str], None] = '0006'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table('einsatz', schema=None) as batch_op:
        batch_op.add_column(sa.Column('uid', sa.String(length=32), nullable=True))
    conn = op.get_bind()
    for (einsatz_id,) in conn.execute(sa.text('SELECT id FROM einsatz')).fetchall():
        conn.execute(
            sa.text('UPDATE einsatz SET uid = :uid WHERE id = :id'), {'uid': secrets.token_hex(16), 'id': einsatz_id}
        )
    with op.batch_alter_table('einsatz', schema=None) as batch_op:
        batch_op.alter_column('uid', existing_type=sa.String(length=32), nullable=False)

    with op.batch_alter_table('nachricht', schema=None) as batch_op:
        batch_op.add_column(sa.Column('abgesendet_at', app.db.UTCDateTime(), nullable=True))
        batch_op.add_column(sa.Column('uhr_abweichung_s', sa.Integer(), nullable=True))
        batch_op.drop_constraint('uq_nachricht_sende_id', type_='unique')
        batch_op.create_unique_constraint('uq_nachricht_sende_id', ['einsatz_id', 'von_user_id', 'sende_id'])


def downgrade() -> None:
    # Die alte Eindeutigkeit (je Anmeldung) ist enger als die neue (je Person im Einsatz): Daten, die die neue
    # erfüllen, erfüllen auch sie.
    with op.batch_alter_table('nachricht', schema=None) as batch_op:
        batch_op.drop_constraint('uq_nachricht_sende_id', type_='unique')
        batch_op.create_unique_constraint('uq_nachricht_sende_id', ['anmeldung_id', 'sende_id'])
        batch_op.drop_column('uhr_abweichung_s')
        batch_op.drop_column('abgesendet_at')

    with op.batch_alter_table('einsatz', schema=None) as batch_op:
        batch_op.drop_column('uid')
