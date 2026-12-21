"""Der Ablauf der Harness: Wellen, Steps, Zustand, Merge (tools/harness/ablauf.py).

Die Tests laufen in einem temporären Git-Repository. `einrichten`, `pruefe` und `pruefe_rot` werden
ersetzt; Scope-Prüfung und Hash der Testdateien sind echt. Agentenaufrufe gehen an ein Fake-Programm
(`MELDI_HARNESS_OPENCODE`), das je Agent und Step feste Dateien in den Worktree schreibt.
"""

import importlib
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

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
# Wie opencode run: Die Nachricht kommt über stdin.
AUFTRAG = sys.stdin.read()
STEP = Path.cwd().name
CONFIG = json.loads(Path(os.environ["FAKE_CONFIG"]).read_text(encoding="utf-8"))
LOG_DIR = Path(os.environ["FAKE_LOG"])
LOG_DIR.mkdir(parents=True, exist_ok=True)
ZEIT = time.time_ns()
AUFRUF = {
    "agent": AGENT,
    "step": STEP,
    "auftrag": AUFTRAG,
    "argv": ARGV,
    "cwd": str(Path.cwd()),
    "zeit": ZEIT,
}
dateiname = f"{ZEIT}_{os.getpid()}_{os.urandom(4).hex()}_{AGENT}.json"
(LOG_DIR / dateiname).write_text(json.dumps(AUFRUF, ensure_ascii=False), encoding="utf-8")
EINTRAG = CONFIG.get("steps", {}).get(STEP, {})


def sperre(pfad):
    while True:
        try:
            os.mkdir(pfad)
            return
        except FileExistsError:
            time.sleep(0.005)


def entsperre(pfad):
    try:
        os.rmdir(pfad)
    except OSError:
        pass


def messe(richtung):
    datei = Path(CONFIG["parallel_datei"])
    sperre(str(datei) + ".lock")
    try:
        if datei.exists():
            daten = json.loads(datei.read_text(encoding="utf-8"))
        else:
            daten = {"aktiv": 0, "max": 0, "folge": []}
        if richtung == "start":
            daten["aktiv"] += 1
            daten["max"] = max(daten["max"], daten["aktiv"])
            daten["folge"].append({"step": STEP, "aktiv": daten["aktiv"]})
        else:
            daten["aktiv"] -= 1
        datei.write_text(json.dumps(daten), encoding="utf-8")
    finally:
        entsperre(str(datei) + ".lock")


def schreibe(pfad, inhalt):
    ziel = Path(pfad)
    ziel.parent.mkdir(parents=True, exist_ok=True)
    ziel.write_text(inhalt, encoding="utf-8")


if AGENT == "tester":
    if EINTRAG.get("tester_fehler"):
        print("Tester scheitert absichtlich", file=sys.stderr, flush=True)
        sys.exit(2)
    if CONFIG.get("parallel_messen"):
        messe("start")
        time.sleep(float(CONFIG.get("parallel_schlaf", 0.5)))
        messe("ende")
    for pfad, inhalt in EINTRAG.get("tests", {}).items():
        schreibe(pfad, inhalt)
elif AGENT == "implementierer":
    if EINTRAG.get("implementierer_fehler"):
        print("Implementierer scheitert absichtlich", file=sys.stderr, flush=True)
        sys.exit(2)
    for pfad, inhalt in EINTRAG.get("dateien", {}).items():
        schreibe(pfad, inhalt)
    for pfad, inhalt in EINTRAG.get("testdateien_aendern", {}).items():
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


def lade_ablauf():
    return lade_modul("tools.harness.ablauf")


def lade_gates():
    return lade_modul("tools.harness.gates")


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


def step_daten(kennung: str, welle: int = 1, **werte) -> dict:
    daten = {
        "id": kennung,
        "welle": welle,
        "titel": f"Titel {kennung}",
        "auftrag": f"Auftrag {kennung}",
        "kontext": ["CLAUDE.md"],
        "dateien": [f"tools/{kennung}.py"],
        "tests": [f"backend/tests/test_{kennung.replace('-', '_')}.py"],
        "akzeptanz": [f"akzeptiert {kennung}"],
    }
    daten.update(werte)
    return daten


def schritt_konfig(tests: dict[str, str], dateien: dict[str, str], **extra) -> dict:
    daten = {"tests": tests, "dateien": dateien}
    daten.update(extra)
    return daten


def repo_bauen(
    tmp_path: Path,
    slug: str,
    steps: list[dict],
    konfig: dict,
    *,
    kopf: str = "# Testplan\n\n",
    katalog: str | None = None,
):
    repo = tmp_path / "repo"
    repo.mkdir()
    shutil.copytree(
        ROOT / "tools" / "harness",
        repo / "tools" / "harness",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    # Die Wellenprüfung (regression voll) hat keinen Ersatzparameter; ein harmloses Skript genügt.
    (repo / "tools" / "regression.py").write_text("import sys\nsys.exit(0)\n", encoding="utf-8")
    (repo / "run").write_text(FAKE_RUN, encoding="utf-8")
    (repo / "CLAUDE.md").write_text("# Regeln\n", encoding="utf-8")
    if katalog is None:
        katalog = (
            "# Was Meldi kann\n\n"
            "## Testbereich\n\n"
            "- Bestehende Funktion · `test_bestand.py::test_bestand`\n\n"
            "## Anderer Bereich\n\n"
            "- Andere Funktion · `test_andere.py::test_andere`\n"
        )
    (repo / "docs").mkdir()
    (repo / "docs" / "funktionen.md").write_text(katalog, encoding="utf-8")
    (repo / "docs" / "plaene").mkdir()
    plan_pfad = repo / "docs" / "plaene" / f"{slug}.md"
    plan_pfad.write_text(kopf + plan_markdown(steps), encoding="utf-8")
    (repo / ".gitignore").write_text(".harness/\n", encoding="utf-8")
    git(repo, "init", "-q")
    git(repo, "config", "user.name", "Test")
    git(repo, "config", "user.email", "test@example.invalid")
    git(repo, "symbolic-ref", "HEAD", "refs/heads/main")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "basis")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")

    konfig_pfad = tmp_path / "fake_config.json"
    konfig_pfad.write_text(json.dumps(konfig, ensure_ascii=False), encoding="utf-8")
    log_dir = tmp_path / "fake_log"
    log_dir.mkdir()
    return repo, plan_pfad, konfig_pfad, log_dir


def fake_umgebung(monkeypatch, konfig_pfad: Path, log_dir: Path) -> None:
    monkeypatch.setenv("MELDI_HARNESS_OPENCODE", sys.executable)
    monkeypatch.setenv("FAKE_CONFIG", str(konfig_pfad))
    monkeypatch.setenv("FAKE_LOG", str(log_dir))
    monkeypatch.setenv("MELDI_HARNESS_CLAUDE", sys.executable)


def aufrufe(log_dir: Path, *, step: str | None = None, agent: str | None = None) -> list[dict]:
    ergebnisse = []
    for pfad in log_dir.glob("*.json"):
        daten = json.loads(pfad.read_text(encoding="utf-8"))
        if step is not None and daten.get("step") != step:
            continue
        if agent is not None and daten.get("agent") != agent:
            continue
        ergebnisse.append(daten)
    ergebnisse.sort(key=lambda d: d.get("zeit", 0))
    return ergebnisse


def test_plan_mit_zwei_wellen_laeuft_bis_zum_gemergten_branch_durch(tmp_path, monkeypatch):
    ablauf = lade_ablauf()
    gates = lade_gates()
    steps = [
        step_daten(
            "s1-a",
            titel="Erster Schritt",
            auftrag="Lege A an",
            dateien=["tools/a.py"],
            tests=["backend/tests/test_a.py"],
            akzeptanz=["A ist da"],
            schnittstellen="def a() -> None",
            funktionen="Funktion A",
            funktionen_abschnitt="Testbereich",
        ),
        step_daten(
            "s2-b",
            welle=2,
            titel="Zweiter Schritt",
            auftrag="Lege B an",
            dateien=["tools/b.py"],
            tests=["backend/tests/test_b.py"],
            akzeptanz=["B ist da"],
            haengt_ab=["s1-a"],
            funktionen="Funktion B",
            funktionen_abschnitt="Testbereich",
        ),
    ]
    konfig = {
        "steps": {
            "s1-a": schritt_konfig(
                {"backend/tests/test_a.py": "def test_a_eins():\n    assert False\n"},
                {"tools/a.py": "A = 1\n"},
            ),
            "s2-b": schritt_konfig(
                {"backend/tests/test_b.py": "def test_b_eins():\n    assert False\n"},
                {"tools/b.py": "B = 2\n"},
            ),
        }
    }
    repo, plan_pfad, konfig_pfad, log_dir = repo_bauen(tmp_path, "probe", steps, konfig)
    fake_umgebung(monkeypatch, konfig_pfad, log_dir)

    einrichtungen = []

    def einrichten(worktree):
        pfad = Path(worktree)
        einrichtungen.append((pfad, git(pfad, "rev-parse", "--abbrev-ref", "HEAD").strip()))

    rot_aufrufe = []

    def pruefe_rot(worktree, testdateien):
        rot_aufrufe.append((Path(worktree), list(testdateien)))
        return gates.Pruefung(True, "Tests rot")

    geprueft = []

    def pruefe(worktree, basis, step):
        geprueft.append(step.id)
        return [gates.Pruefung(True, "Fake-Prüfung")]

    rc = ablauf.run(
        plan_pfad,
        None,
        root=repo,
        einrichten=einrichten,
        pruefe=pruefe,
        pruefe_rot=pruefe_rot,
    )

    assert rc == 0
    assert "harness/probe" in git(repo, "branch", "--list", "harness/probe")
    assert git(repo, "show", "harness/probe:tools/a.py").strip() == "A = 1"
    assert git(repo, "show", "harness/probe:tools/b.py").strip() == "B = 2"
    assert "def test_a_eins" in git(repo, "show", "harness/probe:backend/tests/test_a.py")
    assert "def test_b_eins" in git(repo, "show", "harness/probe:backend/tests/test_b.py")

    pfade = {wt.name: (wt, branch) for wt, branch in einrichtungen}
    assert pfade["s1-a"][1] == "harness-step/probe/s1-a"
    assert pfade["s2-b"][1] == "harness-step/probe/s2-b"
    assert pfade["s1-a"][0].resolve() == (repo / ".harness" / "wt" / "probe" / "s1-a").resolve()
    assert pfade["s2-b"][0].resolve() == (repo / ".harness" / "wt" / "probe" / "s2-b").resolve()

    zustand = json.loads((repo / ".harness" / "probe" / "state.json").read_text(encoding="utf-8"))
    assert isinstance(zustand, dict) and zustand

    assert {wt.name for wt, _ in rot_aufrufe} == {"s1-a", "s2-b"}
    assert {tuple(dateien) for _, dateien in rot_aufrufe} == {
        ("backend/tests/test_a.py",),
        ("backend/tests/test_b.py",),
    }
    assert set(geprueft) == {"s1-a", "s2-b"}


def test_steps_einer_welle_starten_parallel_und_hoechstens_bis_parallel(tmp_path, monkeypatch):
    ablauf = lade_ablauf()
    gates = lade_gates()
    monkeypatch.setenv("MELDI_HARNESS_PARALLEL", "2")
    parallel_datei = tmp_path / "parallel.json"
    ids = ["s1-a", "s1-b", "s1-c", "s1-d"]
    steps = []
    schritte = {}
    for kennung in ids:
        kurz = kennung.split("-")[1]
        steps.append(
            step_daten(
                kennung,
                dateien=[f"tools/{kurz}.py"],
                tests=[f"backend/tests/test_{kurz}.py"],
            )
        )
        schritte[kennung] = schritt_konfig(
            {f"backend/tests/test_{kurz}.py": f"def test_{kurz}_rot():\n    assert False\n"},
            {f"tools/{kurz}.py": f"{kurz.upper()} = 1\n"},
        )
    konfig = {
        "parallel_messen": True,
        "parallel_datei": str(parallel_datei),
        "parallel_schlaf": 0.5,
        "steps": schritte,
    }
    repo, plan_pfad, konfig_pfad, log_dir = repo_bauen(tmp_path, "parallel", steps, konfig)
    fake_umgebung(monkeypatch, konfig_pfad, log_dir)

    rc = ablauf.run(
        plan_pfad,
        None,
        root=repo,
        einrichten=lambda worktree: None,
        pruefe=lambda worktree, basis, step: [gates.Pruefung(True, "Fake-Prüfung")],
        pruefe_rot=lambda worktree, testdateien: gates.Pruefung(True, "Tests rot"),
    )

    assert rc == 0
    daten = json.loads(parallel_datei.read_text(encoding="utf-8"))
    assert daten["max"] == 2
    assert daten["aktiv"] == 0
    assert len(daten["folge"]) == 4
    assert max(eintrag["aktiv"] for eintrag in daten["folge"]) == 2
    assert len(aufrufe(log_dir, agent="tester")) == 4


def test_geaenderte_testdatei_durch_implementierer_fuehrt_nach_runden_zur_eskalation(tmp_path, monkeypatch):
    ablauf = lade_ablauf()
    gates = lade_gates()
    steps = [step_daten("s1-a", dateien=["tools/a.py"], tests=["backend/tests/test_a.py"])]
    konfig = {
        "steps": {
            "s1-a": {
                "tests": {"backend/tests/test_a.py": "def test_a_rot():\n    assert False\n"},
                "dateien": {"tools/a.py": "A = 1\n"},
                "testdateien_aendern": {"backend/tests/test_a.py": "def test_a_rot():\n    assert True\n"},
            }
        }
    }
    repo, plan_pfad, konfig_pfad, log_dir = repo_bauen(tmp_path, "eskalation", steps, konfig)
    fake_umgebung(monkeypatch, konfig_pfad, log_dir)

    rc = ablauf.run(
        plan_pfad,
        None,
        root=repo,
        einrichten=lambda worktree: None,
        pruefe=lambda worktree, basis, step: [gates.Pruefung(True, "Fake-Prüfung")],
        pruefe_rot=lambda worktree, testdateien: gates.Pruefung(True, "Tests rot"),
    )

    assert rc == 10
    eskalation = repo / ".harness" / "eskalation" / "eskalation.md"
    assert eskalation.is_file()
    text = eskalation.read_text(encoding="utf-8")
    assert "s1-a" in text
    assert "test_a.py" in text or "Testdatei" in text
    assert len(aufrufe(log_dir, step="s1-a", agent="implementierer")) == 3
    assert len(aufrufe(log_dir, step="s1-a", agent="tester")) == 1


def test_sofort_gruene_tests_des_testers_werden_eskaliert(tmp_path, monkeypatch):
    ablauf = lade_ablauf()
    gates = lade_gates()
    steps = [step_daten("s1-a", dateien=["tools/a.py"], tests=["backend/tests/test_a.py"])]
    konfig = {
        "steps": {
            "s1-a": schritt_konfig(
                {"backend/tests/test_a.py": "def test_a_gruen():\n    assert True\n"},
                {"tools/a.py": "A = 1\n"},
            )
        }
    }
    repo, plan_pfad, konfig_pfad, log_dir = repo_bauen(tmp_path, "rotprobe", steps, konfig)
    fake_umgebung(monkeypatch, konfig_pfad, log_dir)

    rc = ablauf.run(
        plan_pfad,
        None,
        root=repo,
        einrichten=lambda worktree: None,
        pruefe=lambda worktree, basis, step: [gates.Pruefung(True, "Fake-Prüfung")],
        pruefe_rot=lambda worktree, testdateien: gates.Pruefung(
            False, "Tests rot", "Die Tests laufen sofort grün durch"
        ),
    )

    assert rc == 10
    eskalation = repo / ".harness" / "rotprobe" / "eskalation.md"
    assert eskalation.is_file()
    text = eskalation.read_text(encoding="utf-8")
    assert "s1-a" in text
    assert "grün" in text or "rot" in text.lower()
    assert len(aufrufe(log_dir, step="s1-a", agent="implementierer")) == 0


def test_fehlerauszug_geht_in_naechster_runde_an_den_implementierer(tmp_path, monkeypatch):
    ablauf = lade_ablauf()
    gates = lade_gates()
    steps = [step_daten("s1-a", dateien=["tools/a.py"], tests=["backend/tests/test_a.py"])]
    konfig = {
        "steps": {
            "s1-a": schritt_konfig(
                {"backend/tests/test_a.py": "def test_a_rot():\n    assert False\n"},
                {"tools/a.py": "A = 1\n"},
            )
        }
    }
    repo, plan_pfad, konfig_pfad, log_dir = repo_bauen(tmp_path, "rueckgabe", steps, konfig)
    fake_umgebung(monkeypatch, konfig_pfad, log_dir)
    runden = {"zaehler": 0}

    def pruefe(worktree, basis, step):
        runden["zaehler"] += 1
        if runden["zaehler"] == 1:
            return [gates.Pruefung(False, "Regression (schnell)", "SPEZIELLER-FEHLER-CODE")]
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
    implementierer = aufrufe(log_dir, step="s1-a", agent="implementierer")
    assert len(implementierer) == 2
    assert "SPEZIELLER-FEHLER-CODE" not in implementierer[0]["auftrag"]
    assert "SPEZIELLER-FEHLER-CODE" in implementierer[1]["auftrag"]
    assert len(aufrufe(log_dir, step="s1-a", agent="tester")) == 1


def test_zweiter_run_nach_eskalation_setzt_beim_offenen_step_an_und_wiederholt_fertige_nicht(
    tmp_path, monkeypatch
):
    ablauf = lade_ablauf()
    gates = lade_gates()
    steps = [
        step_daten(
            "s1-a",
            dateien=["tools/a.py"],
            tests=["backend/tests/test_a.py"],
            schnittstellen="def a()\n",
        ),
        step_daten(
            "s2-b",
            welle=2,
            haengt_ab=["s1-a"],
            dateien=["tools/b.py"],
            tests=["backend/tests/test_b.py"],
        ),
    ]
    konfig = {
        "steps": {
            "s1-a": schritt_konfig(
                {"backend/tests/test_a.py": "def test_a_rot():\n    assert False\n"},
                {"tools/a.py": "A = 1\n"},
            ),
            "s2-b": schritt_konfig(
                {"backend/tests/test_b.py": "def test_b_rot():\n    assert False\n"},
                {"tools/b.py": "B = 2\n"},
            ),
        }
    }
    repo, plan_pfad, konfig_pfad, log_dir = repo_bauen(tmp_path, "resume", steps, konfig)
    fake_umgebung(monkeypatch, konfig_pfad, log_dir)

    def rot_erster(worktree, testdateien):
        if Path(worktree).name == "s2-b":
            return gates.Pruefung(False, "Tests rot", "grün")
        return gates.Pruefung(True, "Tests rot")

    erster = ablauf.run(
        plan_pfad,
        None,
        root=repo,
        einrichten=lambda worktree: None,
        pruefe=lambda worktree, basis, step: [gates.Pruefung(True, "Fake-Prüfung")],
        pruefe_rot=rot_erster,
    )
    assert erster == 10
    assert len(aufrufe(log_dir, step="s1-a", agent="tester")) == 1
    assert len(aufrufe(log_dir, step="s1-a", agent="implementierer")) == 1
    assert len(aufrufe(log_dir, step="s2-b", agent="implementierer")) == 0

    zweiter = ablauf.run(
        plan_pfad,
        None,
        root=repo,
        einrichten=lambda worktree: None,
        pruefe=lambda worktree, basis, step: [gates.Pruefung(True, "Fake-Prüfung")],
        pruefe_rot=lambda worktree, testdateien: gates.Pruefung(True, "Tests rot"),
    )

    assert zweiter == 0
    assert len(aufrufe(log_dir, step="s1-a", agent="tester")) == 1
    assert len(aufrufe(log_dir, step="s1-a", agent="implementierer")) == 1
    assert len(aufrufe(log_dir, step="s2-b", agent="implementierer")) == 1
    assert git(repo, "show", "harness/resume:tools/a.py").strip() == "A = 1"
    assert git(repo, "show", "harness/resume:tools/b.py").strip() == "B = 2"


def test_hinweis_erscheint_im_naechsten_auftrag_an_den_implementierer(tmp_path, monkeypatch):
    ablauf = lade_ablauf()
    gates = lade_gates()
    steps = [step_daten("s1-a", dateien=["tools/a.py"], tests=["backend/tests/test_a.py"])]
    konfig = {
        "steps": {
            "s1-a": schritt_konfig(
                {"backend/tests/test_a.py": "def test_a_rot():\n    assert False\n"},
                {"tools/a.py": "A = 1\n"},
            )
        }
    }
    repo, plan_pfad, konfig_pfad, log_dir = repo_bauen(tmp_path, "hinweisprobe", steps, konfig)
    fake_umgebung(monkeypatch, konfig_pfad, log_dir)

    erster = ablauf.run(
        plan_pfad,
        None,
        root=repo,
        einrichten=lambda worktree: None,
        pruefe=lambda worktree, basis, step: [gates.Pruefung(True, "Fake-Prüfung")],
        pruefe_rot=lambda worktree, testdateien: gates.Pruefung(False, "Tests rot", "grün"),
    )
    assert erster == 10

    cli = repo / "tools" / "harness" / "harness.py"
    hinweis = subprocess.run(
        [sys.executable, str(cli), "hinweis", "hinweisprobe", "s1-a", "Achte auf Sonderregel Q7"],
        cwd=repo,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert hinweis.returncode == 0, hinweis.stdout + hinweis.stderr

    zweiter = ablauf.run(
        plan_pfad,
        None,
        root=repo,
        einrichten=lambda worktree: None,
        pruefe=lambda worktree, basis, step: [gates.Pruefung(True, "Fake-Prüfung")],
        pruefe_rot=lambda worktree, testdateien: gates.Pruefung(True, "Tests rot"),
    )

    assert zweiter == 0
    implementierer = aufrufe(log_dir, step="s1-a", agent="implementierer")
    assert implementierer
    assert "Achte auf Sonderregel Q7" in implementierer[-1]["auftrag"]
    tester = aufrufe(log_dir, step="s1-a", agent="tester")
    assert len(tester) == 2
    assert "Achte auf Sonderregel Q7" not in tester[0]["auftrag"]
    assert "Achte auf Sonderregel Q7" in tester[-1]["auftrag"]


def test_hinweis_nach_nicht_rotem_tester_setzt_phase_zurueck_und_ruft_tester_erneut(
    tmp_path, monkeypatch
):
    ablauf = lade_ablauf()
    gates = lade_gates()
    steps = [step_daten("s1-a", dateien=["tools/a.py"], tests=["backend/tests/test_a.py"])]
    konfig = {
        "steps": {
            "s1-a": schritt_konfig(
                {"backend/tests/test_a.py": "def test_a_rot():\n    assert False\n"},
                {"tools/a.py": "A = 1\n"},
            )
        }
    }
    repo, plan_pfad, konfig_pfad, log_dir = repo_bauen(tmp_path, "testerhinweis", steps, konfig)
    fake_umgebung(monkeypatch, konfig_pfad, log_dir)

    def pruefe_rot(worktree, testdateien):
        if len(aufrufe(log_dir, step="s1-a", agent="tester")) < 2:
            return gates.Pruefung(False, "Tests rot", "Die Tests laufen sofort grün durch")
        return gates.Pruefung(True, "Tests rot")

    erster = ablauf.run(
        plan_pfad,
        None,
        root=repo,
        einrichten=lambda worktree: None,
        pruefe=lambda worktree, basis, step: [gates.Pruefung(True, "Fake-Prüfung")],
        pruefe_rot=pruefe_rot,
    )
    assert erster == 10
    assert len(aufrufe(log_dir, step="s1-a", agent="tester")) == 1

    cli = repo / "tools" / "harness" / "harness.py"
    hinweis = subprocess.run(
        [sys.executable, str(cli), "hinweis", "testerhinweis", "s1-a", "TESTER-HINWEIS-Q3"],
        cwd=repo,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert hinweis.returncode == 0, hinweis.stdout + hinweis.stderr

    zweiter = ablauf.run(
        plan_pfad,
        None,
        root=repo,
        einrichten=lambda worktree: None,
        pruefe=lambda worktree, basis, step: [gates.Pruefung(True, "Fake-Prüfung")],
        pruefe_rot=pruefe_rot,
    )

    assert zweiter == 0
    tester = aufrufe(log_dir, step="s1-a", agent="tester")
    assert len(tester) == 2
    assert "TESTER-HINWEIS-Q3" in tester[-1]["auftrag"]
    assert len(aufrufe(log_dir, step="s1-a", agent="implementierer")) == 1


def test_merge_konflikt_zwischen_steps_einer_welle_eskaliert(tmp_path, monkeypatch):
    ablauf = lade_ablauf()
    gates = lade_gates()
    slug = "mergekonflikt"
    steps = [
        step_daten("s1-a", dateien=["tools/a.py"], tests=["backend/tests/test_a.py"]),
        step_daten("s1-b", dateien=["tools/b.py"], tests=["backend/tests/test_b.py"]),
    ]
    repo, plan_pfad, konfig_pfad, log_dir = repo_bauen(tmp_path, slug, steps, {"steps": {}})
    fake_umgebung(monkeypatch, konfig_pfad, log_dir)
    for kennung, inhalt in (("s1-a", "A = 1\n"), ("s1-b", "B = 2\n")):
        zweig = f"harness-step/{slug}/{kennung}"
        git(repo, "checkout", "-q", "-b", zweig)
        (repo / "tools").mkdir(exist_ok=True)
        (repo / "tools" / "streit.py").write_text(inhalt, encoding="utf-8")
        git(repo, "add", "tools/streit.py")
        git(repo, "commit", "-q", "-m", f"streit {kennung}")
        git(repo, "checkout", "-q", "main")
    basis = git(repo, "rev-parse", "origin/main").strip()
    zustand = {
        "slug": slug,
        "branch": f"harness/{slug}",
        "steps": {
            "s1-a": {"phase": "fertig", "runden": 0, "basis": basis},
            "s1-b": {"phase": "fertig", "runden": 0, "basis": basis},
        },
        "wellen": {},
        "hinweise": {},
    }
    zustand_pfad = repo / ".harness" / slug / "state.json"
    zustand_pfad.parent.mkdir(parents=True, exist_ok=True)
    zustand_pfad.write_text(json.dumps(zustand), encoding="utf-8")

    rc = ablauf.run(
        plan_pfad,
        None,
        root=repo,
        einrichten=lambda worktree: None,
        pruefe=lambda worktree, basis_commit, step: [gates.Pruefung(True, "Fake-Prüfung")],
        pruefe_rot=lambda worktree, testdateien: gates.Pruefung(True, "Tests rot"),
    )

    assert rc == 10
    eskalation = repo / ".harness" / slug / "eskalation.md"
    assert eskalation.is_file()
    assert "Merge-Konflikt" in eskalation.read_text(encoding="utf-8")


def test_regression_voll_nach_dem_merge_eskaliert(tmp_path, monkeypatch):
    ablauf = lade_ablauf()
    gates = lade_gates()
    slug = "regrot"
    steps = [step_daten("s1-a", dateien=["tools/a.py"], tests=["backend/tests/test_a.py"])]
    konfig = {
        "steps": {
            "s1-a": schritt_konfig(
                {"backend/tests/test_a.py": "def test_a_rot():\n    assert False\n"},
                {"tools/a.py": "A = 1\n"},
            )
        }
    }
    repo, plan_pfad, konfig_pfad, log_dir = repo_bauen(tmp_path, slug, steps, konfig)
    fake_umgebung(monkeypatch, konfig_pfad, log_dir)
    (repo / "tools" / "regression.py").write_text("import sys\nsys.exit(1)\n", encoding="utf-8")
    git(repo, "add", "tools/regression.py")
    git(repo, "commit", "-q", "-m", "regression rot")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")

    rc = ablauf.run(
        plan_pfad,
        None,
        root=repo,
        einrichten=lambda worktree: None,
        pruefe=lambda worktree, basis_commit, step: [gates.Pruefung(True, "Fake-Prüfung")],
        pruefe_rot=lambda worktree, testdateien: gates.Pruefung(True, "Tests rot"),
    )

    assert rc == 10
    text = (repo / ".harness" / slug / "eskalation.md").read_text(encoding="utf-8")
    assert "Regression (voll)" in text


@pytest.mark.parametrize(
    ("fehler_feld", "ausloeser"),
    [
        ("tester_fehler", "Agent-Fehler (Tester)"),
        ("implementierer_fehler", "Agent-Fehler (Implementierer)"),
    ],
)
def test_agent_fehler_fuehrt_zur_eskalation(tmp_path, monkeypatch, fehler_feld, ausloeser):
    ablauf = lade_ablauf()
    gates = lade_gates()
    slug = f"fehler-{fehler_feld.replace('_', '-')}"
    steps = [step_daten("s1-a", dateien=["tools/a.py"], tests=["backend/tests/test_a.py"])]
    einstellung = schritt_konfig(
        {"backend/tests/test_a.py": "def test_a_rot():\n    assert False\n"},
        {"tools/a.py": "A = 1\n"},
    )
    einstellung[fehler_feld] = True
    konfig = {"steps": {"s1-a": einstellung}}
    repo, plan_pfad, konfig_pfad, log_dir = repo_bauen(tmp_path, slug, steps, konfig)
    fake_umgebung(monkeypatch, konfig_pfad, log_dir)

    rc = ablauf.run(
        plan_pfad,
        None,
        root=repo,
        einrichten=lambda worktree: None,
        pruefe=lambda worktree, basis_commit, step: [gates.Pruefung(True, "Fake-Prüfung")],
        pruefe_rot=lambda worktree, testdateien: gates.Pruefung(True, "Tests rot"),
    )

    assert rc == 10
    text = (repo / ".harness" / slug / "eskalation.md").read_text(encoding="utf-8")
    assert ausloeser in text
    assert "s1-a" in text


def test_tester_ausserhalb_der_tests_eskaliert(tmp_path, monkeypatch):
    ablauf = lade_ablauf()
    gates = lade_gates()
    slug = "testerscope"
    steps = [step_daten("s1-a", dateien=["tools/a.py"], tests=["backend/tests/test_a.py"])]
    konfig = {
        "steps": {
            "s1-a": schritt_konfig(
                {
                    "backend/tests/test_a.py": "def test_a_rot():\n    assert False\n",
                    "tools/fremd.py": "FREMD = 1\n",
                },
                {"tools/a.py": "A = 1\n"},
            )
        }
    }
    repo, plan_pfad, konfig_pfad, log_dir = repo_bauen(tmp_path, slug, steps, konfig)
    fake_umgebung(monkeypatch, konfig_pfad, log_dir)

    rc = ablauf.run(
        plan_pfad,
        None,
        root=repo,
        einrichten=lambda worktree: None,
        pruefe=lambda worktree, basis_commit, step: [gates.Pruefung(True, "Fake-Prüfung")],
        pruefe_rot=lambda worktree, testdateien: gates.Pruefung(True, "Tests rot"),
    )

    assert rc == 10
    text = (repo / ".harness" / slug / "eskalation.md").read_text(encoding="utf-8")
    assert "Scope des Testers verletzt" in text
    assert "tools/fremd.py" in text


def test_lauf_nimmt_den_plan_in_den_branch_auf(tmp_path, monkeypatch):
    ablauf = lade_ablauf()
    gates = lade_gates()
    slug = "planbranch"
    steps = [step_daten("s1-a", dateien=["tools/a.py"], tests=["backend/tests/test_a.py"])]
    konfig = {
        "steps": {
            "s1-a": schritt_konfig(
                {"backend/tests/test_a.py": "def test_a_rot():\n    assert False\n"},
                {"tools/a.py": "A = 1\n"},
            )
        }
    }
    repo, plan_pfad, konfig_pfad, log_dir = repo_bauen(tmp_path, slug, steps, konfig)
    fake_umgebung(monkeypatch, konfig_pfad, log_dir)
    inhalt = plan_pfad.read_text(encoding="utf-8")
    git(repo, "rm", "-q", f"docs/plaene/{slug}.md")
    git(repo, "commit", "-q", "-m", "Plan entfernen")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    plan_pfad.parent.mkdir(parents=True, exist_ok=True)
    plan_pfad.write_text(inhalt, encoding="utf-8")

    rc = ablauf.run(
        plan_pfad,
        None,
        root=repo,
        einrichten=lambda worktree: None,
        pruefe=lambda worktree, basis_commit, step: [gates.Pruefung(True, "Fake-Prüfung")],
        pruefe_rot=lambda worktree, testdateien: gates.Pruefung(True, "Tests rot"),
    )

    assert rc == 0
    assert git(repo, "show", f"harness/{slug}:docs/plaene/{slug}.md") == inhalt


def test_auftrag_enthaelt_nie_text_anderer_steps_oder_den_ganzen_plan(tmp_path, monkeypatch):
    ablauf = lade_ablauf()
    gates = lade_gates()
    steps = [
        step_daten(
            "s1-a",
            titel="TITEL-ALPHA",
            auftrag="AUFTRAG-ALPHA bitte umsetzen",
            kontext=["docs/kontext_alpha.md"],
            dateien=["tools/alpha.py"],
            tests=["backend/tests/test_alpha.py"],
            akzeptanz=["AKZEPT-ALPHA"],
            schnittstellen="SCHNITT-ALPHA",
        ),
        step_daten(
            "s1-b",
            titel="TITEL-BETA",
            auftrag="AUFTRAG-BETA bitte umsetzen",
            kontext=["docs/kontext_beta.md"],
            dateien=["tools/beta.py"],
            tests=["backend/tests/test_beta.py"],
            akzeptanz=["AKZEPT-BETA"],
            schnittstellen="SCHNITT-BETA",
        ),
    ]
    konfig = {
        "steps": {
            "s1-a": schritt_konfig(
                {"backend/tests/test_alpha.py": "def test_alpha():\n    assert False\n"},
                {"tools/alpha.py": "ALPHA = 1\n"},
            ),
            "s1-b": schritt_konfig(
                {"backend/tests/test_beta.py": "def test_beta():\n    assert False\n"},
                {"tools/beta.py": "BETA = 1\n"},
            ),
        }
    }
    repo, plan_pfad, konfig_pfad, log_dir = repo_bauen(
        tmp_path, "abgrenzung", steps, konfig, kopf="# Testplan\n\nPLAN-KOPF-GEHEIM\n\n"
    )
    fake_umgebung(monkeypatch, konfig_pfad, log_dir)

    rc = ablauf.run(
        plan_pfad,
        None,
        root=repo,
        einrichten=lambda worktree: None,
        pruefe=lambda worktree, basis, step: [gates.Pruefung(True, "Fake-Prüfung")],
        pruefe_rot=lambda worktree, testdateien: gates.Pruefung(True, "Tests rot"),
    )
    assert rc == 0

    eigen = {
        "s1-a": [
            "TITEL-ALPHA",
            "AUFTRAG-ALPHA",
            "AKZEPT-ALPHA",
            "SCHNITT-ALPHA",
            "docs/kontext_alpha.md",
            "backend/tests/test_alpha.py",
            "tools/alpha.py",
        ],
        "s1-b": [
            "TITEL-BETA",
            "AUFTRAG-BETA",
            "AKZEPT-BETA",
            "SCHNITT-BETA",
            "docs/kontext_beta.md",
            "backend/tests/test_beta.py",
            "tools/beta.py",
        ],
    }
    fremd = {
        "s1-a": [
            "TITEL-BETA",
            "AUFTRAG-BETA",
            "AKZEPT-BETA",
            "SCHNITT-BETA",
            "docs/kontext_beta.md",
            "backend/tests/test_beta.py",
            "tools/beta.py",
        ],
        "s1-b": [
            "TITEL-ALPHA",
            "AUFTRAG-ALPHA",
            "AKZEPT-ALPHA",
            "SCHNITT-ALPHA",
            "docs/kontext_alpha.md",
            "backend/tests/test_alpha.py",
            "tools/alpha.py",
        ],
    }
    for kennung in ("s1-a", "s1-b"):
        tester = aufrufe(log_dir, step=kennung, agent="tester")
        implementierer = aufrufe(log_dir, step=kennung, agent="implementierer")
        assert len(tester) == 1
        assert len(implementierer) == 1
        tester_text = tester[0]["auftrag"]
        for pflicht in eigen[kennung][:-1]:
            assert pflicht in tester_text
        for verboten in fremd[kennung]:
            assert verboten not in tester_text
        assert "PLAN-KOPF-GEHEIM" not in tester_text
        assert "```step" not in tester_text
        implementierer_text = implementierer[0]["auftrag"]
        for pflicht in eigen[kennung]:
            assert pflicht in implementierer_text
        for verboten in fremd[kennung]:
            assert verboten not in implementierer_text
        assert "PLAN-KOPF-GEHEIM" not in implementierer_text
        assert "```step" not in implementierer_text


def test_funktionen_md_eintrag_nennt_neue_testnamen_im_katalogformat(tmp_path, monkeypatch):
    ablauf = lade_ablauf()
    gates = lade_gates()
    steps = [
        step_daten(
            "s1-a",
            titel="Katalogeintrag",
            auftrag="Neue Funktion",
            dateien=["tools/neu.py"],
            tests=["backend/tests/test_neu.py", "frontend/src/neu.test.ts"],
            funktionen="Neue Funktion der Harness",
            funktionen_abschnitt="Testbereich",
        )
    ]
    konfig = {
        "steps": {
            "s1-a": schritt_konfig(
                {
                    "backend/tests/test_neu.py": (
                        "def test_eins():\n    assert False\n\n"
                        "def test_zwei():\n    assert False\n\n"
                        "def hilfe():\n    pass\n"
                    ),
                    "frontend/src/neu.test.ts": (
                        'describe("Gruppe", () => {\n'
                        '  it("rechnet richtig", () => {\n'
                        "    expect(1).toBe(1)\n"
                        "  })\n"
                        "})\n"
                    ),
                },
                {"tools/neu.py": "NEU = 1\n"},
            )
        }
    }
    repo, plan_pfad, konfig_pfad, log_dir = repo_bauen(tmp_path, "katalogprobe", steps, konfig)
    fake_umgebung(monkeypatch, konfig_pfad, log_dir)

    rc = ablauf.run(
        plan_pfad,
        None,
        root=repo,
        einrichten=lambda worktree: None,
        pruefe=lambda worktree, basis, step: [gates.Pruefung(True, "Fake-Prüfung")],
        pruefe_rot=lambda worktree, testdateien: gates.Pruefung(True, "Tests rot"),
    )

    assert rc == 0
    katalog = git(repo, "show", "harness/katalogprobe:docs/funktionen.md")
    zeilen = [z for z in katalog.splitlines() if z.startswith("- Neue Funktion der Harness · ")]
    assert len(zeilen) == 1
    verweise = re.findall(r"`([^`]+)`", zeilen[0].split(" · ", 1)[1])
    assert set(verweise) == {
        "test_neu.py::test_eins",
        "test_neu.py::test_zwei",
        "src/neu.test.ts › rechnet richtig",
    }
    assert len(verweise) == 3
    assert katalog.index("## Testbereich") < katalog.index("- Neue Funktion der Harness") < katalog.index(
        "## Anderer Bereich"
    )
    assert "Bestehende Funktion" in katalog


def test_abbrechen_schreibt_bericht_und_setzt_zustand_auf_abgebrochen(tmp_path, monkeypatch):
    ablauf = lade_ablauf()
    gates = lade_gates()
    steps = [step_daten("s1-a", dateien=["tools/a.py"], tests=["backend/tests/test_a.py"])]
    konfig = {
        "steps": {
            "s1-a": schritt_konfig(
                {"backend/tests/test_a.py": "def test_a_rot():\n    assert False\n"},
                {"tools/a.py": "A = 1\n"},
            )
        }
    }
    repo, plan_pfad, konfig_pfad, log_dir = repo_bauen(tmp_path, "abbruchprobe", steps, konfig)
    fake_umgebung(monkeypatch, konfig_pfad, log_dir)

    erster = ablauf.run(
        plan_pfad,
        None,
        root=repo,
        einrichten=lambda worktree: None,
        pruefe=lambda worktree, basis, step: [gates.Pruefung(True, "Fake-Prüfung")],
        pruefe_rot=lambda worktree, testdateien: gates.Pruefung(False, "Tests rot", "grün"),
    )
    assert erster == 10

    cli = repo / "tools" / "harness" / "harness.py"
    abbrechen = subprocess.run(
        [sys.executable, str(cli), "abbrechen", "abbruchprobe", "Grund: Test entfernt"],
        cwd=repo,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert abbrechen.returncode == 0, abbrechen.stdout + abbrechen.stderr

    bericht = repo / ".harness" / "abbruchprobe" / "bericht.md"
    assert bericht.is_file()
    assert "Grund: Test entfernt" in bericht.read_text(encoding="utf-8")
    zustand_text = (repo / ".harness" / "abbruchprobe" / "state.json").read_text(encoding="utf-8")
    assert "abgebrochen" in zustand_text

    status = subprocess.run(
        [sys.executable, str(cli), "status", "abbruchprobe"],
        cwd=repo,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert status.returncode == 0, status.stdout + status.stderr
    ausgabe = status.stdout + status.stderr
    assert "abbruchprobe" in ausgabe or "abgebrochen" in ausgabe or "s1-a" in ausgabe


def test_lauf_veraendert_den_haupt_checkout_nicht(tmp_path, monkeypatch):
    ablauf = lade_ablauf()
    gates = lade_gates()
    steps = [step_daten("s1-a", dateien=["tools/a.py"], tests=["backend/tests/test_a.py"])]
    konfig = {
        "steps": {
            "s1-a": schritt_konfig(
                {"backend/tests/test_a.py": "def test_a_rot():\n    assert False\n"},
                {"tools/a.py": "A = 1\n"},
            )
        }
    }
    repo, plan_pfad, konfig_pfad, log_dir = repo_bauen(tmp_path, "haupt", steps, konfig)
    fake_umgebung(monkeypatch, konfig_pfad, log_dir)
    git(repo, "checkout", "-q", "-b", "arbeit")
    (repo / "CLAUDE.md").write_text("# Geänderte Regeln\n", encoding="utf-8")

    rc = ablauf.run(
        plan_pfad,
        None,
        root=repo,
        einrichten=lambda worktree: None,
        pruefe=lambda worktree, basis, step: [gates.Pruefung(True, "Fake-Prüfung")],
        pruefe_rot=lambda worktree, testdateien: gates.Pruefung(True, "Tests rot"),
    )

    assert rc == 0
    assert git(repo, "rev-parse", "--abbrev-ref", "HEAD").strip() == "arbeit"
    assert (repo / "CLAUDE.md").read_text(encoding="utf-8") == "# Geänderte Regeln\n"
    assert "M CLAUDE.md" in git(repo, "status", "--porcelain")
    assert git(repo, "show", "harness/haupt:tools/a.py").strip() == "A = 1"
    assert git(repo, "show", "harness/haupt:backend/tests/test_a.py").startswith("def test_a_rot")


def test_harness_cli_registriert_run_status_hinweis_und_abbrechen():
    skript = ROOT / "tools" / "harness" / "harness.py"
    for befehl in ("run", "status", "hinweis", "abbrechen"):
        erg = subprocess.run(
            [sys.executable, str(skript), befehl, "--help"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        assert erg.returncode == 0, f"{befehl}: {erg.stdout}{erg.stderr}"
    hilfe = subprocess.run(
        [sys.executable, str(skript), "run", "--help"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
    ).stdout
    assert "--sitzung" in hilfe
    assert "--ab-welle" in hilfe
