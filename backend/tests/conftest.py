import asyncio
import importlib.util
import os
import threading
from datetime import UTC, datetime, timedelta

os.environ["MELDI_COOKIE_SECURE"] = "false"  # TestClient spricht http://
os.environ["MELDI_STT_ENABLED"] = "false"

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from fastapi.testclient import TestClient

from app.config import get_settings
from app.db import init_engine, new_session
from app.main import create_app
from app.migrations import upgrade_database
from app.models import Rolle
from app.services import technik, zugang_service
from app.services.auth_service import aktiver_einsatz
from app.services.seed import neuer_einsatz
from app.starter import verbindung
from app.stt.base import Transcript, TranscribeHint


# Ohne die Gruppe `ui` (normales `uv sync`) laufen die übrigen Tests trotzdem.
collect_ignore = [] if importlib.util.find_spec("playwright") else ["ui"]


class FakeSTT:
    """Liefert vorgegebenen Text statt echter Erkennung.

    `antworten` wird der Reihe nach abgearbeitet (Text oder Exception), danach gilt `next_text`. Mit `anhalten()`
    bleibt die Erkennung hängen, bis `freigeben()` kommt. So lässt sich der Zustand „Erkenne …“ prüfen.
    """

    model_name = "fake"
    ready = True
    pending = 0

    def __init__(self) -> None:
        self.next_text = "Einsatzabschnitt Brand"
        self.antworten: list[str | Exception] = []
        self.calls: list[tuple[bytes, TranscribeHint]] = []
        self._frei = threading.Event()
        self._frei.set()

    def load(self) -> None:
        pass

    def anhalten(self) -> None:
        self._frei.clear()

    def freigeben(self) -> None:
        self._frei.set()

    async def transcribe(self, audio: bytes, hint: TranscribeHint) -> Transcript:
        self.calls.append((audio, hint))
        while not self._frei.is_set():
            await asyncio.sleep(0.01)  # nicht blockieren: Der Event-Loop bedient auch die übrigen Anfragen
        antwort = self.antworten.pop(0) if self.antworten else self.next_text
        if isinstance(antwort, Exception):
            raise antwort
        return Transcript(text=antwort, raw_text=antwort, model="fake", audio_seconds=2.0, processing_seconds=0.1)


_ECHTE_STANDARD_ORTE = verbindung.standard_orte


@pytest.fixture(autouse=True)
def keine_fremde_ca(monkeypatch):
    """Tests dürfen nie die echte CA des Entwicklers aus dem Profil (`~/.local/share/caddy`) in ihren Ordner kopieren."""
    monkeypatch.setattr(verbindung, "standard_orte", lambda: [])


@pytest.fixture
def echte_standard_orte():
    """Die ungepatchte Funktion, für Tests, die den Standardort selbst prüfen (mit Umgebung und Home im tmp_path)."""
    return _ECHTE_STANDARD_ORTE


@pytest.fixture
def db_url(tmp_path, monkeypatch):
    monkeypatch.setenv("MELDI_DATA_DIR", str(tmp_path))
    get_settings.cache_clear()
    init_engine()
    upgrade_database()
    with new_session() as db:
        neuer_einsatz(db, "Test-Einsatz")
    yield
    get_settings.cache_clear()


@pytest.fixture
def stt():
    return FakeSTT()


@pytest.fixture
def viel_platz(monkeypatch):
    """Meldet 100 GB frei, damit die Ampel nicht vom freien Platz des Testrechners abhängt (unter 5 GB wäre sie gelb)."""
    monkeypatch.setattr(technik, "freier_platz", lambda _pfad: (100 * 1024**3, 500 * 1024**3))


@pytest.fixture
def app(db_url, stt):
    return create_app(stt=stt, migrate=False)


@pytest.fixture
def ca_root(tmp_path, monkeypatch):
    """Eine Test-CA wie von Caddy: root.crt und daneben root.key. Wird zur Laufzeit erzeugt, nie versioniert."""
    schluessel = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Meldi Test Root")])
    jetzt = datetime.now(UTC)
    zertifikat = (
        x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(schluessel.public_key())
        .serial_number(x509.random_serial_number()).not_valid_before(jetzt - timedelta(hours=1))
        .not_valid_after(jetzt + timedelta(days=3650))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(schluessel, hashes.SHA256())
    )
    ordner = tmp_path / "ca"
    ordner.mkdir()
    pfad = ordner / "root.crt"
    pfad.write_bytes(zertifikat.public_bytes(serialization.Encoding.PEM))
    (ordner / "root.key").write_bytes(
        schluessel.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    )
    monkeypatch.setenv("MELDI_CA_ROOT", str(pfad))
    get_settings.cache_clear()
    yield pfad, zertifikat
    get_settings.cache_clear()


def code(rolle: str | Rolle) -> str:
    """Gültiger Zugangscode des aktiven Einsatzes, wie ihn der QR-Code im ELW enthält."""
    with new_session() as db:
        einsatz = aktiver_einsatz(db)
        assert einsatz is not None
        return zugang_service.sicherstellen(db, einsatz)[Rolle(rolle)].code


def login_daten(name: str, rolle: str, funktion: str | None = None, **extra) -> dict:
    return {"name": name, "rolle": rolle, "funktion": funktion, "zugang": code(rolle), **extra}


def _client(app, name: str, rolle: str, funktion: str) -> TestClient:
    c = TestClient(app)
    r = c.post("/api/auth/login", json=login_daten(name, rolle, funktion))
    assert r.status_code == 200, r.text
    return c


@pytest.fixture
def melder(app):
    with _client(app, "Melder 1", "melder", "EA Brand") as c:
        yield c


@pytest.fixture
def melder2(app):
    with _client(app, "Melder 2", "melder", "EA Wasserversorgung") as c:
        yield c


@pytest.fixture
def elw(app):
    with _client(app, "ELW", "elw", "ELW") as c:
        yield c


@pytest.fixture
def beobachter(app):
    with _client(app, "Beobachter", "beobachter", "Einsatzleiter") as c:
        yield c
