"""opencode für die Harness aufrufen und die JSON-Ereignisse auswerten."""

import json
import os
import signal
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

STANDARD_MODELL = "deepseek/deepseek-flash#high"

PROGRAMM_ENV = "MELDI_HARNESS_OPENCODE"


@dataclass
class Ergebnis:
    ok: bool
    text: str
    tokens: int
    kosten: float
    dauer_s: float
    timeout: bool
    cache_lesen: int = 0
    cache_schreiben: int = 0


def _titel(agent: str, auftrag: str) -> str:
    for zeile in auftrag.splitlines():
        zeile = zeile.strip()
        if zeile:
            return zeile[:80]
    return f"harness-{agent}"


def _dekodiere(daten: bytes) -> str:
    try:
        return daten.decode("utf-8")
    except UnicodeDecodeError:
        return daten.decode("cp1252", errors="replace")


def _beende_prozessgruppe(prozess: subprocess.Popen) -> None:
    if os.name == "nt":
        # taskkill /T beendet auch alle Kindprozesse unter Windows.
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(prozess.pid)],
            capture_output=True,
        )
        return
    try:
        os.killpg(os.getpgid(prozess.pid), signal.SIGKILL)
    except ProcessLookupError:
        pass


def rufe_auf(
    agent: str,
    auftrag: str,
    worktree: Path,
    modell: str,
    timeout_s: int,
    log_pfad: Path,
) -> Ergebnis:
    if modell.startswith("opencode/"):
        raise ValueError(f"Kostenlose Modelle mit Präfix opencode/ sind verboten: {modell}")

    programm = os.environ.get(PROGRAMM_ENV, "opencode")
    befehl = [
        programm,
        "run",
        "--agent",
        agent,
        "--model",
        modell,
        "--format",
        "json",
        "--auto",
        "--archived",
        "--title",
        _titel(agent, auftrag),
    ]

    start = time.monotonic()
    popen_kwargs: dict = {
        "cwd": str(worktree),
        "stdout": subprocess.PIPE,
        "stderr": subprocess.STDOUT,
        # Der Auftrag geht über stdin, nicht als Argument: Unter Windows startet opencode über eine
        # .cmd-Datei, und cmd.exe schneidet Argumente am ersten Zeilenumbruch ab.
        "stdin": subprocess.PIPE,
    }
    if os.name == "nt":
        popen_kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        popen_kwargs["start_new_session"] = True

    prozess = subprocess.Popen(befehl, **popen_kwargs)
    timeout = False
    try:
        roh, _ = prozess.communicate(auftrag.encode("utf-8"), timeout=timeout_s)
    except subprocess.TimeoutExpired:
        timeout = True
        _beende_prozessgruppe(prozess)
        roh, _ = prozess.communicate()
    dauer_s = time.monotonic() - start

    roh = roh or b""
    log_pfad.parent.mkdir(parents=True, exist_ok=True)
    log_pfad.write_bytes(roh)

    ausgabe = _dekodiere(roh)
    text_teile: list[str] = []
    tokens = 0
    cache_lesen = 0
    cache_schreiben = 0
    kosten = 0.0
    fehler_ereignis = False

    for zeile in ausgabe.splitlines():
        zeile = zeile.strip()
        if not zeile:
            continue
        try:
            ereignis = json.loads(zeile)
        except json.JSONDecodeError:
            continue
        if not isinstance(ereignis, dict):
            continue
        typ = ereignis.get("type")
        part = ereignis.get("part") or {}
        if not isinstance(part, dict):
            part = {}
        if typ == "text":
            wert = part.get("text")
            if isinstance(wert, str):
                text_teile.append(wert)
        elif typ == "step_finish":
            kosten_wert = part.get("cost", 0.0)
            if isinstance(kosten_wert, (int, float)):
                kosten += float(kosten_wert)
            tok = part.get("tokens") or {}
            if isinstance(tok, dict):
                for schluessel in ("input", "output", "reasoning"):
                    wert = tok.get(schluessel, 0)
                    if isinstance(wert, (int, float)):
                        tokens += int(wert)
                cache = tok.get("cache") or {}
                if isinstance(cache, dict):
                    for schluessel, ziel in (("read", "lesen"), ("write", "schreiben")):
                        wert = cache.get(schluessel, 0)
                        if isinstance(wert, (int, float)):
                            if ziel == "lesen":
                                cache_lesen += int(wert)
                            else:
                                cache_schreiben += int(wert)
        elif typ == "error":
            fehler_ereignis = True
            wert = part.get("text")
            if not isinstance(wert, str) or not wert:
                wert = ereignis.get("error") or ereignis.get("message") or "Unbekannter Fehler"
            text_teile.append(str(wert))

    ok = prozess.returncode == 0 and not timeout and not fehler_ereignis
    return Ergebnis(
        ok=ok,
        text="".join(text_teile),
        tokens=tokens,
        kosten=kosten,
        dauer_s=dauer_s,
        timeout=timeout,
        cache_lesen=cache_lesen,
        cache_schreiben=cache_schreiben,
    )
