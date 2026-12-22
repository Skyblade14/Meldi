"""Modelle aus dem Katalog herunterladen und prüfen (`meldi modell laden`).

Das ist die einzige Stelle, die Katalogmodelle aus dem Netz holt (eigene Whisper-Namen im Übergang:
`fabrik.lade_herunter`, ohne Prüfsumme). Der Server bleibt offline (`HF_HUB_OFFLINE=1`, gesetzt vom
Startfenster), nur dieser Befehl erlaubt Online für seinen eigenen Prozess."""

import hashlib
import importlib.util
import os
import shutil
from collections.abc import Callable
from pathlib import Path

from app.stt import katalog
from app.stt.katalog import Modell

# Pakete je Extra aus pyproject.toml
EXTRA_PAKETE: dict[str, tuple[str, ...]] = {"cohere": ("torch", "transformers")}


class LadeFehler(Exception):
    """Das Modell ließ sich nicht laden oder die Prüfsumme stimmt nicht. Die Meldung ist für den Betreiber gedacht."""


def snapshot_ordner(modell: Modell, models_dir: Path) -> Path:
    return models_dir / ("models--" + modell.repo.replace("/", "--")) / "snapshots" / modell.revision


def fehlendes_extra(modell: Modell) -> str | None:
    """Name des Extras, falls das Modell eines braucht und dessen Pakete fehlen. Importiert nichts."""
    if modell.extra is None:
        return None
    pakete = EXTRA_PAKETE.get(modell.extra, ())
    return modell.extra if any(importlib.util.find_spec(p) is None for p in pakete) else None


def sha256_datei(pfad: Path) -> str:
    """Über den Dateiinhalt, blockweise: Gewichte sind mehrere GB groß. Der Blob-Name im Cache ist kein verlässlicher
    SHA-256 (bei Xet-Dateien ein anderer Hash)."""
    h = hashlib.sha256()
    with pfad.open("rb") as f:
        while block := f.read(8 * 1024 * 1024):
            h.update(block)
    return h.hexdigest()


def abweichende_dateien(modell: Modell, models_dir: Path) -> list[str]:
    """Gewichtsdateien, die fehlen oder deren Prüfsumme nicht zum Katalog passt."""
    snapshot = snapshot_ordner(modell, models_dir)
    return [
        datei
        for datei, soll in modell.sha256.items()
        if not (snapshot / datei).is_file() or sha256_datei(snapshot / datei) != soll
    ]


def pruefe(kennung: str, models_dir: Path) -> bool:
    """Liegt das Modell vollständig und mit passender Prüfsumme im Modellordner? Rechnet über die Gewichte, braucht
    also je nach Modell einige Sekunden."""
    modell = katalog.finde(kennung)
    if modell is None or not katalog.vorhanden(kennung, models_dir):
        return False
    return not abweichende_dateien(modell, models_dir)


def loesche_snapshot(modell: Modell, models_dir: Path) -> None:
    """Entfernt den gepinnten Snapshot und die Blobs, die nur er braucht. Andere Modelle und andere Revisionen
    desselben Repositorys bleiben unberührt."""
    repo_ordner = snapshot_ordner(modell, models_dir).parent.parent
    snapshots = repo_ordner / "snapshots"
    eigener = snapshot_ordner(modell, models_dir)
    fremde = {p.resolve() for s in snapshots.glob("*") if s != eigener for p in s.rglob("*") if p.is_file()}
    blobs = {p.resolve() for p in eigener.rglob("*") if p.is_file()} if eigener.exists() else set()
    shutil.rmtree(eigener, ignore_errors=True)
    for blob in blobs - fremde:
        if blob.parent == repo_ordner / "blobs":
            blob.unlink(missing_ok=True)


class Fortschritt:
    """Rechnet übertragene Bytes in ganze Prozent um und meldet jede Änderung einmal. Der Gesamtumfang ist die Größe
    aus dem Katalog, bis zum Ende höchstens 99 %."""

    def __init__(self, gesamt_bytes: int, ausgabe: Callable[[str], None]) -> None:
        self._gesamt = max(gesamt_bytes, 1)
        self._ausgabe = ausgabe
        self._fertig = 0
        self._letzte = -1

    def bytes(self, anzahl: int) -> None:
        self._fertig += anzahl
        self._melde(min(99, self._fertig * 100 // self._gesamt))

    def ende(self) -> None:
        self._melde(100)

    def _melde(self, prozent: int) -> None:
        if prozent != self._letzte:
            self._letzte = prozent
            self._ausgabe(f"FORTSCHRITT {prozent}")


# Name des Balkens in huggingface_hub (Version fest in uv.lock), der die geschriebenen Bytes aller Dateien zählt.
# Ändert ihn ein Update, bleibt der Fortschritt bei 0 % bis zum Ende stehen; test_fortschritt_mit_echtem_snapshot_download
# fällt dann auf.
BALKEN_GESCHRIEBEN = "huggingface_hub.snapshot_download"


def _tqdm_klasse(fortschritt: Fortschritt):
    from huggingface_hub.utils import tqdm

    class Balken(tqdm):
        """Zählt nur den Balken der auf die Platte geschriebenen Bytes und bleibt stumm. snapshot_download legt
        daneben einen Balken für die übers Netz übertragenen Bytes an (Xet, ebenfalls in Bytes) und einen für
        „Fetching n files“. Beide mitzuzählen ergäbe doppelte bzw. falsche Prozente. Bereits vorhandene Teile eines
        fortgesetzten Downloads kommen über `update()` dieses Balkens an."""

        def __init__(self, *args, **kwargs):
            kwargs["disable"] = True
            super().__init__(*args, **kwargs)
            self._zaehlt = kwargs.get("name") == BALKEN_GESCHRIEBEN

        def update(self, n=1):
            if self._zaehlt and n:
                fortschritt.bytes(int(n))
            return super().update(n)

    return Balken


def _ausgabe_stdout(zeile: str) -> None:
    print(zeile, flush=True)


def lade(kennung: str, models_dir: Path, ausgabe: Callable[[str], None] = _ausgabe_stdout) -> Path:
    """Lädt den gepinnten Snapshot, prüft die Gewichte und gibt den Snapshot-Ordner zurück.
    Wirft `LadeFehler`. Bei falscher Prüfsumme sind die Dateien des Modells danach gelöscht."""
    modell = katalog.finde(kennung)
    if modell is None:
        bekannt = ", ".join(m.kennung for m in katalog.KATALOG)
        raise LadeFehler(f"Unbekanntes Modell {kennung!r}. Bekannt sind: {bekannt}.")
    extra = fehlendes_extra(modell)
    if extra is not None:
        raise LadeFehler(
            f"{modell.anzeigename} braucht das Extra {extra!r}, dessen Pakete fehlen. Bitte `uv sync --extra {extra}` "
            "ausführen (oder Meldi neu installieren). Es wird nichts nachinstalliert."
        )

    # Nur dieser Befehl darf ins Netz. Vor dem Import setzen, weil huggingface_hub die Werte beim Import liest.
    os.environ["HF_HUB_OFFLINE"] = "0"
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    import huggingface_hub
    from huggingface_hub import constants

    constants.HF_HUB_OFFLINE = False  # falls das Modul schon mit Offline importiert war

    fortschritt = Fortschritt(modell.download_mb * 1024 * 1024, ausgabe)
    fortschritt.bytes(0)
    try:
        huggingface_hub.snapshot_download(
            modell.repo,
            revision=modell.revision,
            cache_dir=str(models_dir),
            allow_patterns=list(modell.allow_patterns),
            tqdm_class=_tqdm_klasse(fortschritt),
        )
    except Exception as exc:  # Netz, Platte, Hub: für den Betreiber eine Zeile, Details im Typ
        raise LadeFehler(f"Download fehlgeschlagen ({type(exc).__name__}: {exc}). Ein neuer Versuch macht weiter.") from exc

    falsche = abweichende_dateien(modell, models_dir)
    if falsche:
        loesche_snapshot(modell, models_dir)
        raise LadeFehler(
            f"Prüfsumme von {', '.join(falsche)} stimmt nicht mit dem Katalog überein. Die geladenen Dateien wurden "
            "gelöscht."
        )
    if not katalog.vorhanden(kennung, models_dir):
        raise LadeFehler("Das Modell ist nach dem Laden unvollständig. Bitte erneut versuchen.")
    fortschritt.ende()
    return snapshot_ordner(modell, models_dir)

