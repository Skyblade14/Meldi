"""Die unverhandelbaren Regeln aus CLAUDE.md, maschinell geprüft."""

import ast
import json
import logging
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import BACKEND_DIR, PROJECT_DIR
from app.services import ablage
from tests.conftest import code, login_daten
from tests.test_rechte import FREMDE_ABLEHNUNG

FRONTEND = PROJECT_DIR / "frontend"
DIST = FRONTEND / "dist"
APP = BACKEND_DIR / "app"

CSP = (
    "default-src 'self'; connect-src 'self' ws://testserver wss://testserver; img-src 'self' data: blob:; "
    "style-src 'self' 'unsafe-inline'; frame-ancestors 'none'"
)

# Kommen in gebündelten Bibliotheken als Kennungen oder Links in Fehlertexten vor, werden aber nie aufgerufen.
ERLAUBTE_URLS = re.compile(r"https?://(www\.w3\.org/|vuejs\.org|vue-i18n\.intlify\.dev|github\.com/vuejs|github\.com/MikeKovarik/exifr|ns\.adobe\.com|purl\.org|cipa\.jp)")


def _imports_aus_code(code_text: str, modulname: str, ist_paket: bool = False) -> set[str]:
    """Alle importierten Module als absolute Namen. Relative Importe werden anhand von `modulname` aufgelöst, bei
    `from a import b` kommt auch `a.b` dazu (b kann ein Untermodul sein)."""
    paket = modulname.split(".") if ist_paket else modulname.split(".")[:-1]
    module: set[str] = set()
    for knoten in ast.walk(ast.parse(code_text)):
        if isinstance(knoten, ast.Import):
            module |= {a.name for a in knoten.names}
        elif isinstance(knoten, ast.ImportFrom):
            basis = paket[: len(paket) - (knoten.level - 1)] if knoten.level else []
            name = ".".join([*basis, *([knoten.module] if knoten.module else [])])
            if name:
                module.add(name)
                module |= {f"{name}.{a.name}" for a in knoten.names}
    return module


def _imports(pfad: Path) -> set[str]:
    teile = pfad.relative_to(BACKEND_DIR).with_suffix("").parts
    ist_paket = teile[-1] == "__init__"
    modulname = ".".join(teile[:-1] if ist_paket else teile)
    return _imports_aus_code(pfad.read_text(encoding="utf-8"), modulname, ist_paket)


def _modulebene_imports(pfad: Path) -> set[str]:
    """Imports auf Modulebene, auch in `if`/`try`, aber nicht in Funktionen und nicht in `if TYPE_CHECKING`."""
    module: set[str] = set()

    def besuche(knoten: ast.AST) -> None:
        if isinstance(knoten, ast.Import):
            module.update(a.name for a in knoten.names)
        elif isinstance(knoten, ast.ImportFrom) and knoten.module:
            module.add(knoten.module)
        elif isinstance(knoten, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            return
        elif isinstance(knoten, ast.If) and "TYPE_CHECKING" in ast.unparse(knoten.test):
            for k in knoten.orelse:
                besuche(k)
            return
        for kind in ast.iter_child_nodes(knoten):
            besuche(kind)

    for k in ast.parse(pfad.read_text(encoding="utf-8")).body:
        besuche(k)
    return module


def test_import_aufloesung_relativ_und_untermodule():
    code_text = "from . import engines\nfrom .engines import whisper\nfrom ..db import x\nimport os\nfrom app.stt import katalog"
    assert _imports_aus_code(code_text, "app.stt.fabrik") == {
        "app.stt", "app.stt.engines", "app.stt.engines.whisper", "app.db", "app.db.x", "os", "app.stt.katalog",
    }
    assert "app.stt.engines" in _imports_aus_code("from .. import engines", "app.stt.engines.whisper")
    assert _imports_aus_code("from . import a", "app.stt", ist_paket=True) == {"app.stt", "app.stt.a"}


def test_modulebene_imports_erkennt_if_try_aber_nicht_funktionen(tmp_path):
    quelle = (
        "import numpy\nif x:\n    import torch\ntry:\n    from faster_whisper import W\nexcept E:\n    pass\n"
        "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    import transformers\n"
        "def f():\n    import onnx\n"
    )
    datei = tmp_path / "beispiel.py"
    datei.write_text(quelle, encoding="utf-8")
    assert _modulebene_imports(datei) == {"numpy", "torch", "faster_whisper", "typing"}


def test_csp_ist_exakt_festgeschrieben(app):
    with TestClient(app) as c:
        assert c.get("/api/health").headers["content-security-policy"] == CSP


def test_csp_nimmt_keinen_manipulierten_host_auf(app):
    with TestClient(app) as c:
        csp = c.get("/api/health", headers={"Host": "boese.example; script-src *"}).headers["content-security-policy"]
    assert "boese" not in csp and "script-src" not in csp
    assert "connect-src 'self';" in csp


def test_csp_gilt_auch_fuer_die_seiten(app):
    with TestClient(app) as c:
        assert c.get("/elw/").headers["content-security-policy"] == CSP


def test_mikrofon_nur_fuer_die_eigene_seite(app):
    with TestClient(app) as c:
        assert c.get("/api/health").headers["permissions-policy"] == "microphone=(self), camera=(), geolocation=()"


@pytest.mark.parametrize("pfad", ["/api/health", "/api/auth/funktionen", "/api/auth/me", "/api/gibtsnicht"])
def test_api_antworten_werden_nie_gecacht(app, pfad):
    with TestClient(app) as c:
        assert c.get(pfad).headers["cache-control"] == "no-store"


def test_ablehnung_fremder_seiten_traegt_sicherheitsheader(app):
    with TestClient(app) as c:
        r = c.post("/api/auth/login", json={}, headers={"Sec-Fetch-Site": "cross-site"})
    assert r.status_code == 403
    assert r.json() == {"detail": FREMDE_ABLEHNUNG}
    assert r.headers["content-security-policy"] == CSP
    assert r.headers["cache-control"] == "no-store"
    assert r.headers["permissions-policy"] == "microphone=(self), camera=(), geolocation=()"
    assert r.headers["referrer-policy"] == "no-referrer"
    assert r.headers["x-content-type-options"] == "nosniff"


def test_keine_externen_urls_im_gebauten_frontend():
    if not DIST.is_dir():
        pytest.skip("frontend/dist fehlt")
    funde = [
        f"{datei.relative_to(DIST)}: {treffer}"
        for datei in DIST.rglob("*")
        if datei.suffix in {".html", ".js", ".css", ".map"}
        for treffer in re.findall(r"https?://[^\s\"'`)<>]+", datei.read_text(encoding="utf-8"))
        if not ERLAUBTE_URLS.match(treffer)
    ]
    assert funde == []


def _frontend_quellen() -> list[Path]:
    return [p for p in (FRONTEND / "src").rglob("*") if p.suffix in {".ts", ".vue"} and not p.name.endswith(".test.ts")]


# Wo eine Browser-API ausnahmsweise vorkommen darf (Offline-Puffer der Melder-Seite, docs/archiv/plan-offline.md).
# Test-Dateien (*.test.ts) sind ausgenommen und dürfen fake-indexeddb nutzen.
ERLAUBT_IN = {
    "indexedDB": {"melder/puffer.ts"},
    "serviceWorker": {"melder/main.ts", "melder/sw.ts"},
}


@pytest.mark.parametrize("verboten", ["SpeechRecognition", "localStorage", "sessionStorage", "indexedDB", "serviceWorker"])
def test_verbotene_browser_apis_nicht_im_quellcode(verboten):
    erlaubt = ERLAUBT_IN.get(verboten, set())
    funde = [
        p.relative_to(FRONTEND / "src").as_posix()
        for p in _frontend_quellen()
        if verboten in p.read_text(encoding="utf-8") and p.relative_to(FRONTEND / "src").as_posix() not in erlaubt
    ]
    assert funde == []


SW_QUELLEN = [FRONTEND / "src/melder/sw.ts", FRONTEND / "src/melder/sw-logik.ts"]


def test_service_worker_beantwortet_nur_die_melder_seite():
    """`respondWith` steht genau einmal, hinter dem Abgleich mit Navigation und Build-Liste. Die API kommt nie vor."""
    quelle = SW_QUELLEN[0].read_text(encoding="utf-8")
    logik = SW_QUELLEN[1].read_text(encoding="utf-8")
    assert quelle.count(".respondWith(") == 1  # der Aufruf, nicht die Typdeklaration
    assert "respondWith" not in logik
    assert re.search(r"if \(aktion\)\s+e\.respondWith\(", quelle)
    assert "entscheide(e.request" in quelle.split(".respondWith(")[0]
    for text in (quelle, logik):
        assert "/api" not in text
        assert "zugang" not in text.lower()
    # Der Abgleich lässt nur Navigation und die Liste durch
    assert 'return build.dateien.includes(url.pathname) ? "cache-zuerst" : null;' in logik
    assert 'anfrage.method !== "GET"' in logik


def test_gebauter_service_worker_enthaelt_nur_melder_dateien():
    worker = DIST / "melder/sw.js"
    if not worker.is_file():
        pytest.skip("frontend/dist fehlt")
    text = worker.read_text(encoding="utf-8")
    assert "/api" not in text
    assert "__MELDI_BUILD__" not in text
    treffer = re.search(r"\{\"hash\":\"[0-9a-f]+\",\"dateien\":\[[^\]]*\]\}", text)
    assert treffer, "Build-Liste fehlt im Worker"
    liste = json.loads(treffer.group())["dateien"]
    assert "/melder/" in liste
    # Neben den Bundles nur das Favicon, das Vite unverändert aus frontend/public kopiert
    assert all(p in ("/melder/", "/icon.svg") or p.startswith("/assets/") for p in liste)
    assert all((DIST / p.lstrip("/")).exists() for p in liste if p != "/melder/")
    elw = (DIST / "elw/index.html").read_text(encoding="utf-8")
    eigene_elw = set(re.findall(r'"(/assets/elw-[^"]+)"', elw))
    assert eigene_elw and not eigene_elw & set(liste)


def test_puffer_enthaelt_keinen_zugangscode():
    """Zugangscodes gehören nie in den Puffer, nicht einmal als Verweis auf `shared/zugang.ts`."""
    puffer = FRONTEND / "src/melder/puffer.ts"
    if puffer.exists():
        assert "zugang" not in puffer.read_text(encoding="utf-8").lower()


def test_aufnahme_bleibt_roh():
    """Mit Echounterdrückung liefert Android Telefonie-Audio, die Erkennung bricht ein."""
    quelle = (FRONTEND / "src/shared/useRecorder.ts").read_text(encoding="utf-8")
    assert "roh: { echoCancellation: false, noiseSuppression: false, autoGainControl: false }" in quelle


@pytest.mark.parametrize(
    ("paket", "verboten"),
    [
        ("stt", ("app.api", "app.services", "app.models", "app.db", "fastapi")),
        ("starter", ("app.api", "app.services", "app.models", "app.db", "fastapi", "sqlalchemy")),
        ("models", ("app.api", "app.services", "app.stt")),
        ("services", ("app.api",)),
    ],
)
def test_abhaengigkeitsrichtung(paket, verboten):
    funde = [
        f"{datei.relative_to(APP)}: {modul}"
        for datei in (APP / paket).rglob("*.py")
        for modul in _imports(datei)
        if modul.startswith(verboten)
    ]
    assert funde == []


def test_zugangscodes_stehen_nie_im_log_oder_in_der_ablage(app, elw, melder, caplog):
    """Wer Log oder NAS-Ablage sieht, darf damit keinen Zugang bekommen."""
    caplog.set_level(logging.DEBUG)
    codes = {code(r) for r in ("melder", "beobachter", "elw")}
    with TestClient(app) as c:
        c.post("/api/auth/login", json=login_daten("Neu", "melder", "EA Brand"))
        c.post("/api/auth/login", json={**login_daten("Neu", "melder", "EA Brand"), "zugang": "falsch"})
        c.get("/api/auth/funktionen", headers={"X-Meldi-Zugang": "auch-falsch"})
    elw.get("/api/zugang")
    elw.get("/api/zugang/elw/qr.svg")
    melder.post("/api/messages", json={"an": "ELW", "inhalt": "Lage stabil"})
    for rolle in ("melder", "beobachter", "elw"):
        elw.post(f"/api/zugang/{rolle}/ersetzen")
    codes |= {code(r) for r in ("melder", "beobachter", "elw")}

    log = "\n".join(r.getMessage() for r in caplog.records)
    assert "ersetzt" in log and "Falscher Zugangscode" in log  # die Einträge gibt es, nur ohne Code
    dateien = [p for p in ablage.wurzel().rglob("*") if p.is_file()]
    assert any(p.name == "nachricht.json" for p in dateien) and any(p.name == "einsatz.json" for p in dateien)
    inhalte = log + "".join(p.read_text(encoding="utf-8", errors="replace") for p in dateien)
    for c in codes | {"falsch", "auch-falsch"}:
        assert c not in inhalte


def _python_dateien() -> list[Path]:
    return [d for d in APP.rglob("*.py")]


@pytest.mark.parametrize(
    ("paket", "erlaubt"),
    [
        ("faster_whisper", "stt/engines/whisper.py"),
        ("torch", "stt/engines/cohere.py"),
        ("transformers", "stt/engines/cohere.py"),
    ],
)
def test_schwere_pakete_nur_in_ihrer_engine(paket, erlaubt):
    funde = [
        str(datei.relative_to(APP))
        for datei in _python_dateien()
        if any(m == paket or m.startswith(paket + ".") for m in _imports(datei))
        and datei.relative_to(APP).as_posix() != erlaubt
    ]
    assert funde == []


def test_keine_engine_ausserhalb_von_stt_importiert():
    """Alle anderen sprechen nur mit SpeechToText und der Fabrik. tools/stt_bench darf Engines direkt nutzen."""
    funde = [
        str(datei.relative_to(APP))
        for datei in _python_dateien()
        if datei.relative_to(APP).parts[0] != "stt" and any(m.startswith("app.stt.engines") for m in _imports(datei))
    ]
    assert funde == []


@pytest.mark.parametrize("paket", ["faster_whisper", "torch", "transformers"])
def test_schwere_pakete_nur_in_funktionen_der_engine(paket):
    """Sonst kostet schon der Serverstart die Importzeit, auch mit einem anderen Modell."""
    funde = [
        str(datei.relative_to(APP))
        for datei in (APP / "stt" / "engines").glob("*.py")
        if any(m == paket or m.startswith(paket + ".") for m in _modulebene_imports(datei))
    ]
    assert funde == []


@pytest.mark.parametrize("pfad", ["/api/docs", "/api/openapi.json", "/redoc", "/docs/oauth2-redirect"])
def test_api_beschreibung_ist_abgeschaltet(app, elw, pfad):
    """Sie war ohne Anmeldung offen, und die Oberflächen dazu verweisen auf CDNs."""
    with TestClient(app) as ohne_anmeldung:
        assert ohne_anmeldung.get(pfad).status_code == 404
    assert elw.get(pfad).status_code == 404
