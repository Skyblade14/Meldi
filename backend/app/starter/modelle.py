"""Wahl, Zustand und Download der Spracherkennungsmodelle fürs Startfenster, ohne Oberfläche.

Kennt weder FastAPI noch die Datenbank und importiert nie torch, transformers oder faster_whisper: Der Download läuft
als Kindprozess (`meldi modell laden`), der Katalog und die Prüfsummen kommen aus `app.stt`. Das Startfenster ist die
einzige Stelle, die auf ausdrücklichen Klick Modelle lädt (CLAUDE.md, Regel zum Download)."""

import logging
import os
import subprocess
import sys
import threading
from collections import deque
from enum import StrEnum
from pathlib import Path

from app.config import BACKEND_DIR
from app.starter import job, zertifikat
from app.starter import verbindung as verb
from app.stt import katalog, laden
from app.stt.katalog import Modell

log = logging.getLogger("meldi.starter")

WINDOWS = sys.platform == "win32"
SCHLUESSEL = "modell"  # in einstellungen.json
RESERVE_MB = 4 * 1024  # Arbeitsspeicher, der neben dem Modell für Windows, Server und Browser bleiben soll
MARKE_FORTSCHRITT = "FORTSCHRITT "


class Zustand(StrEnum):
    VORHANDEN = "vorhanden"
    FEHLT = "fehlt"
    KAPUTT = "kaputt"  # Dateien da, aber die Prüfsumme stimmt nicht


# --- Wahl ------------------------------------------------------------------------------------------------------


def lade_wahl(data_dir: Path) -> str:
    """Die gespeicherte Kennung. Fehlt sie oder ist sie unbekannt, gilt die Vorgabe."""
    kennung = verb.lese_einstellungen(data_dir).get(SCHLUESSEL)
    return kennung if isinstance(kennung, str) and katalog.finde(kennung) is not None else katalog.VORGABE


def speichere_wahl(data_dir: Path, kennung: str) -> None:
    if katalog.finde(kennung) is None:
        raise ValueError(f"Unbekanntes Modell {kennung!r}")
    verb._schreibe_einstellung(data_dir, **{SCHLUESSEL: kennung})


def auswahl_namen() -> dict[str, str]:
    """Anzeigename -> Kennung, in der Reihenfolge des Katalogs (für das Auswahlmenü)."""
    return {m.anzeigename: m.kennung for m in katalog.KATALOG}


def liegt_da(models_dir: Path, kennung: str) -> bool:
    """Schnell, ohne Prüfsumme: Sind alle Dateien des Snapshots da?"""
    return katalog.vorhanden(kennung, models_dir)


def modell_von(kennung: str) -> Modell:
    """Eintrag zur Kennung. Der Katalog enthält die Vorgabe immer."""
    return katalog.finde(kennung) or katalog.KATALOG[0]


# --- Zustand ---------------------------------------------------------------------------------------------------


def zustand(models_dir: Path, kennung: str) -> Zustand:
    """Rechnet über die Gewichte (mehrere GB, einige Sekunden): nie im Tk-Hauptthread aufrufen."""
    modell = katalog.finde(kennung)
    if modell is None or not katalog.vorhanden(kennung, models_dir):
        return Zustand.FEHLT
    return Zustand.KAPUTT if laden.abweichende_dateien(modell, models_dir) else Zustand.VORHANDEN


def loesche(models_dir: Path, kennung: str) -> None:
    """Räumt ein beschädigtes Modell weg, damit der nächste Download es ganz neu lädt."""
    modell = katalog.finde(kennung)
    if modell is not None:
        laden.loesche_snapshot(modell, models_dir)


def _gb(mb: int) -> str:
    return f"{mb / 1024:.1f}".replace(".", ",")


def beschreibung(kennung: str) -> str:
    modell = modell_von(kennung)
    return f"{modell.beschreibung} Download {_gb(modell.download_mb)} GB, Arbeitsspeicher etwa {_gb(modell.ram_mb)} GB."


def zustand_text(zustand_: Zustand | None, prozent: int | None = None, laedt: bool = False) -> str:
    if laedt:
        return "wird geladen..." if prozent is None else f"wird geladen... {prozent} %"
    return {
        None: "wird geprüft...",
        Zustand.VORHANDEN: "vorhanden",
        Zustand.FEHLT: "nicht geladen",
        Zustand.KAPUTT: "beschädigt, bitte neu herunterladen",
    }[zustand_]


# --- Arbeitsspeicher -------------------------------------------------------------------------------------------


def gesamter_ram_mb() -> int | None:
    """Der gesamte Arbeitsspeicher in MB, None wenn er sich nicht ermitteln lässt (dann gibt es keinen Hinweis)."""
    try:
        if WINDOWS:
            import ctypes

            class Status(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            status = Status()
            status.dwLength = ctypes.sizeof(Status)
            if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):  # type: ignore[attr-defined]
                return None
            return status.ullTotalPhys // (1024 * 1024)
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") // (1024 * 1024)
    except (OSError, ValueError, AttributeError):
        return None


def ram_hinweis(kennung: str, gesamt_mb: int | None) -> str | None:
    """Gelber Hinweis, wenn der Arbeitsspeicher kleiner ist als der des Modells plus Reserve. Sperrt nichts."""
    modell = katalog.finde(kennung)
    if modell is None or gesamt_mb is None or gesamt_mb >= modell.ram_mb + RESERVE_MB:
        return None
    return (
        f"Achtung: Das Modell braucht etwa {_gb(modell.ram_mb)} GB Arbeitsspeicher, der Rechner hat {_gb(gesamt_mb)} GB. "
        "Die Spracherkennung kann sehr langsam sein oder nicht starten."
    )


# --- Download --------------------------------------------------------------------------------------------------


def fortschritt(zeile: str) -> int | None:
    """Prozent aus einer Zeile `FORTSCHRITT <n>` des Kindprozesses, sonst None."""
    zeile = zeile.strip()
    if not zeile.startswith(MARKE_FORTSCHRITT):
        return None
    try:
        return max(0, min(100, int(zeile[len(MARKE_FORTSCHRITT):])))
    except ValueError:
        return None


def ladebefehl(kennung: str, python: str | None = None) -> list[str]:
    """Derselbe Interpreter wie beim Server (Aufrufer: `prozesse.python_fuer_kindprozess()`, unter pythonw.exe
    braucht der Kindprozess ein python.exe)."""
    return [python or sys.executable, "-m", "app.cli", "modell", "laden", kennung]


def ladeumgebung(data_dir: Path, basis: dict[str, str] | None = None) -> dict[str, str]:
    """Anders als beim Server ohne `HF_HUB_OFFLINE`: Nur dieser Kindprozess darf ins Netz, ohne Telemetrie."""
    umgebung = dict(os.environ if basis is None else basis)
    umgebung.pop("HF_HUB_OFFLINE", None)
    umgebung.pop(zertifikat.TOKEN_VARIABLE, None)  # der deSEC-Token gehört nur zu lego
    umgebung.update({
        "MELDI_STT_MODEL_DIR": str(data_dir / "models"),
        "HF_HUB_DISABLE_TELEMETRY": "1",
        "PYTHONUNBUFFERED": "1",
        "PYTHONIOENCODING": "utf-8",
    })
    return umgebung


class Ladevorgang:
    """Ein Download als Kindprozess. Ein Thread liest die Ausgabe zeilenweise und setzt nur Attribute: Das Fenster
    fragt sie im Takt ab und fasst Tk selbst an."""

    def __init__(self, kommando: list[str], umgebung: dict[str, str], cwd: Path = BACKEND_DIR) -> None:
        self._kommando, self._umgebung, self._cwd = kommando, umgebung, cwd
        self._prozess: subprocess.Popen | None = None
        self._job: job.Job | None = None
        self.prozent: int | None = None
        self.exitcode: int | None = None
        self.abgebrochen = False
        self.letzte_zeilen: deque[str] = deque(maxlen=5)  # für die Fehlermeldung
        self.beendet = threading.Event()

    def starte(self) -> None:
        self._prozess = subprocess.Popen(
            self._kommando, cwd=self._cwd, env=self._umgebung, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
            creationflags=subprocess.CREATE_NO_WINDOW if WINDOWS else 0,
        )
        if WINDOWS:  # Wie bei Server und Caddy: Der Download endet mit dem Fenster, auch bei einem Absturz.
            try:
                self._job = job.Job(self._prozess)
            except OSError:
                log.exception("Job-Objekt für den Modell-Download nicht angelegt")
        threading.Thread(target=self._lies, daemon=True).start()

    def _lies(self) -> None:
        prozess = self._prozess
        assert prozess is not None and prozess.stdout is not None
        try:
            for zeile in prozess.stdout:
                prozent = fortschritt(zeile)
                if prozent is not None:
                    self.prozent = prozent
                elif zeile.strip():
                    self.letzte_zeilen.append(zeile.strip())
            self.exitcode = prozess.wait()
        finally:
            if self._job is not None:
                self._job.schliesse()
                self._job = None
            self.beendet.set()

    @property
    def laeuft(self) -> bool:
        return self._prozess is not None and not self.beendet.is_set()

    @property
    def erfolgreich(self) -> bool:
        return self.beendet.is_set() and self.exitcode == 0 and not self.abgebrochen

    @property
    def fehlermeldung(self) -> str:
        return self.letzte_zeilen[-1] if self.letzte_zeilen else f"Der Download endete mit Code {self.exitcode}."

    def abbrechen(self) -> None:
        """Beendet den Download. Die Teile bleiben liegen, ein neuer Versuch macht dort weiter."""
        self.abgebrochen = True
        if self._prozess is None or self._prozess.poll() is not None:
            return
        if self._job is not None:
            self._job.beende()
        else:
            self._prozess.terminate()
