"""Migrationen gegen eine Datenbank mit echten Daten – leere Datenbanken verdecken Fehler (Fremdschlüssel)."""

import json

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.config import get_settings
from app.db import Base, get_engine, init_engine, new_session
from app.migrations import alembic_config
from app.models import AuditEvent, Nachricht, Status

DATEN_0001 = [
    "INSERT INTO einsatz (id, bezeichnung, beginn, naechste_lfd_nr) VALUES (1, 'Alt', '2026-11-01 10:00:00', 2)",
    "INSERT INTO user (id, name, rolle, pin_hash, aktiv) VALUES (1, 'Melder 1', 'melder', 'x', 1)",
    "INSERT INTO anmeldung (id, user_id, einsatz_id, funktion, token_hash, angemeldet_at, gueltig_bis) "
    "VALUES (1, 1, 1, 'EA Brand', 'abc', '2026-11-01 10:00:00', '2026-11-02 10:00:00')",
    "INSERT INTO nachricht (id, einsatz_id, lfd_nr, von_funktion, von_user_id, anmeldung_id, an, inhalt, "
    "prioritaet, eingang_at, status, eingabe) VALUES (1, 1, 1, 'EA Brand', 1, 1, 'ELW', 'Feuer aus', 'blitz', "
    "'2026-11-01 10:05:00', 'neu', '{}')",
    "INSERT INTO audit_event (id, nachricht_id, user_id, funktion, aktion, zeitpunkt, aenderungen) "
    "VALUES (1, 1, 1, 'EA Brand', 'erstellt', '2026-11-01 10:05:00', '{}')",
]


@pytest.fixture
def db_0001(tmp_path, monkeypatch):
    monkeypatch.setenv("MELDI_DATA_DIR", str(tmp_path))
    get_settings.cache_clear()
    init_engine()
    command.upgrade(alembic_config(), "0001")
    with get_engine().begin() as conn:
        for sql in DATEN_0001:
            conn.execute(text(sql))
    yield
    get_settings.cache_clear()


def spalten(tabelle: str) -> set[str]:
    with get_engine().connect() as conn:
        return {row[1] for row in conn.exec_driver_sql(f"PRAGMA table_info({tabelle})")}


def test_upgrade_und_downgrade_mit_daten(db_0001):
    command.upgrade(alembic_config(), "head")
    assert "prioritaet" not in spalten("nachricht")
    assert not {"rolle", "pin_hash", "aktiv"} & spalten("user")
    with get_engine().connect() as conn:
        assert conn.execute(text("SELECT inhalt FROM nachricht")).scalar_one() == "Feuer aus"
        assert conn.execute(text("SELECT count(*) FROM audit_event")).scalar_one() == 1
        assert conn.execute(text("SELECT rolle FROM anmeldung")).scalar_one() == "melder"
        assert conn.exec_driver_sql("PRAGMA foreign_keys").scalar_one() == 1  # wieder aktiv
        # Nach dem Update braucht jede Anmeldung einen Zugangscode, offene Anmeldungen sind beendet.
        assert conn.execute(text("SELECT abgemeldet_at IS NOT NULL, zugang_id FROM anmeldung")).one() == (1, None)
        assert conn.execute(text("SELECT count(*) FROM zugang")).scalar_one() == 0  # Codes erst beim Start
        trigger = {r[0] for r in conn.exec_driver_sql("SELECT name FROM sqlite_master WHERE type='trigger'")}
    assert trigger == {"audit_event_kein_update", "audit_event_kein_delete"}
    with get_engine().begin() as conn:
        tabellen = {r[0] for r in conn.exec_driver_sql("SELECT name FROM sqlite_master WHERE type='table'")}
        # Daten für den Rückweg: ein ersetzter Code, auf den die Anmeldung verweist
        conn.execute(text(
            "INSERT INTO zugang (id, einsatz_id, rolle, code, erstellt_at, ersetzt_at, ersetzt_von_anmeldung_id) "
            "VALUES (1, 1, 'melder', 'x', '2026-11-01 10:00:00', '2026-11-01 11:00:00', 1)"
        ))
        conn.execute(text("UPDATE anmeldung SET zugang_id = 1"))
    assert not any(t.startswith("_alembic_tmp") for t in tabellen)

    command.downgrade(alembic_config(), "0005")
    assert "zugang_id" not in spalten("anmeldung")
    with get_engine().connect() as conn:
        tabellen = {r[0] for r in conn.exec_driver_sql("SELECT name FROM sqlite_master WHERE type='table'")}
        assert conn.execute(text("SELECT funktion FROM anmeldung")).scalar_one() == "EA Brand"
    assert "zugang" not in tabellen

    command.downgrade(alembic_config(), "0003")
    with get_engine().connect() as conn:
        assert conn.execute(text('SELECT rolle FROM "user"')).scalar_one() == "melder"

    command.downgrade(alembic_config(), "0001")
    with get_engine().connect() as conn:
        assert conn.execute(text("SELECT prioritaet FROM nachricht")).scalar_one() == "normal"


def _nachricht_sql(nachricht_id: int, user_id: int, anmeldung_id: int, lfd_nr: int, sende_id: str) -> str:
    return (
        "INSERT INTO nachricht (id, einsatz_id, lfd_nr, von_funktion, von_user_id, anmeldung_id, an, inhalt, "
        f"eingang_at, status, eingabe, sende_id) VALUES ({nachricht_id}, 1, {lfd_nr}, 'EA Brand', {user_id}, "
        f"{anmeldung_id}, 'ELW', 'Test', '2026-11-01 10:05:00', 'neu', '{{}}', '{sende_id}')"
    )


def test_0007_sende_id_gilt_je_person_und_einsatz(db_0001):
    command.upgrade(alembic_config(), "0006")
    with get_engine().begin() as conn:
        conn.execute(text("UPDATE nachricht SET sende_id = 'altesende1' WHERE id = 1"))
        conn.execute(text("INSERT INTO user (id, name) VALUES (2, 'Melder 2')"))
        for anmeldung_id, user_id in ((2, 1), (3, 2)):
            conn.execute(text(
                "INSERT INTO anmeldung (id, user_id, einsatz_id, funktion, token_hash, angemeldet_at, gueltig_bis, "
                f"rolle) VALUES ({anmeldung_id}, {user_id}, 1, 'EA Brand', 'h{anmeldung_id}', "
                "'2026-11-01 10:00:00', '2026-11-02 10:00:00', 'melder')"
            ))
        # Alte Eindeutigkeit je Anmeldung: dieselbe Sende-ID über eine zweite Anmeldung wäre noch möglich
        conn.execute(text(_nachricht_sql(2, 1, 2, 2, "altesende1")))
        conn.execute(text("DELETE FROM nachricht WHERE id = 2"))

    command.upgrade(alembic_config(), "0007")
    assert {"abgesendet_at", "uhr_abweichung_s"} <= spalten("nachricht")
    assert "uid" in spalten("einsatz")
    with get_engine().connect() as conn:
        uid = conn.execute(text("SELECT uid FROM einsatz")).scalar_one()
        assert len(uid) == 32 and int(uid, 16) >= 0
        assert conn.execute(text("SELECT inhalt, sende_id, abgesendet_at FROM nachricht")).one() == (
            "Feuer aus", "altesende1", None
        )
        assert conn.execute(text("SELECT count(*) FROM audit_event")).scalar_one() == 1
        trigger = {r[0] for r in conn.exec_driver_sql("SELECT name FROM sqlite_master WHERE type='trigger'")}
    assert trigger == {"audit_event_kein_update", "audit_event_kein_delete"}

    # Neue Eindeutigkeit: dieselbe Person, andere Anmeldung -> abgewiesen. Andere Person -> erlaubt.
    with pytest.raises(IntegrityError), get_engine().begin() as conn:
        conn.execute(text(_nachricht_sql(2, 1, 2, 2, "altesende1")))
    with get_engine().begin() as conn:
        conn.execute(text(_nachricht_sql(3, 2, 3, 3, "altesende1")))
        conn.execute(text("DELETE FROM nachricht WHERE id = 3"))

    command.downgrade(alembic_config(), "0006")
    assert not {"abgesendet_at", "uhr_abweichung_s"} & spalten("nachricht")
    assert "uid" not in spalten("einsatz")
    with get_engine().connect() as conn:
        assert conn.execute(text("SELECT sende_id FROM nachricht")).scalar_one() == "altesende1"
        trigger = {r[0] for r in conn.exec_driver_sql("SELECT name FROM sqlite_master WHERE type='trigger'")}
    assert trigger == {"audit_event_kein_update", "audit_event_kein_delete"}
    with get_engine().begin() as conn:  # wieder je Anmeldung
        conn.execute(text(_nachricht_sql(2, 1, 2, 2, "altesende1")))
    with pytest.raises(IntegrityError), get_engine().begin() as conn:
        conn.execute(text(_nachricht_sql(3, 1, 2, 3, "altesende1")))


def test_modelle_und_migrationen_stimmen_ueberein(db_url):
    with get_engine().connect() as conn:
        kontext = MigrationContext.configure(conn, opts={"compare_type": True})
        assert compare_metadata(kontext, Base.metadata) == []


@pytest.fixture
def audit_id(melder) -> int:
    melder.post("/api/messages", json={"an": "ELW", "inhalt": "Lage stabil"})
    with new_session() as db:
        return db.query(AuditEvent).one().id


@pytest.mark.parametrize(
    "sql", ["UPDATE audit_event SET funktion = 'gefaelscht' WHERE id = :id", "DELETE FROM audit_event WHERE id = :id"]
)
def test_audit_ist_append_only(audit_id, sql):
    with pytest.raises(DBAPIError, match="append-only"), get_engine().begin() as conn:
        conn.execute(text(sql), {"id": audit_id})
    with new_session() as db:
        assert db.get(AuditEvent, audit_id).funktion == "EA Brand"


def test_0008_gesichtet_wird_neu_mit_audit(db_0001):
    command.upgrade(alembic_config(), "0007")
    with get_engine().begin() as conn:
        conn.execute(text("INSERT INTO user (id, name) VALUES (2, 'Erika ELW')"))
        conn.execute(text("UPDATE nachricht SET status = 'gesichtet' WHERE id = 1"))
        conn.execute(text(
            "INSERT INTO audit_event (nachricht_id, user_id, funktion, aktion, zeitpunkt, aenderungen) VALUES "
            "(1, 2, 'ELW', 'status', '2026-11-01 10:06:00', '{\"status\": {\"alt\": \"neu\", \"neu\": \"gesichtet\"}}')"
        ))
        conn.execute(text(_nachricht_sql(2, 1, 1, 2, "zweite")))
        conn.execute(text("UPDATE nachricht SET status = 'erledigt' WHERE id = 2"))

    command.upgrade(alembic_config(), "0008")
    with get_engine().connect() as conn:
        assert conn.execute(text("SELECT id, status FROM nachricht ORDER BY id")).all() == [(1, "neu"), (2, "erledigt")]
        neu = conn.execute(text(
            "SELECT nachricht_id, user_id, funktion, aktion, aenderungen FROM audit_event ORDER BY id DESC LIMIT 1"
        )).one()
        assert conn.execute(text("SELECT count(*) FROM audit_event")).scalar_one() == 3
    assert neu[:4] == (1, 2, "Meldi-Update", "status")
    assert json.loads(neu[4]) == {"status": {"alt": "gesichtet", "neu": "neu"}}
    with new_session() as db:  # liest sich mit dem Enum ohne „gesichtet“
        assert [n.status for n in db.scalars(select(Nachricht).order_by(Nachricht.id))] == [Status.NEU, Status.ERLEDIGT]
        assert db.get(AuditEvent, 3).zeitpunkt.tzinfo is not None

    command.downgrade(alembic_config(), "0007")
    with get_engine().connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM audit_event")).scalar_one() == 3


def test_0009_passwort_stand_hin_und_zurueck(db_0001):
    command.upgrade(alembic_config(), "0008")
    with get_engine().begin() as conn:
        for zid, rolle in ((1, "elw"), (2, "melder")):
            conn.execute(text(
                "INSERT INTO zugang (id, einsatz_id, rolle, code, erstellt_at) "
                f"VALUES ({zid}, 1, '{rolle}', 'code-{rolle}', '2026-11-01 10:00:00')"
            ))
        audit = conn.execute(text("SELECT count(*) FROM audit_event")).scalar_one()
    assert "passwort_stand" not in spalten("anmeldung")

    command.upgrade(alembic_config(), "0009")
    assert "passwort_stand" in spalten("anmeldung")
    with get_engine().connect() as conn:
        assert conn.execute(text("SELECT id FROM zugang WHERE ersetzt_at IS NULL")).scalars().all() == [2]
        assert conn.execute(text("SELECT count(*) FROM audit_event")).scalar_one() == audit

    vorher = spalten("anmeldung")
    command.downgrade(alembic_config(), "0008")
    assert spalten("anmeldung") == vorher - {"passwort_stand"}
    with get_engine().connect() as conn:  # beendete Codes bleiben beendet
        assert conn.execute(text("SELECT id FROM zugang WHERE ersetzt_at IS NULL")).scalars().all() == [2]
    command.upgrade(alembic_config(), "head")
    assert spalten("anmeldung") == vorher
