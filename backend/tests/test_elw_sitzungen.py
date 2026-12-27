"""`elw-sitzungen.json`: ELW-Anmeldungen, die einen Einsatzwechsel überstehen."""

import json
import stat
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta, timezone

import pytest

from app import elw_sitzungen as es
from app import passwort
from app.api.deps import SESSION_COOKIE, finde_verwalter
from app.config import get_settings
from app.db import new_session
from app.models import Anmeldung, Einsatz
from app.services import auth_service

HASH = "a" * 64


@pytest.fixture
def data_dir(tmp_path):
    passwort.setze(tmp_path, "Löschzug-Geheim 2026")
    return tmp_path


def _sitzung(data_dir, token_hash=HASH, minuten=60, **felder) -> es.ElwSitzung:
    werte = {
        "token_hash": token_hash,
        "name": "Erika Müller",
        "funktion": "S2",
        "stand": passwort.stand(data_dir),
        "gueltig_bis": datetime.now(UTC) + timedelta(minutes=minuten),
    }
    return es.ElwSitzung(**(werte | felder))


def _hashes(data_dir) -> list[str]:
    return [e["token_hash"] for e in json.loads((data_dir / es.DATEI).read_text(encoding="utf-8"))]


def test_gemerkte_sitzung_kommt_unveraendert_zurueck(data_dir):
    sitzung = _sitzung(data_dir)
    andere = _sitzung(data_dir, "b" * 64, name="Zwei")
    es.merke(data_dir, sitzung)
    es.merke(data_dir, andere)
    assert es.finde(data_dir, HASH) == sitzung
    assert es.finde(data_dir, "c" * 64) is None
    assert es.gueltige(data_dir) == [sitzung, andere]


def test_zeitpunkte_stehen_in_utc_in_der_datei(data_dir):
    ortszeit = datetime.now(timezone(timedelta(hours=2))) + timedelta(hours=1)
    es.merke(data_dir, _sitzung(data_dir, gueltig_bis=ortszeit))
    text = json.loads((data_dir / es.DATEI).read_text(encoding="utf-8"))[0]["gueltig_bis"]
    assert text.endswith("+00:00") and datetime.fromisoformat(text) == ortszeit


def test_gleicher_hash_ersetzt_den_eintrag(data_dir):
    es.merke(data_dir, _sitzung(data_dir, name="Alt"))
    es.merke(data_dir, _sitzung(data_dir, name="Neu"))
    assert [s.name for s in es.gueltige(data_dir)] == ["Neu"]


def test_entfernen_trifft_nur_die_eine_sitzung(data_dir):
    es.merke(data_dir, _sitzung(data_dir))
    es.merke(data_dir, _sitzung(data_dir, "b" * 64))
    es.entferne(data_dir, HASH)
    assert _hashes(data_dir) == ["b" * 64]


def test_entfernen_ohne_treffer_legt_keine_datei_an(data_dir):
    es.entferne(data_dir, HASH)
    assert not (data_dir / es.DATEI).exists()


def test_abgelaufene_gelten_nicht_und_verschwinden_beim_schreiben(data_dir):
    abgelaufen = _sitzung(data_dir, gueltig_bis=datetime.now(UTC) - timedelta(seconds=1))
    eintrag = vars(abgelaufen) | {"gueltig_bis": abgelaufen.gueltig_bis.isoformat()}
    (data_dir / es.DATEI).write_text(json.dumps([eintrag]), encoding="utf-8")
    assert es.finde(data_dir, HASH) is None and es.gueltige(data_dir) == []
    es.merke(data_dir, _sitzung(data_dir, "b" * 64))
    assert _hashes(data_dir) == ["b" * 64]


def test_neues_passwort_beendet_alle_sitzungen(data_dir):
    es.merke(data_dir, _sitzung(data_dir))
    passwort.setze(data_dir, "Tanklöschfahrzeug 44")
    assert es.finde(data_dir, HASH) is None and es.gueltige(data_dir) == []


def test_ohne_passwortdatei_gilt_keine_sitzung(data_dir):
    es.merke(data_dir, _sitzung(data_dir))
    (data_dir / passwort.DATEI).unlink()
    assert es.gueltige(data_dir) == []


@pytest.mark.parametrize(
    "inhalt",
    [
        "", "{kaputt", "5", "null", '["x"]', '[{"token_hash": "a"}]',
        '[{"token_hash": 5, "name": "x", "funktion": "x", "stand": "x", "gueltig_bis": "2099-01-01T00:00:00+00:00"}]',
        '[{"token_hash": "a", "name": "x", "funktion": "x", "stand": "x", "gueltig_bis": "2099-01-01T00:00:00"}]',
    ],
    ids=["leer", "kein-json", "zahl", "null", "text", "felder-fehlen", "falscher-typ", "ohne-zeitzone"],
)
def test_kaputte_datei_heisst_keine_sitzungen_und_laesst_sich_ueberschreiben(data_dir, inhalt):
    (data_dir / es.DATEI).write_text(inhalt, encoding="utf-8")
    assert es.gueltige(data_dir) == [] and es.finde(data_dir, HASH) is None
    es.merke(data_dir, _sitzung(data_dir))
    assert es.finde(data_dir, HASH) is not None


def test_fehlende_datei_heisst_keine_sitzungen(data_dir):
    assert es.gueltige(data_dir) == []


def test_nur_die_eine_datei_und_nur_fuer_den_eigenen_benutzer_lesbar(data_dir):
    es.merke(data_dir, _sitzung(data_dir))
    es.entferne(data_dir, HASH)
    assert sorted(p.name for p in data_dir.iterdir()) == [passwort.DATEI, es.DATEI]
    if sys.platform != "win32":
        assert stat.S_IMODE((data_dir / es.DATEI).stat().st_mode) == 0o600


def test_gleichzeitiges_merken_verliert_keine_sitzung(data_dir):
    hashes = [f"{i:064x}" for i in range(24)]
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda h: es.merke(data_dir, _sitzung(data_dir, h)), hashes))
    assert sorted(_hashes(data_dir)) == hashes


def test_abgleich_laesst_den_zeitpunkt_einer_frueheren_abmeldung_stehen(elw):
    """Wer sich wann abgemeldet hat, bleibt nachvollziehbar, auch wenn der Einsatz später wieder startet."""
    frueher = datetime(2026, 1, 2, 3, 4, tzinfo=UTC)
    with new_session() as db:
        vorlage = db.query(Anmeldung).first()
        gemeinsam = {"user_id": vorlage.user_id, "einsatz_id": vorlage.einsatz_id, "rolle": vorlage.rolle,
                     "funktion": "S2", "gueltig_bis": vorlage.gueltig_bis, "passwort_stand": "x"}
        db.add(Anmeldung(token_hash="1" * 64, abgemeldet_at=frueher, **gemeinsam))
        db.add(Anmeldung(token_hash="2" * 64, **gemeinsam))
        db.commit()
        auth_service.gleiche_elw_sitzungen_ab(db, db.query(Einsatz).first())
    with new_session() as db:
        abgemeldet = {a.token_hash: a.abgemeldet_at for a in db.query(Anmeldung).all()}
    assert abgemeldet["1" * 64] == frueher
    assert abgemeldet["2" * 64] is not None


def test_verwalter_mit_code_traegt_name_und_funktion_fuer_das_log(elw, monkeypatch):
    monkeypatch.setenv("MELDI_VERWALTUNG", "true")
    get_settings.cache_clear()
    ich = elw.get("/api/auth/me").json()

    class Anfrage:
        cookies = {SESSION_COOKIE: elw.cookies[SESSION_COOKIE]}

    with new_session() as db:
        verwalter = finde_verwalter(Anfrage, db)
    assert (verwalter.name, verwalter.funktion) == (ich["name"], ich["funktion"])
