"""Status „gesichtet“ entfernen

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-18 10:00:00.000000

Im Betrieb war unklar, wofür „gesichtet“ gut ist. Was gesichtet, aber nicht erledigt war, ist wieder „neu“.
Jede Änderung an einer Nachricht braucht einen Audit-Eintrag: Er nennt die Person, die zuletzt „gesichtet“ gesetzt
hat, und als Funktion das Update. Die Spalte selbst bleibt (Enum ohne native Typ und ohne CHECK).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

from app.db import UTCDateTime, utcnow


revision: str = '0008'
down_revision: Union[str, Sequence[str], None] = '0007'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

FUNKTION = 'Meldi-Update'

audit_event = sa.table(
    'audit_event',
    sa.column('nachricht_id', sa.Integer),
    sa.column('user_id', sa.Integer),
    sa.column('funktion', sa.String),
    sa.column('aktion', sa.String),
    sa.column('zeitpunkt', UTCDateTime),
    sa.column('aenderungen', sa.JSON),
)


def upgrade() -> None:
    conn = op.get_bind()
    gesichtet = conn.execute(sa.text(
        "SELECT n.id, coalesce("
        "  (SELECT a.user_id FROM audit_event a WHERE a.nachricht_id = n.id AND a.aktion = 'status' "
        "   ORDER BY a.id DESC LIMIT 1), n.von_user_id) "
        "FROM nachricht n WHERE n.status = 'gesichtet'"
    )).fetchall()
    if not gesichtet:
        return
    jetzt = utcnow()
    conn.execute(audit_event.insert(), [
        {
            'nachricht_id': nachricht_id,
            'user_id': user_id,
            'funktion': FUNKTION,
            'aktion': 'status',
            'zeitpunkt': jetzt,
            'aenderungen': {'status': {'alt': 'gesichtet', 'neu': 'neu'}},
        }
        for nachricht_id, user_id in gesichtet
    ])
    conn.execute(sa.text("UPDATE nachricht SET status = 'neu' WHERE status = 'gesichtet'"))


def downgrade() -> None:
    pass  # Ohne „gesichtet“ gibt es nichts zurückzuwandeln, die Audit-Einträge bleiben (append-only).
