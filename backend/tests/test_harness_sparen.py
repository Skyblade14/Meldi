"""Tests für das Sparen in der Harness: Cache-Tokens, Fehlerauszüge, gleicher Fehler zweimal."""

import importlib
import json
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

FAKE_RUN = '''#!/usr/bin/env python3
import json
import os
import sys
import time
from pathlib import Path

ARGV = sys.argv[1:]


def wert(flag):
    if flag in ARGV:
        return ARGV[ARGV.index(flag) + 1]
    return ""


AGENT = wert("--agent")
STEP = Path.cwd().name
CONFIG = json.loads(Path(os.environ["FAKE_CONFIG"]).read_text(encoding="utf-8"))
LOG_DIR = Path(os.environ["FAKE_LOG"])
LOG_DIR.mkdir(parents=True, exist_ok=True)
ZEIT = time.time_ns()
AUFRUF = {"agent": AGENT, "step": STEP, "auftrag": ARGV[-1] if ARGV else "", "zeit": ZEIT}
dateiname = f"{ZEIT}_{os.getpid()}_{os.urandom(4).hex()}_{AGENT}.json"
(LOG_DIR / dateiname).write_text(json.dumps(AUFRUF, ensure_ascii=False), encoding="utf-8")
EINTRAG = CONFIG.get("steps", {}).get(STEP, {})


def schreibe(pfad, inhalt):
    ziel = Path(pfad)
    ziel.parent.mkdir(parents=True, exist_ok=True)
    ziel.write_text(inhalt, encoding="utf-8")


if AGENT == "tester":
    for pfad, inhalt in EINTRAG.get("tests", {}).items():
        schreibe(pfad, inhalt)
elif AGENT == "implementierer":
    for pfad, inhalt in EINTRAG.get("dateien", {}).items():
        schreibe(pfad, inhalt)

print(json.dumps({"type": "text", "part": {"text": "fertig"}}, ensure_ascii=False), flush=True)
print(
    json.dumps(
        {"type": "step_finish", "part": {"cost": 0.0, "tokens": {"input": 0, "output": 0, "reasoning": 0}}}
    ),
    flush=True,
)
'''


def lade_modul(name: str):
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    importlib.invalidate_caches()
    return importlib.import_module(name)


def lade_opencode():
    return lade_modul("tools.harness.opencode")


def lade_gates():
    return lade_modul("tools.harness.gates")


def lade_ablauf():
    return lade_modul("tools.harness.ablauf")


def fake_skript(worktree: Path, koerper: str) -> None:
    worktree.mkdir(parents=True, exist_ok=True)
    (worktree / "run").write_text(textwrap.dedent(koerper), encoding="utf-8")


def test_opencode_summiert_cache_lesen_und_cache_schreiben_aus_zwei_step_finish(tmp_path, monkeypatch):
    opencode = lade_opencode()
    worktree = tmp_path / "worktree"
    fake_skript(
        worktree,
        """
        import json
        ereignisse = [
            {"type": "step_start", "part": {"id": "s1"}},
            {"type": "step_finish", "part": {
                "cost": 0.01,
                "tokens": {
                    "input": 100, "output": 20, "reasoning": 5,
                    "cache": {"read": 1000, "write": 100},
                },
            }},
            {"type": "step_finish", "part": {
                "cost": 0.02,
                "tokens": {
                    "input": 50, "output": 10, "reasoning": 3,
                    "cache": {"read": 2500, "write": 300},
                },
            }},
        ]
        for ereignis in ereignisse:
            print(json.dumps(ereignis, ensure_ascii=False), flush=True)
        """,
    )
    monkeypatch.setenv("MELDI_HARNESS_OPENCODE", sys.executable)

    ergebnis = opencode.rufe_auf(
        "tester", "Auftrag", worktree, opencode.STANDARD_MODELL, 10, tmp_path / "log.txt"
    )

    assert ergebnis.ok is True
    assert ergebnis.tokens == 100 + 20 + 5 + 50 + 10 + 3
    assert ergebnis.cache_lesen == 1000 + 2500
    assert ergebnis.cache_schreiben == 100 + 300


def test_opencode_ergebnis_hat_cache_werte_standardmaessig_null():
    opencode = lade_opencode()
    ergebnis = opencode.Ergebnis(ok=True, text="", tokens=0, kosten=0.0, dauer_s=0.0, timeout=False)

    assert ergebnis.cache_lesen == 0
    assert ergebnis.cache_schreiben == 0


def test_kosten_json_nennt_cache_lesen_und_cache_schreiben_je_aufruf_und_in_der_summe(tmp_path):
    ablauf = lade_ablauf()
    opencode = lade_opencode()
    lauf = ablauf.Lauf("sparen", None, tmp_path)
    ergebnis_eins = opencode.Ergebnis(
        ok=True,
        text="",
        tokens=120,
        kosten=0.01,
        dauer_s=1.0,
        timeout=False,
        cache_lesen=1000,
        cache_schreiben=100,
    )
    ergebnis_zwei = opencode.Ergebnis(
        ok=True,
        text="",
        tokens=80,
        kosten=0.02,
        dauer_s=2.0,
        timeout=False,
        cache_lesen=2500,
        cache_schreiben=300,
    )

    ablauf._notiere_kosten(lauf, "s1-a", "tester", ergebnis_eins)
    ablauf._notiere_kosten(lauf, "s1-a", "implementierer", ergebnis_zwei)

    daten = json.loads((lauf.ordner / "kosten.json").read_text(encoding="utf-8"))
    assert daten["cache_lesen"] == 1000 + 2500
    assert daten["cache_schreiben"] == 100 + 300
    assert daten["tokens"] == 120 + 80
    aufrufe = daten["aufrufe"]
    assert len(aufrufe) == 2
    assert aufrufe[0]["cache_lesen"] == 1000
    assert aufrufe[0]["cache_schreiben"] == 100
    assert aufrufe[1]["cache_lesen"] == 2500
    assert aufrufe[1]["cache_schreiben"] == 300


def pytest_ausgabe(abschnitt: str) -> str:
    neue_tests = "\n".join(f"- `test_harness_sparen.py::test_neu_{i}`" for i in range(1, 26))
    return (
        "=== Test-Schutz ===\n"
        "## Test-Schutz\n"
        "\n"
        "Vergleich mit `abcdef1234`.\n"
        "\n"
        "### Neu (25)\n"
        "\n"
        f"{neue_tests}\n"
        "\n"
        "=== Backend (pytest) ===\n"
        ".F\n"
        f"=========================== {abschnitt} ============================\n"
        "__________________________ test_x __________________________\n"
        "\n"
        "    def test_x():\n"
        ">       assert 1 == 2\n"
        "E       assert 1 == 2\n"
        "\n"
        "tests/test_x.py:3: AssertionError\n"
        "=========================== short test summary info ============================\n"
        "FAILED tests/test_x.py::test_x - assert 1 == 2\n"
        "1 failed, 1 passed in 0.28s\n"
        "\n"
        "=== Ergebnis ===\n"
        "FEHLER Backend (pytest) (1 s)\n"
        "NICHT bestanden in 1 s\n"
    )


def test_auszug_regression_nimmt_failures_und_zusammenfassung_ohne_neue_testliste():
    gates = lade_gates()

    auszug = gates._auszug_regression(pytest_ausgabe("FAILURES"))

    assert "FAILURES" in auszug
    assert "short test summary info" in auszug
    assert "1 failed, 1 passed in 0.28s" in auszug
    assert "assert 1 == 2" in auszug
    assert "test_neu_1" not in auszug
    assert "### Neu" not in auszug


def test_auszug_regression_nimmt_bei_errors_ebenfalls_den_abschnitt_ab_errors():
    gates = lade_gates()

    auszug = gates._auszug_regression(pytest_ausgabe("ERRORS"))

    assert "ERRORS" in auszug
    assert "short test summary info" in auszug
    assert "1 failed, 1 passed in 0.28s" in auszug
    assert "test_neu_1" not in auszug


def test_auszug_regression_ohne_failures_bleibt_bei_den_letzten_hoechstens_80_zeilen():
    gates = lade_gates()
    text = "\n".join(f"zeile {i}" for i in range(1, 201))

    auszug = gates._auszug_regression(text)

    zeilen = auszug.splitlines()
    assert 1 <= len(zeilen) <= 80
    assert zeilen == [f"zeile {i}" for i in range(121, 201)]


def git(ordner: Path, *argumente: str) -> str:
    ergebnis = subprocess.run(
        ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", *argumente],
        cwd=ordner,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return ergebnis.stdout


def toml_wert(wert) -> str:
    if isinstance(wert, bool):
        return "true" if wert else "false"
    if isinstance(wert, int):
        return str(wert)
    if isinstance(wert, str):
        return json.dumps(wert, ensure_ascii=False)
    if isinstance(wert, list):
        return "[" + ", ".join(toml_wert(e) for e in wert) + "]"
    raise TypeError(f"unbekannter TOML-Wert: {wert!r}")


def plan_markdown(steps: list[dict]) -> str:
    bloecke = []
    for daten in steps:
        zeilen = [f"{schluessel} = {toml_wert(wert)}" for schluessel, wert in daten.items()]
        bloecke.append("```step\n" + "\n".join(zeilen) + "\n```\n")
    return "\n".join(bloecke)


def repo_bauen(tmp_path: Path, slug: str):
    repo = tmp_path / "repo"
    repo.mkdir()
    shutil.copytree(
        ROOT / "tools" / "harness",
        repo / "tools" / "harness",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    (repo / "tools" / "regression.py").write_text("import sys\nsys.exit(0)\n", encoding="utf-8")
    (repo / "run").write_text(FAKE_RUN, encoding="utf-8")
    (repo / "CLAUDE.md").write_text("# Regeln\n", encoding="utf-8")
    (repo / "docs").mkdir()
    (repo / "docs" / "funktionen.md").write_text(
        "# Was Meldi kann\n\n## Testbereich\n\n"
        "- Bestehende Funktion · `test_bestand.py::test_bestand`\n",
        encoding="utf-8",
    )
    (repo / "docs" / "plaene").mkdir()
    step = {
        "id": "s1-a",
        "welle": 1,
        "titel": "Titel s1-a",
        "auftrag": "Auftrag s1-a",
        "kontext": ["CLAUDE.md"],
        "dateien": ["tools/a.py"],
        "tests": ["backend/tests/test_a.py"],
        "akzeptanz": ["akzeptiert s1-a"],
    }
    plan_pfad = repo / "docs" / "plaene" / f"{slug}.md"
    plan_pfad.write_text("# Testplan\n\n" + plan_markdown([step]), encoding="utf-8")
    (repo / ".gitignore").write_text(".harness/\n", encoding="utf-8")
    git(repo, "init", "-q")
    git(repo, "config", "user.name", "Test")
    git(repo, "config", "user.email", "test@example.invalid")
    git(repo, "symbolic-ref", "HEAD", "refs/heads/main")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "basis")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")

    konfig_pfad = tmp_path / "fake_config.json"
    konfig_pfad.write_text(
        json.dumps(
            {
                "steps": {
                    "s1-a": {
                        "tests": {"backend/tests/test_a.py": "def test_a_rot():\n    assert False\n"},
                        "dateien": {"tools/a.py": "A = 1\n"},
                    }
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    log_dir = tmp_path / "fake_log"
    log_dir.mkdir()
    return repo, plan_pfad, konfig_pfad, log_dir


def fake_umgebung(monkeypatch, konfig_pfad: Path, log_dir: Path) -> None:
    monkeypatch.setenv("MELDI_HARNESS_OPENCODE", sys.executable)
    monkeypatch.setenv("FAKE_CONFIG", str(konfig_pfad))
    monkeypatch.setenv("FAKE_LOG", str(log_dir))
    # Ein sicherer Ersatz für claude: Python kennt kein -p und scheitert sofort.
    monkeypatch.setenv("MELDI_HARNESS_CLAUDE", sys.executable)


def aufrufe(log_dir: Path, *, agent: str) -> list[dict]:
    ergebnisse = []
    for pfad in log_dir.glob("*.json"):
        daten = json.loads(pfad.read_text(encoding="utf-8"))
        if daten.get("agent") == agent:
            ergebnisse.append(daten)
    ergebnisse.sort(key=lambda d: d.get("zeit", 0))
    return ergebnisse


def test_gleicher_fehler_in_zwei_runden_eskaliert_sofort_ohne_dritte_runde(tmp_path, monkeypatch):
    ablauf = lade_ablauf()
    gates = lade_gates()
    repo, plan_pfad, konfig_pfad, log_dir = repo_bauen(tmp_path, "gleicher-fehler")
    fake_umgebung(monkeypatch, konfig_pfad, log_dir)
    auszuege = [
        "E       assert 1 == 2\n"
        "/tmp/pytest-of-alice/pytest-0/test_x.py:12: AssertionError\n"
        "1 failed in 0.28s",
        "E       assert 1 == 2\n"
        "/tmp/pytest-of-bob/pytest-1/test_x.py:12: AssertionError\n"
        "1 failed in 0.51s",
    ]
    index = {"wert": 0}

    def pruefe(worktree, basis, step):
        text = auszuege[min(index["wert"], len(auszuege) - 1)]
        index["wert"] += 1
        return [gates.Pruefung(False, "Regression (schnell)", text)]

    rc = ablauf.run(
        plan_pfad,
        None,
        root=repo,
        einrichten=lambda worktree: None,
        pruefe=pruefe,
        pruefe_rot=lambda worktree, testdateien: gates.Pruefung(True, "Tests rot"),
    )

    assert rc == 10
    assert len(aufrufe(log_dir, agent="implementierer")) == 2
    eskalation = repo / ".harness" / "gleicher-fehler" / "eskalation.md"
    assert eskalation.is_file()
    text = eskalation.read_text(encoding="utf-8")
    assert "Gleicher Fehler zweimal" in text
    assert "s1-a" in text


def test_nach_hinweis_eskaliert_gleicher_fehler_nicht_sofort(tmp_path, monkeypatch):
    ablauf = lade_ablauf()
    gates = lade_gates()
    repo, plan_pfad, konfig_pfad, log_dir = repo_bauen(tmp_path, "hinweis-fehler")
    fake_umgebung(monkeypatch, konfig_pfad, log_dir)

    def pruefe(worktree, basis, step):
        return [gates.Pruefung(False, "Regression (schnell)", "AssertionError: IMMER-DERSELBE-FEHLER")]

    def laufen():
        return ablauf.run(
            plan_pfad,
            None,
            root=repo,
            einrichten=lambda worktree: None,
            pruefe=pruefe,
            pruefe_rot=lambda worktree, testdateien: gates.Pruefung(True, "Tests rot"),
        )

    assert laufen() == 10
    vorher = len(aufrufe(log_dir, agent="implementierer"))
    assert vorher == 2
    assert ablauf.setze_hinweis(repo, "hinweis-fehler", "s1-a", "HINWEIS-NEUSTART") == 0

    assert laufen() == 10
    nachher = len(aufrufe(log_dir, agent="implementierer"))
    assert nachher == vorher + 2
    implementierer = aufrufe(log_dir, agent="implementierer")
    assert "IMMER-DERSELBE-FEHLER" in implementierer[-1]["auftrag"]
    assert "HINWEIS-NEUSTART" in implementierer[-1]["auftrag"]


def test_verschiedene_fehler_in_zwei_runden_fuehren_zu_einer_dritten_runde(tmp_path, monkeypatch):
    ablauf = lade_ablauf()
    gates = lade_gates()
    repo, plan_pfad, konfig_pfad, log_dir = repo_bauen(tmp_path, "verschiedene-fehler")
    fake_umgebung(monkeypatch, konfig_pfad, log_dir)
    auszuege = [
        "AssertionError: ERSTER-FEHLER",
        "AssertionError: ZWEITER-FEHLER",
    ]
    index = {"wert": 0}

    def pruefe(worktree, basis, step):
        if index["wert"] < len(auszuege):
            text = auszuege[index["wert"]]
            index["wert"] += 1
            return [gates.Pruefung(False, "Regression (schnell)", text)]
        index["wert"] += 1
        return [gates.Pruefung(True, "Regression (schnell)")]

    rc = ablauf.run(
        plan_pfad,
        None,
        root=repo,
        einrichten=lambda worktree: None,
        pruefe=pruefe,
        pruefe_rot=lambda worktree, testdateien: gates.Pruefung(True, "Tests rot"),
    )

    assert rc == 0
    assert len(aufrufe(log_dir, agent="implementierer")) == 3
    assert git(repo, "show", "harness/verschiedene-fehler:tools/a.py").strip() == "A = 1"
