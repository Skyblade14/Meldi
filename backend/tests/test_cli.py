"""`meldi modell laden` mit gefälschtem Hub: Dateien landen in der Cache-Struktur von huggingface_hub, nichts geht ins Netz."""

import dataclasses
import hashlib
import io
import os
from pathlib import Path

import pytest

from app import cli, passwort
from app.config import Settings
from app.stt import fabrik, katalog, laden
from app.stt.base import Faehigkeiten

INHALT = b"gewichte-fuer-den-test" * 100
SHA = hashlib.sha256(INHALT).hexdigest()
REVISION = "a" * 40


def fake_modell(sha=SHA, extra=None, kennung="test-modell", repo="test/modell"):
    return katalog.Modell(
        kennung=kennung,
        anzeigename="Testmodell",
        beschreibung="",
        engine="cohere",
        repo=repo,
        revision=REVISION,
        sha256={"model.safetensors": sha},
        download_mb=1,
        ram_mb=1,
        faehigkeiten=Faehigkeiten(prompt=False, hotwords=False, segmente=False),
        extra=extra,
        allow_patterns=("config.json", "model.safetensors"),
    )


@pytest.fixture
def hub(monkeypatch, tmp_path):
    """Ersetzt snapshot_download. `hub.aufrufe` sammelt die Argumente, `hub.inhalt` ist der Inhalt der Gewichte."""
    import huggingface_hub

    class Hub:
        aufrufe: list[dict] = []
        inhalt = INHALT
        umgebung: dict = {}

    def snapshot_download(repo, **kw):
        Hub.aufrufe.append({"repo": repo, **kw})
        Hub.umgebung = {k: os.environ.get(k) for k in ("HF_HUB_OFFLINE", "HF_HUB_DISABLE_TELEMETRY")}
        wurzel = tmp_path / "models" / ("models--" + repo.replace("/", "--"))
        snapshot = wurzel / "snapshots" / kw["revision"]
        (wurzel / "blobs").mkdir(parents=True, exist_ok=True)
        snapshot.mkdir(parents=True, exist_ok=True)
        for name, inhalt in (("config.json", b"{}"), ("model.safetensors", Hub.inhalt)):
            blob = wurzel / "blobs" / hashlib.sha1(inhalt + name.encode()).hexdigest()
            blob.write_bytes(inhalt)
            try:
                (snapshot / name).symlink_to(blob)
            except OSError:  # Windows ohne Symlinks: huggingface_hub kopiert dann ebenfalls
                (snapshot / name).write_bytes(inhalt)
        # wie snapshot_download in huggingface_hub 2.x: Netz-Balken und Platten-Balken, beide in Bytes
        netz = kw["tqdm_class"](total=0, unit="B", name="huggingface_hub.snapshot_download.transfer")
        platte = kw["tqdm_class"](total=0, unit="B", name=laden.BALKEN_GESCHRIEBEN)
        for _ in range(4):
            netz.update(len(Hub.inhalt))
            platte.update(len(Hub.inhalt))
        return str(snapshot)

    monkeypatch.setattr(katalog, "KATALOG", (*katalog.KATALOG, fake_modell()))
    monkeypatch.setattr(huggingface_hub, "snapshot_download", snapshot_download)
    monkeypatch.setattr(cli, "get_settings", lambda: Settings(_env_file=None, stt_model_dir=tmp_path / "models"))
    monkeypatch.setattr(huggingface_hub.constants, "HF_HUB_OFFLINE", True)  # laden() setzt es um, Test stellt es zurück
    Hub.aufrufe = []
    Hub.inhalt = INHALT
    return Hub


def laden_aufrufen(*argv):
    cli.main(["modell", "laden", *argv])


def test_laden_erfolgreich_mit_pin_und_mustern(hub, tmp_path, capsys):
    laden_aufrufen("test-modell")
    (aufruf,) = hub.aufrufe
    assert aufruf["repo"] == "test/modell" and aufruf["revision"] == REVISION
    assert aufruf["cache_dir"] == str(tmp_path / "models")
    assert aufruf["allow_patterns"] == ["config.json", "model.safetensors"]
    assert laden.pruefe("test-modell", tmp_path / "models")
    assert "Fertig" in capsys.readouterr().out


def test_falsche_pruefsumme_loescht_die_dateien_und_endet_mit_fehler(hub, monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(katalog, "KATALOG", (*katalog.KATALOG, fake_modell(sha="0" * 64, kennung="falsch", repo="test/falsch")))
    anderes = tmp_path / "models" / "models--test--anderes" / "snapshots" / "x"
    anderes.mkdir(parents=True)
    (anderes / "model.safetensors").write_bytes(b"fremd")
    with pytest.raises(SystemExit) as exc:
        laden_aufrufen("falsch")
    assert exc.value.code not in (0, None)
    assert "Prüfsumme" in str(exc.value.code)
    wurzel = tmp_path / "models" / "models--test--falsch"
    assert not (wurzel / "snapshots" / REVISION).exists()
    assert not any((wurzel / "blobs").iterdir())
    assert (anderes / "model.safetensors").read_bytes() == b"fremd"  # andere Modelle bleiben
    assert not laden.pruefe("falsch", tmp_path / "models")


def test_loeschen_laesst_blobs_anderer_revisionen_stehen(tmp_path):
    modell = fake_modell()
    wurzel = tmp_path / "models--test--modell"
    (wurzel / "blobs").mkdir(parents=True)
    gemeinsam = wurzel / "blobs" / "gemeinsam"
    gemeinsam.write_bytes(b"x")
    eigen = wurzel / "blobs" / "eigen"
    eigen.write_bytes(b"y")
    for rev, blobs in ((REVISION, [gemeinsam, eigen]), ("b" * 40, [gemeinsam])):
        ordner = wurzel / "snapshots" / rev
        ordner.mkdir(parents=True)
        for i, blob in enumerate(blobs):
            try:
                (ordner / f"d{i}").symlink_to(blob)
                symlinks = True
            except OSError:  # Windows ohne Symlink-Recht: huggingface_hub kopiert dann, Blobs gibt es keine
                (ordner / f"d{i}").write_bytes(blob.read_bytes())
                symlinks = False
    laden.loesche_snapshot(modell, tmp_path)
    assert not (wurzel / "snapshots" / REVISION).exists()
    assert (wurzel / "snapshots" / ("b" * 40) / "d0").exists()
    assert gemeinsam.exists()
    if symlinks:
        assert not eigen.exists()


def test_pruefsumme_ueber_den_inhalt_nicht_den_blobnamen(hub, tmp_path):
    laden_aufrufen("test-modell")
    blobs = list((tmp_path / "models" / "models--test--modell" / "blobs").iterdir())
    assert SHA not in {b.name for b in blobs}  # Blob-Name ist hier nicht der SHA-256, trotzdem gilt das Modell als gut
    assert laden.pruefe("test-modell", tmp_path / "models")


def test_pruefe_erkennt_verfaelschte_und_fehlende_gewichte(hub, tmp_path):
    models = tmp_path / "models"
    assert not laden.pruefe("test-modell", models)
    assert not laden.pruefe("gibt-es-nicht", models)
    laden_aufrufen("test-modell")
    assert laden.pruefe("test-modell", models)
    gewichte = models / "models--test--modell" / "snapshots" / REVISION / "model.safetensors"
    gewichte.resolve().write_bytes(INHALT + b"!")
    assert not laden.pruefe("test-modell", models)


def test_unbekannte_kennung_nennt_die_bekannten(hub, capsys):
    with pytest.raises(SystemExit) as exc:
        laden_aufrufen("gibt-es-nicht")
    assert exc.value.code not in (0, None)
    for m in katalog.KATALOG:
        assert m.kennung in str(exc.value.code)
    assert hub.aufrufe == []


def test_fehlendes_extra_meldet_uv_sync_und_laedt_nichts(hub, monkeypatch):
    monkeypatch.setattr(katalog, "KATALOG", (*katalog.KATALOG, fake_modell(extra="cohere", kennung="mit-extra")))
    monkeypatch.setattr(laden.importlib.util, "find_spec", lambda name: None)
    with pytest.raises(SystemExit) as exc:
        laden_aufrufen("mit-extra")
    assert "uv sync --extra cohere" in str(exc.value.code)
    assert hub.aufrufe == []


def test_extra_vorhanden_laedt(hub, monkeypatch):
    monkeypatch.setattr(katalog, "KATALOG", (*katalog.KATALOG, fake_modell(extra="cohere", kennung="mit-extra")))
    monkeypatch.setattr(laden.importlib.util, "find_spec", lambda name: object())
    laden_aufrufen("mit-extra")
    assert len(hub.aufrufe) == 1


def test_fortschritt_zeilen_steigen_und_enden_bei_100(hub, capsys):
    laden_aufrufen("test-modell")
    zeilen = [z for z in capsys.readouterr().out.splitlines() if z.startswith("FORTSCHRITT ")]
    werte = [int(z.split()[1]) for z in zeilen]
    assert werte[0] == 0 and werte[-1] == 100
    assert werte == sorted(set(werte))  # nie zurück, nie doppelt
    assert all(0 <= w <= 100 for w in werte)
    assert 100 not in werte[:-1]


def test_fortschritt_rechnet_in_ganze_prozent_und_bleibt_bis_zum_ende_unter_100():
    zeilen = []
    f = laden.Fortschritt(1000, zeilen.append)
    f.bytes(0)
    f.bytes(1)  # weiter bei 0 %, kein Duplikat
    f.bytes(99)
    f.bytes(100)
    f.bytes(5000)  # mehr als erwartet: gedeckelt
    assert zeilen == ["FORTSCHRITT 0", "FORTSCHRITT 10", "FORTSCHRITT 20", "FORTSCHRITT 99"]
    f.ende()
    assert zeilen[-1] == "FORTSCHRITT 100"


def test_fortschritt_zaehlt_nur_byte_balken(hub, monkeypatch):
    zeilen = []
    klasse = laden._tqdm_klasse(laden.Fortschritt(100, zeilen.append))
    klasse(total=5, unit="it").update(5)  # „Fetching n files“
    klasse(total=0, unit="B", name="huggingface_hub.snapshot_download.transfer").update(30)  # Netz, nicht zählen
    assert zeilen == []
    platte = klasse(total=0, unit="B", name=laden.BALKEN_GESCHRIEBEN)
    platte.update(40)  # fortgesetzter Download: schon vorhandene Bytes
    platte.update(10)
    assert zeilen == ["FORTSCHRITT 40", "FORTSCHRITT 50"]


def test_hub_fehler_ist_eine_meldung_kein_traceback(hub, monkeypatch, capsys):
    import huggingface_hub

    def kaputt(*a, **kw):
        raise ConnectionError("kein Netz")

    monkeypatch.setattr(huggingface_hub, "snapshot_download", kaputt)
    with pytest.raises(SystemExit) as exc:
        laden_aufrufen("test-modell")
    assert "kein Netz" in str(exc.value.code)
    assert "Traceback" not in capsys.readouterr().err


def test_befehl_darf_online_und_ohne_telemetrie_der_server_bleibt_offline(hub, monkeypatch, tmp_path):
    from app.starter import prozesse
    from app.starter.ordner import Startauftrag

    monkeypatch.setenv("HF_HUB_OFFLINE", "1")  # wie in CI
    monkeypatch.delenv("HF_HUB_DISABLE_TELEMETRY", raising=False)
    laden_aufrufen("test-modell")
    assert hub.umgebung == {"HF_HUB_OFFLINE": "0", "HF_HUB_DISABLE_TELEMETRY": "1"}
    server = prozesse.server_umgebung(tmp_path, Startauftrag("k", "Brand", tmp_path / "nas"), {})
    assert server["HF_HUB_OFFLINE"] == "1" and server["MELDI_STT_LOCAL_FILES_ONLY"] == "true"


def test_alias_download_model_laedt_katalogmodelle_ohne_whisper_ueber_den_neuen_weg(hub, tmp_path, capsys):
    cli.main(["download-model", "test-modell"])
    assert len(hub.aufrufe) == 1 and laden.pruefe("test-modell", tmp_path / "models")
    assert "FORTSCHRITT 100" in capsys.readouterr().out


def test_alias_download_model_bei_falscher_pruefsumme_mit_fehler(hub, monkeypatch, tmp_path):
    monkeypatch.setattr(katalog, "KATALOG", (*katalog.KATALOG, fake_modell(sha="0" * 64, kennung="falsch", repo="test/falsch")))
    with pytest.raises(SystemExit) as exc:
        cli.main(["download-model", "falsch"])
    assert exc.value.code not in (0, None)


def test_alias_download_model_whisper_bleibt_beim_alten_weg(hub, monkeypatch):
    aufrufe = []
    monkeypatch.setattr(fabrik, "_whisper_herunter", lambda *a: aufrufe.append(a))
    cli.main(["download-model", "small"])  # eigener Name, nicht im Katalog: Dafür gibt es keine Prüfsumme
    assert len(aufrufe) == 1 and hub.aufrufe == []


def whisper_im_katalog(monkeypatch, sha=SHA):
    modell = dataclasses.replace(fake_modell(sha=sha, kennung="whisper-test", repo="test/whisper"), engine="whisper")
    monkeypatch.setattr(katalog, "KATALOG", (*katalog.KATALOG, modell))
    ungeprueft = []
    monkeypatch.setattr(fabrik, "_whisper_herunter", lambda *a: ungeprueft.append(a))
    return ungeprueft


def test_alias_download_model_prueft_auch_whisper_aus_dem_katalog(hub, monkeypatch, tmp_path, capsys):
    ungeprueft = whisper_im_katalog(monkeypatch)
    cli.main(["download-model", "whisper-test"])
    (aufruf,) = hub.aufrufe
    assert aufruf["repo"] == "test/whisper" and aufruf["revision"] == REVISION
    assert laden.pruefe("whisper-test", tmp_path / "models")
    assert ungeprueft == []
    assert "FORTSCHRITT 100" in capsys.readouterr().out


def test_alias_download_model_whisper_mit_falscher_pruefsumme_wird_geloescht(hub, monkeypatch, tmp_path):
    ungeprueft = whisper_im_katalog(monkeypatch, sha="0" * 64)
    with pytest.raises(SystemExit) as exc:
        cli.main(["download-model", "whisper-test"])
    assert "Prüfsumme" in str(exc.value.code)
    assert not (tmp_path / "models" / "models--test--whisper" / "snapshots" / REVISION).exists()
    assert ungeprueft == []


@pytest.mark.parametrize("kennung", [m.kennung for m in katalog.KATALOG])
def test_alias_download_model_laedt_jedes_katalogmodell_geprueft(hub, monkeypatch, tmp_path, kennung):
    geprueft, ungeprueft = [], []
    monkeypatch.setattr(laden, "lade", lambda *a: geprueft.append(a))
    monkeypatch.setattr(fabrik, "_whisper_herunter", lambda *a: ungeprueft.append(a))
    cli.main(["download-model", kennung])
    assert geprueft == [(kennung, tmp_path / "models")]
    assert ungeprueft == []


def test_fortschritt_mit_echtem_snapshot_download(monkeypatch, tmp_path):
    """Der echte snapshot_download der Version aus uv.lock, nur Netz und Einzeldownload ersetzt. Fällt auf, wenn ein
    Update von huggingface_hub die Balken anders benennt oder anders füttert (dann stimmen die Prozente nicht)."""
    import huggingface_hub
    from huggingface_hub import _snapshot_download, hf_api

    gewichte = b"g" * (1024 * 1024)  # 1 MiB bei 2 MiB laut Katalog: danach 50 %
    modell = dataclasses.replace(fake_modell(sha=hashlib.sha256(gewichte).hexdigest()), download_mb=2)
    monkeypatch.setattr(katalog, "KATALOG", (*katalog.KATALOG, modell))
    monkeypatch.setattr(huggingface_hub.constants, "HF_HUB_OFFLINE", True)
    dateien = {"config.json": b"{}", "model.safetensors": gewichte, "beispiel.wav": b"nicht laden"}

    def list_repo_tree(self, **kw):
        return [hf_api.RepoFile(path=n, size=len(i), oid=hashlib.sha1(i).hexdigest()) for n, i in dateien.items()]

    def hf_hub_download(repo_id, *, filename, cache_dir, revision, tqdm_class, **kw):
        inhalt = dateien[filename]
        ordner = Path(cache_dir) / ("models--" + repo_id.replace("/", "--")) / "snapshots" / revision
        ordner.mkdir(parents=True, exist_ok=True)
        with tqdm_class(total=len(inhalt), initial=0) as balken:
            (ordner / filename).write_bytes(inhalt)
            # wie file_download.http_get: jeder Block geht an beide Balken
            balken.update_transfer(len(inhalt))
            balken.update(len(inhalt))
        return str(ordner / filename)

    monkeypatch.setattr(hf_api.HfApi, "list_repo_tree", list_repo_tree)
    monkeypatch.setattr(_snapshot_download, "hf_hub_download", hf_hub_download)
    zeilen = []
    laden.lade("test-modell", tmp_path / "models", ausgabe=zeilen.append)
    snapshot = tmp_path / "models" / "models--test--modell" / "snapshots" / REVISION
    assert not (snapshot / "beispiel.wav").exists()  # nur allow_patterns
    assert zeilen[0] == "FORTSCHRITT 0" and zeilen[-1] == "FORTSCHRITT 100"
    assert "FORTSCHRITT 50" in zeilen, zeilen  # Bytes der Gewichte genau einmal gezählt
    assert "FORTSCHRITT 99" not in zeilen, zeilen


# --- meldi passwort ---

PASSWORT = "Löschzug-Geheim 2026"


@pytest.fixture
def ohne_datenbank(tmp_path, monkeypatch):
    def nie(*_):
        raise AssertionError("`meldi passwort` darf die Datenbank nicht anfassen")

    monkeypatch.setattr(cli, "init_engine", nie)
    monkeypatch.setattr(cli, "upgrade_database", nie)
    monkeypatch.setattr(cli, "get_settings", lambda: Settings(data_dir=tmp_path))
    return tmp_path


def _stdin(monkeypatch, inhalt: bytes) -> None:
    """Wie unter Windows umgeleitet: Python nähme von sich aus die Codepage der Konsole."""
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(inhalt), encoding="cp1252"))


def _eingaben(monkeypatch, *werte: str) -> None:
    offen = list(werte)
    monkeypatch.setattr(cli.getpass, "getpass", lambda _: offen.pop(0))


@pytest.mark.parametrize("ende", ["", "\n", "\r\n", "\nzweite Zeile\n"])
def test_passwort_ueber_stdin(ohne_datenbank, monkeypatch, capsys, ende):
    _stdin(monkeypatch, (PASSWORT + ende).encode())
    cli.main(["passwort", "--stdin"])
    assert capsys.readouterr().out == (
        "ELW-Passwort gesetzt. Wer mit einem früheren Passwort angemeldet war, ist abgemeldet.\n"
    )
    assert passwort.pruefe(ohne_datenbank, PASSWORT)
    assert [p.name for p in ohne_datenbank.iterdir()] == ["elw-passwort.json"]


def test_passwort_mit_zweimaliger_verdeckter_eingabe(ohne_datenbank, monkeypatch, capsys):
    _eingaben(monkeypatch, PASSWORT, PASSWORT)
    cli.main(["passwort"])
    assert passwort.pruefe(ohne_datenbank, PASSWORT)
    assert PASSWORT not in capsys.readouterr().out


@pytest.mark.parametrize(
    ("eingaben", "meldung"),
    [
        (("anderes Passwort", "anderes Paswort"), "Die Eingaben stimmen nicht überein."),
        (("zu kurz", "zu kurz"), "Das ELW-Passwort braucht 12 bis 128 Zeichen."),
    ],
    ids=["ungleich", "zu-kurz"],
)
def test_passwort_fehler_laesst_das_alte_gelten(ohne_datenbank, monkeypatch, eingaben, meldung):
    passwort.setze(ohne_datenbank, PASSWORT)
    _eingaben(monkeypatch, *eingaben)
    with pytest.raises(SystemExit) as ende:
        cli.main(["passwort"])
    assert ende.value.code == meldung  # ein Text als Code heißt Exitcode 1
    assert passwort.pruefe(ohne_datenbank, PASSWORT)


def test_passwort_ueber_stdin_zu_kurz(ohne_datenbank, monkeypatch):
    _stdin(monkeypatch, b"\n")
    with pytest.raises(SystemExit, match="12 bis 128 Zeichen"):
        cli.main(["passwort", "--stdin"])
    assert passwort.stand(ohne_datenbank) is None


def test_passwort_ueber_stdin_mit_bom(ohne_datenbank, monkeypatch):
    _stdin(monkeypatch, PASSWORT.encode("utf-8-sig"))
    cli.main(["passwort", "--stdin"])
    assert passwort.pruefe(ohne_datenbank, PASSWORT)


def test_passwort_ueber_stdin_nicht_utf8_wird_abgelehnt(ohne_datenbank, monkeypatch):
    """Sonst gälte ein anderes Passwort als das eingegebene, und der Befehl meldete Erfolg."""
    passwort.setze(ohne_datenbank, PASSWORT)
    _stdin(monkeypatch, "Neues Löschfahrzeug".encode("cp1252"))
    with pytest.raises(SystemExit) as ende:
        cli.main(["passwort", "--stdin"])
    assert ende.value.code == "Die Eingabe ist kein UTF-8. Ohne --stdin fragt der Befehl das Passwort ab."
    assert passwort.pruefe(ohne_datenbank, PASSWORT)
