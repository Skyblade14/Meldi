"""Tests für den opencode-Aufruf der Harness (tools/harness/opencode.py).

Der Fake-Programm-Trick: MELDI_HARNESS_OPENCODE wird auf einen Python-Interpreter gesetzt. Der erste
Unterbefehl von opencode ist ``run``; Python führt damit die gleichnamige Skriptdatei im Worktree aus
(``cwd`` ist der Worktree). Das funktioniert unter Linux und Windows ohne ausführbare Dateien.
"""

import importlib.util
import json
import os
import shutil
import signal
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
    "harness_opencode", Path(__file__).resolve().parents[2] / "tools" / "harness" / "opencode.py"
)
opencode = importlib.util.module_from_spec(spec)
spec.loader.exec_module(opencode)


def python_fuer_fake(monkeypatch) -> None:
    """Setzt MELDI_HARNESS_OPENCODE auf den Python-Interpreter, der das Skript `run` ausführt."""
    name = Path(sys.executable).name
    befehl = name if shutil.which(name) else sys.executable
    monkeypatch.setenv("MELDI_HARNESS_OPENCODE", befehl)


def fake_skript(worktree: Path, koerper: str) -> None:
    worktree.mkdir(parents=True, exist_ok=True)
    (worktree / "run").write_text(textwrap.dedent(koerper), encoding="utf-8")


def wert_nach(argumente: list[str], flag: str) -> str:
    return argumente[argumente.index(flag) + 1]


def prozess_lebt(pid: int) -> bool:
    if os.name == "nt":
        import ctypes

        kernel32 = ctypes.windll.kernel32
        kernel32.OpenProcess.restype = ctypes.c_void_p
        kernel32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
        kernel32.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            ok = kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
            return bool(ok) and code.value == 259  # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    # Ein Zombie ist bereits beendet und wartet nur noch auf das Einsammeln.
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
        if stat.rsplit(")", 1)[1].split()[0] == "Z":
            return False
    except OSError:
        pass
    return True


def warte_bis_tot(pid: int, sekunden: float = 3.0) -> bool:
    ende = time.monotonic() + sekunden
    while time.monotonic() < ende:
        if not prozess_lebt(pid):
            return True
        time.sleep(0.02)
    return not prozess_lebt(pid)


def beende(pid: int) -> None:
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True)
    else:
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def test_standardmodell_ist_deepseek_mit_hoher_variante():
    assert opencode.STANDARD_MODELL == "deepseek/deepseek-flash#high"


def test_befehl_enthaelt_agent_modell_format_auto_und_worktree_als_cwd(tmp_path, monkeypatch):
    worktree = tmp_path / "worktree"
    aufnahme = tmp_path / "aufruf.json"
    fake_skript(
        worktree,
        """
        import json, os, sys
        with open(os.environ["FAKE_AUFNAHME"], "w", encoding="utf-8") as datei:
            json.dump({"programm": sys.argv[0], "argumente": sys.argv[1:], "cwd": os.getcwd()}, datei)
        print(json.dumps({"type": "step_finish", "part": {"cost": 0.0, "tokens": {"input": 0, "output": 0, "reasoning": 0}}}), flush=True)
        """,
    )
    python_fuer_fake(monkeypatch)
    monkeypatch.setenv("FAKE_AUFNAHME", str(aufnahme))
    modell = "deepseek/eigenes-modell#high"

    ergebnis = opencode.rufe_auf(
        "tester", "Prüfe den Auftrag mit Leerzeichen", worktree, modell, 10, tmp_path / "log.txt"
    )

    assert ergebnis.ok is True
    aufruf = json.loads(aufnahme.read_text(encoding="utf-8"))
    assert Path(aufruf["programm"]).name == "run"
    argumente = aufruf["argumente"]
    assert wert_nach(argumente, "--agent") == "tester"
    assert wert_nach(argumente, "--model") == modell
    assert wert_nach(argumente, "--format") == "json"
    assert "--auto" in argumente
    assert "--archived" in argumente
    assert "--standalone" not in argumente
    assert "Prüfe den Auftrag mit Leerzeichen" in argumente
    assert Path(aufruf["cwd"]).resolve() == worktree.resolve()


def test_mehrzeiliger_auftrag_geht_ueber_stdin_und_kein_argument_enthaelt_einen_zeilenumbruch(tmp_path, monkeypatch):
    # Unter Windows startet opencode über eine .cmd-Datei, cmd.exe schneidet Argumente am Zeilenumbruch ab.
    worktree = tmp_path / "worktree"
    aufnahme = tmp_path / "aufruf.json"
    fake_skript(
        worktree,
        """
        import json, os, sys
        with open(os.environ["FAKE_AUFNAHME"], "w", encoding="utf-8") as datei:
            json.dump({"argumente": sys.argv[1:], "stdin": sys.stdin.read()}, datei)
        print(json.dumps({"type": "step_finish", "part": {"cost": 0.0, "tokens": {"input": 0, "output": 0, "reasoning": 0}}}), flush=True)
        """,
    )
    python_fuer_fake(monkeypatch)
    monkeypatch.setenv("FAKE_AUFNAHME", str(aufnahme))
    auftrag = "Erste Zeile des Auftrags\n\nZWEITE-ZEILE-W3 mit Umlauten äöü\n"

    ergebnis = opencode.rufe_auf("fixer", auftrag, worktree, "deepseek/x#high", 10, tmp_path / "log.txt")

    assert ergebnis.ok is True
    aufruf = json.loads(aufnahme.read_text(encoding="utf-8"))
    assert aufruf["stdin"] == auftrag
    assert all("\n" not in arg and "\r" not in arg for arg in aufruf["argumente"])
    assert not any("ZWEITE-ZEILE-W3" in arg for arg in aufruf["argumente"])


def test_text_tokens_und_kosten_werden_aus_json_ereignissen_gelesen(tmp_path, monkeypatch):
    worktree = tmp_path / "worktree"
    log_pfad = tmp_path / "opencode.log"
    fake_skript(
        worktree,
        """
        import json
        ereignisse = [
            {"type": "step_start", "part": {"id": "s1"}},
            {"type": "text", "part": {"text": "Brand "}},
            {"type": "text", "part": {"text": "Abschnitt Nord"}},
            {"type": "tool_use", "part": {"tool": "bash"}},
            {"type": "step_finish", "part": {"cost": 0.01, "tokens": {"input": 100, "output": 20, "reasoning": 5}}},
            {"type": "step_finish", "part": {"cost": 0.02, "tokens": {"input": 50, "output": 10, "reasoning": 3}}},
        ]
        for ereignis in ereignisse:
            print(json.dumps(ereignis, ensure_ascii=False), flush=True)
        """,
    )
    python_fuer_fake(monkeypatch)

    ergebnis = opencode.rufe_auf(
        "tester", "Auftrag", worktree, opencode.STANDARD_MODELL, 10, log_pfad
    )

    assert ergebnis.ok is True
    assert ergebnis.timeout is False
    assert "Brand" in ergebnis.text
    assert "Abschnitt Nord" in ergebnis.text
    assert ergebnis.text.index("Brand") < ergebnis.text.index("Abschnitt Nord")
    assert ergebnis.tokens == 100 + 20 + 5 + 50 + 10 + 3
    assert ergebnis.kosten == pytest.approx(0.01 + 0.02)
    assert ergebnis.dauer_s >= 0
    roh = log_pfad.read_text(encoding="utf-8")
    assert "Abschnitt Nord" in roh
    assert "step_finish" in roh


def test_timeout_beendet_prozess_gruppe_samt_kind(tmp_path, monkeypatch):
    worktree = tmp_path / "worktree"
    pids_datei = tmp_path / "pids.txt"
    fake_skript(
        worktree,
        """
        import os, subprocess, sys, time
        kind = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(60)"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        with open(os.environ["FAKE_PIDS"], "w", encoding="utf-8") as datei:
            datei.write(f"{os.getpid()}\\n{kind.pid}\\n")
        print('{"type": "step_start", "part": {}}', flush=True)
        time.sleep(60)
        """,
    )
    python_fuer_fake(monkeypatch)
    monkeypatch.setenv("FAKE_PIDS", str(pids_datei))

    ergebnis = opencode.rufe_auf("tester", "Auftrag", worktree, opencode.STANDARD_MODELL, 2, tmp_path / "log.txt")

    assert pids_datei.exists()
    pids = [int(zahl) for zahl in pids_datei.read_text(encoding="utf-8").split()]
    assert len(pids) == 2
    try:
        assert ergebnis.timeout is True
        assert ergebnis.ok is False
        for pid in pids:
            assert warte_bis_tot(pid), f"Prozess {pid} läuft nach dem Timeout noch"
    finally:
        for pid in pids:
            if prozess_lebt(pid):
                beende(pid)


def test_exitcode_ungleich_null_ergibt_ok_falsch_und_log_enthaelt_ausgabe(tmp_path, monkeypatch):
    worktree = tmp_path / "worktree"
    log_pfad = tmp_path / "opencode.log"
    fake_skript(
        worktree,
        """
        import sys
        print("Fake-Ausgabe: Modell antwortet nicht", flush=True)
        print("Fake-Ausgabe: Modell antwortet nicht", file=sys.stderr, flush=True)
        sys.exit(3)
        """,
    )
    python_fuer_fake(monkeypatch)

    ergebnis = opencode.rufe_auf("tester", "Auftrag", worktree, opencode.STANDARD_MODELL, 10, log_pfad)

    assert ergebnis.ok is False
    assert ergebnis.timeout is False
    assert log_pfad.exists()
    assert "Fake-Ausgabe: Modell antwortet nicht" in log_pfad.read_text(encoding="utf-8")


def test_fehlerereignis_ergibt_ok_falsch_auch_bei_exit_null(tmp_path, monkeypatch):
    worktree = tmp_path / "worktree"
    fake_skript(
        worktree,
        """
        import json
        ereignisse = [
            {"type": "step_start", "part": {}},
            {"type": "text", "part": {"text": "Teil davor"}},
            {"type": "error", "part": {"text": "Schlüssel wird abgelehnt"}},
        ]
        for ereignis in ereignisse:
            print(json.dumps(ereignis, ensure_ascii=False), flush=True)
        """,
    )
    python_fuer_fake(monkeypatch)

    ergebnis = opencode.rufe_auf("tester", "Auftrag", worktree, opencode.STANDARD_MODELL, 10, tmp_path / "log.txt")

    assert ergebnis.ok is False
    assert ergebnis.timeout is False
    assert "Schlüssel wird abgelehnt" in ergebnis.text


@pytest.mark.parametrize("modell", ["opencode/gpt-5-nano", "opencode/kostenlos#high"])
def test_opencode_modell_ergibt_value_error_ohne_prozessstart(tmp_path, monkeypatch, modell):
    worktree = tmp_path / "worktree"
    marker = tmp_path / "gestartet.txt"
    fake_skript(
        worktree,
        """
        import os
        with open(os.environ["FAKE_MARKER"], "w", encoding="utf-8") as datei:
            datei.write("gestartet")
        """,
    )
    python_fuer_fake(monkeypatch)
    monkeypatch.setenv("FAKE_MARKER", str(marker))

    with pytest.raises(ValueError):
        opencode.rufe_auf("tester", "Auftrag", worktree, modell, 10, tmp_path / "log.txt")

    assert not marker.exists()
