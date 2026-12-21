"""Eskalation an Opus in der Harness (tools/harness/eskalation.py, tools/harness/ablauf.py).

Die Tests laufen in einem temporären Git-Repository. Agentenaufrufe gehen an Fake-Programme:
opencode über `MELDI_HARNESS_OPENCODE` (Python führt die Datei `run` im Worktree aus), claude
über `MELDI_HARNESS_CLAUDE` (ausführbares Skript). Der Fake-claude führt je Aufruf eine Aktion
aus (`hinweis`, `abbrechen`, `plan_ungueltig`) und protokolliert seine Argumente sowie den
Stand von eskalation.md.
"""

import importlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]

FAKE_OPENCODE = '''#!/usr/bin/env python3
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
AUFRUF = {"agent": AGENT, "step": STEP, "auftrag": AUFTRAG, "argv": ARGV, "zeit": ZEIT}
dateiname = f"{ZEIT}_{os.getpid()}_{os.urandom(4).hex()}_{AGENT}.json"
(LOG_DIR / dateiname).write_text(json.dumps(AUFRUF, ensure_ascii=False), encoding="utf-8")
EINTRAG = CONFIG.get("steps", {}).get(STEP, {})


def schreibe(pfad, inhalt):
    ziel = Path(pfad)
    ziel.parent.mkdir(parents=True, exist_ok=True)
    ziel.write_text(inhalt, encoding="utf-8")


if AGENT == "tester":
    if EINTRAG.get("tester_fehler"):
        print("Tester scheitert absichtlich", file=sys.stderr, flush=True)
        sys.exit(2)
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

FAKE_CLAUDE = '''
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

ARGV = sys.argv[1:]


def lies_stdin():
    teile = []

    def lese():
        try:
            teile.append(sys.stdin.read())
        except Exception:
            pass

    faden = threading.Thread(target=lese, daemon=True)
    faden.start()
    faden.join(0.5)
    return teile[0] if teile else ""


LOG_DIR = Path(os.environ["FAKE_CLAUDE_LOG"])
LOG_DIR.mkdir(parents=True, exist_ok=True)
REPO = Path(os.environ["FAKE_REPO"])
SLUG = os.environ["FAKE_SLUG"]
CONFIG = json.loads(Path(os.environ["FAKE_CLAUDE_CONFIG"]).read_text(encoding="utf-8"))
index_datei = LOG_DIR / "index.txt"
index = int(index_datei.read_text(encoding="utf-8")) if index_datei.is_file() else 0
index_datei.write_text(str(index + 1), encoding="utf-8")
eskalation_pfad = REPO / ".harness" / SLUG / "eskalation.md"
eskalation_md = eskalation_pfad.read_text(encoding="utf-8") if eskalation_pfad.is_file() else ""
stdin_text = lies_stdin()
aufruf = {
    "index": index,
    "argv": ARGV,
    "cwd": os.getcwd(),
    "stdin": stdin_text,
    "eskalation_md": eskalation_md,
    "zeit": time.time_ns(),
}
(LOG_DIR / f"{index:03d}.json").write_text(json.dumps(aufruf, ensure_ascii=False), encoding="utf-8")

aktionen = CONFIG.get("aktionen", [])
aktion = aktionen[index] if index < len(aktionen) else {}
harness = REPO / "tools" / "harness" / "harness.py"
art = aktion.get("art", "nichts")
if art == "hinweis":
    erg = subprocess.run(
        [sys.executable, str(harness), "hinweis", SLUG, aktion.get("step", "s1-a"), aktion["text"]],
        cwd=REPO,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    if erg.returncode != 0:
        print(erg.stdout + erg.stderr, file=sys.stderr, flush=True)
        sys.exit(3)
elif art == "abbrechen":
    erg = subprocess.run(
        [sys.executable, str(harness), "abbrechen", SLUG, aktion.get("grund", "Ende")],
        cwd=REPO,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    if erg.returncode != 0:
        print(erg.stdout + erg.stderr, file=sys.stderr, flush=True)
        sys.exit(3)
elif art == "plan_ungueltig":
    pfad = Path(os.environ["FAKE_PLAN"])
    pfad.write_text(
        pfad.read_text(encoding="utf-8") + '\\n```step\\nid = "s1-kaputt"\\nwelle = 1\\n```\\n',
        encoding="utf-8",
    )

print(aktion.get("ausgabe", "OK"), flush=True)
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


def repo_bauen(tmp_path: Path, slug: str, steps: list[dict], konfig: dict, *, claude_aktionen=None):
    repo = tmp_path / "repo"
    repo.mkdir()
    shutil.copytree(
        ROOT / "tools" / "harness",
        repo / "tools" / "harness",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    # Die Wellenprüfung (regression voll) hat keinen Ersatzparameter; ein harmloses Skript genügt.
    (repo / "tools" / "regression.py").write_text("import sys\nsys.exit(0)\n", encoding="utf-8")
    (repo / "run").write_text(FAKE_OPENCODE, encoding="utf-8")
    (repo / "CLAUDE.md").write_text("# Regeln\n", encoding="utf-8")
    (repo / "docs").mkdir()
    (repo / "docs" / "funktionen.md").write_text(
        "# Was Meldi kann\n\n## Testbereich\n\n"
        "- Bestehende Funktion · `test_bestand.py::test_bestand`\n",
        encoding="utf-8",
    )
    (repo / "docs" / "plaene").mkdir()
    plan_pfad = repo / "docs" / "plaene" / f"{slug}.md"
    plan_pfad.write_text("# Testplan\n\n" + plan_markdown(steps), encoding="utf-8")
    (repo / ".gitignore").write_text(".harness/\n", encoding="utf-8")
    git(repo, "init", "-q")
    git(repo, "config", "user.name", "Test")
    git(repo, "config", "user.email", "test@example.invalid")
    git(repo, "symbolic-ref", "HEAD", "refs/heads/main")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "basis")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")

    opencode_konfig = tmp_path / "opencode_config.json"
    opencode_konfig.write_text(json.dumps(konfig, ensure_ascii=False), encoding="utf-8")
    opencode_log = tmp_path / "opencode_log"
    opencode_log.mkdir()

    claude_konfig = tmp_path / "claude_config.json"
    claude_konfig.write_text(
        json.dumps({"aktionen": list(claude_aktionen or [])}, ensure_ascii=False), encoding="utf-8"
    )
    claude_log = tmp_path / "claude_log"
    claude_log.mkdir()

    claude_bin = tmp_path / "bin"
    claude_bin.mkdir()
    claude_py = claude_bin / "claude.py"
    claude_py.write_text(FAKE_CLAUDE, encoding="utf-8")
    if os.name == "nt":
        claude_programm = claude_bin / "claude.cmd"
        claude_programm.write_text(
            f'@"{sys.executable}" "{claude_py}" %*\r\n', encoding="utf-8"
        )
    else:
        claude_programm = claude_bin / "claude"
        claude_programm.write_text(
            f'#!/bin/sh\nexec "{sys.executable}" "{claude_py}" "$@"\n', encoding="utf-8"
        )
        claude_programm.chmod(0o755)

    return SimpleNamespace(
        repo=repo,
        plan=plan_pfad,
        opencode_konfig=opencode_konfig,
        opencode_log=opencode_log,
        claude_konfig=claude_konfig,
        claude_log=claude_log,
        claude_programm=claude_programm,
    )


def fake_umgebung(monkeypatch, umgebung, slug: str) -> None:
    monkeypatch.setenv("MELDI_HARNESS_OPENCODE", sys.executable)
    monkeypatch.setenv("FAKE_CONFIG", str(umgebung.opencode_konfig))
    monkeypatch.setenv("FAKE_LOG", str(umgebung.opencode_log))
    monkeypatch.setenv("MELDI_HARNESS_CLAUDE", str(umgebung.claude_programm))
    monkeypatch.setenv("FAKE_CLAUDE_CONFIG", str(umgebung.claude_konfig))
    monkeypatch.setenv("FAKE_CLAUDE_LOG", str(umgebung.claude_log))
    monkeypatch.setenv("FAKE_REPO", str(umgebung.repo))
    monkeypatch.setenv("FAKE_SLUG", slug)
    monkeypatch.setenv("FAKE_PLAN", str(umgebung.plan))
    monkeypatch.setenv(
        "PATH", str(umgebung.claude_programm.parent) + os.pathsep + os.environ.get("PATH", "")
    )


def opencode_aufrufe(log_dir: Path, *, step: str | None = None, agent: str | None = None) -> list[dict]:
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


def claude_aufrufe(log_dir: Path) -> list[dict]:
    ergebnisse = [json.loads(pfad.read_text(encoding="utf-8")) for pfad in log_dir.glob("*.json")]
    ergebnisse.sort(key=lambda d: d["index"])
    return ergebnisse


def wert_nach(argumente: list[str], flag: str) -> str:
    assert flag in argumente, f"{flag} fehlt in {argumente}"
    return argumente[argumente.index(flag) + 1]


def einfache_konfig() -> dict:
    return {
        "steps": {
            "s1-a": {
                "tests": {"backend/tests/test_a.py": "def test_a_rot():\n    assert False\n"},
                "dateien": {"tools/a.py": "A = 1\n"},
            }
        }
    }


def test_mit_sitzungs_id_enthaelt_resume_und_fork_session_ohne_nicht(tmp_path, monkeypatch):
    ablauf = lade_ablauf()
    gates = lade_gates()

    for fall, sitzung in (("mit", "SITZUNG-ABC-123"), ("ohne", None)):
        basis = tmp_path / fall
        basis.mkdir()
        slug = f"ses-{fall}"
        steps = [step_daten("s1-a", dateien=["tools/a.py"], tests=["backend/tests/test_a.py"])]
        umgebung = repo_bauen(
            basis,
            slug,
            steps,
            einfache_konfig(),
            claude_aktionen=[{"art": "abbrechen", "grund": "Ende", "ausgabe": "OK"}],
        )
        fake_umgebung(monkeypatch, umgebung, slug)

        rc = ablauf.run(
            umgebung.plan,
            sitzung,
            root=umgebung.repo,
            einrichten=lambda worktree: None,
            pruefe=lambda worktree, basis_commit, step: [gates.Pruefung(True, "Fake-Prüfung")],
            pruefe_rot=lambda worktree, testdateien: gates.Pruefung(False, "Tests rot", "grün"),
        )

        assert rc != 0
        aufrufe = claude_aufrufe(umgebung.claude_log)
        assert len(aufrufe) == 1
        argumente = aufrufe[0]["argv"]
        assert "-p" in argumente
        assert wert_nach(argumente, "--model") == "opus"
        if sitzung is not None:
            assert "--resume" in argumente
            assert wert_nach(argumente, "--resume") == sitzung
            assert "--fork-session" in argumente
        else:
            assert "--resume" not in argumente
            assert "--fork-session" not in argumente
        assert "s1-a" in aufrufe[0]["eskalation_md"]


def test_claude_befehl_gibt_erlaubte_aktionen_frei(tmp_path, monkeypatch):
    ablauf = lade_ablauf()
    gates = lade_gates()
    slug = "erlaubnis"
    steps = [step_daten("s1-a", dateien=["tools/a.py"], tests=["backend/tests/test_a.py"])]
    umgebung = repo_bauen(
        tmp_path,
        slug,
        steps,
        einfache_konfig(),
        claude_aktionen=[{"art": "abbrechen", "grund": "Ende", "ausgabe": "OK"}],
    )
    fake_umgebung(monkeypatch, umgebung, slug)

    rc = ablauf.run(
        umgebung.plan,
        None,
        root=umgebung.repo,
        einrichten=lambda worktree: None,
        pruefe=lambda worktree, basis_commit, step: [gates.Pruefung(True, "Fake-Prüfung")],
        pruefe_rot=lambda worktree, testdateien: gates.Pruefung(False, "Tests rot", "grün"),
    )

    assert rc != 0
    argumente = claude_aufrufe(umgebung.claude_log)[0]["argv"]
    assert "--allowedTools" in argumente
    freigaben = [
        "Bash(python tools/harness/harness.py hinweis:*)",
        "Bash(python tools/harness/harness.py abbrechen:*)",
        "Bash(python tools/harness/harness.py check:*)",
        f"Edit(docs/plaene/{slug}.md)",
    ]
    for freigabe in freigaben:
        assert freigabe in argumente
    assert argumente.index("--allowedTools") < min(argumente.index(f) for f in freigaben)


def test_nach_gesetztem_hinweis_laeuft_der_step_weiter(tmp_path, monkeypatch):
    ablauf = lade_ablauf()
    gates = lade_gates()
    slug = "hinweisweiter"
    steps = [step_daten("s1-a", dateien=["tools/a.py"], tests=["backend/tests/test_a.py"])]
    umgebung = repo_bauen(
        tmp_path,
        slug,
        steps,
        einfache_konfig(),
        claude_aktionen=[
            {
                "art": "hinweis",
                "step": "s1-a",
                "text": "HINWEIS-WEITER",
                "ausgabe": "ERGEBNIS-HINWEIS",
            }
        ],
    )
    fake_umgebung(monkeypatch, umgebung, slug)
    rot_aufrufe = {"anzahl": 0}

    def pruefe_rot(worktree, testdateien):
        rot_aufrufe["anzahl"] += 1
        if rot_aufrufe["anzahl"] == 1:
            return gates.Pruefung(False, "Tests rot", "Die Tests laufen sofort grün durch")
        return gates.Pruefung(True, "Tests rot")

    rc = ablauf.run(
        umgebung.plan,
        None,
        root=umgebung.repo,
        einrichten=lambda worktree: None,
        pruefe=lambda worktree, basis_commit, step: [gates.Pruefung(True, "Fake-Prüfung")],
        pruefe_rot=pruefe_rot,
    )

    assert rc == 0
    assert len(claude_aufrufe(umgebung.claude_log)) == 1
    implementierer = opencode_aufrufe(umgebung.opencode_log, step="s1-a", agent="implementierer")
    assert len(implementierer) == 1
    assert "HINWEIS-WEITER" in implementierer[0]["auftrag"]
    assert git(umgebung.repo, "show", f"harness/{slug}:tools/a.py").strip() == "A = 1"


def test_plan_aenderung_ohne_gruenes_check_bricht_lauf_ab(tmp_path, monkeypatch):
    ablauf = lade_ablauf()
    gates = lade_gates()
    slug = "plankaputt"
    steps = [step_daten("s1-a", dateien=["tools/a.py"], tests=["backend/tests/test_a.py"])]
    umgebung = repo_bauen(
        tmp_path,
        slug,
        steps,
        einfache_konfig(),
        claude_aktionen=[{"art": "plan_ungueltig", "ausgabe": "ERGEBNIS-PLAN-KAPUTT"}],
    )
    fake_umgebung(monkeypatch, umgebung, slug)

    rc = ablauf.run(
        umgebung.plan,
        None,
        root=umgebung.repo,
        einrichten=lambda worktree: None,
        pruefe=lambda worktree, basis_commit, step: [gates.Pruefung(True, "Fake-Prüfung")],
        pruefe_rot=lambda worktree, testdateien: gates.Pruefung(False, "Tests rot", "grün"),
    )

    assert rc != 0
    assert len(claude_aufrufe(umgebung.claude_log)) == 1
    assert "s1-kaputt" in umgebung.plan.read_text(encoding="utf-8")
    assert opencode_aufrufe(umgebung.opencode_log, step="s1-a", agent="implementierer") == []


def test_nach_fuenf_eskalationen_wird_abgebrochen(tmp_path, monkeypatch):
    ablauf = lade_ablauf()
    gates = lade_gates()
    slug = "fuenfmal"
    steps = [step_daten("s1-a", dateien=["tools/a.py"], tests=["backend/tests/test_a.py"])]
    aktionen = [
        {"art": "hinweis", "step": "s1-a", "text": f"HINWEIS-{i}", "ausgabe": f"ERGEBNIS-{i}"}
        for i in range(1, 6)
    ]
    # Sicherung gegen eine Endlosschleife, falls die Obergrenze nicht greift.
    aktionen.append({"art": "abbrechen", "grund": "zu viele", "ausgabe": "ZU-VIEL"})
    umgebung = repo_bauen(tmp_path, slug, steps, einfache_konfig(), claude_aktionen=aktionen)
    fake_umgebung(monkeypatch, umgebung, slug)

    rc = ablauf.run(
        umgebung.plan,
        None,
        root=umgebung.repo,
        einrichten=lambda worktree: None,
        pruefe=lambda worktree, basis_commit, step: [gates.Pruefung(True, "Fake-Prüfung")],
        pruefe_rot=lambda worktree, testdateien: gates.Pruefung(False, "Tests rot", "grün"),
    )

    assert rc != 0
    assert len(claude_aufrufe(umgebung.claude_log)) == 5
    assert opencode_aufrufe(umgebung.opencode_log, step="s1-a", agent="implementierer") == []


def test_zweite_eskalation_bekommt_ergebnis_der_ersten_mit(tmp_path, monkeypatch):
    ablauf = lade_ablauf()
    gates = lade_gates()
    slug = "zweitrunde"
    steps = [step_daten("s1-a", dateien=["tools/a.py"], tests=["backend/tests/test_a.py"])]
    konfig = einfache_konfig()
    konfig["steps"]["s1-a"]["implementierer_fehler"] = True
    umgebung = repo_bauen(
        tmp_path,
        slug,
        steps,
        konfig,
        claude_aktionen=[
            {"art": "hinweis", "step": "s1-a", "text": "ERGEBNIS-EINS", "ausgabe": "ERGEBNIS-EINS"},
            {"art": "abbrechen", "grund": "ERGEBNIS-ZWEI", "ausgabe": "ERGEBNIS-ZWEI"},
        ],
    )
    fake_umgebung(monkeypatch, umgebung, slug)
    rot_aufrufe = {"anzahl": 0}

    def pruefe_rot(worktree, testdateien):
        rot_aufrufe["anzahl"] += 1
        if rot_aufrufe["anzahl"] == 1:
            return gates.Pruefung(False, "Tests rot", "Die Tests laufen sofort grün durch")
        return gates.Pruefung(True, "Tests rot")

    rc = ablauf.run(
        umgebung.plan,
        None,
        root=umgebung.repo,
        einrichten=lambda worktree: None,
        pruefe=lambda worktree, basis_commit, step: [gates.Pruefung(True, "Fake-Prüfung")],
        pruefe_rot=pruefe_rot,
    )

    assert rc != 0
    aufrufe = claude_aufrufe(umgebung.claude_log)
    assert len(aufrufe) == 2
    zweiter = aufrufe[1]
    eingabe = "\n".join([*zweiter["argv"], zweiter.get("stdin", "")])
    assert "ERGEBNIS-EINS" in zweiter["eskalation_md"]
    assert "ERGEBNIS-EINS" in eingabe
    verlauf = umgebung.repo / ".harness" / slug / "eskalationen.md"
    assert verlauf.is_file()
    inhalt = verlauf.read_text(encoding="utf-8")
    assert "ERGEBNIS-EINS" in inhalt
    assert "ERGEBNIS-ZWEI" in inhalt


def test_prompt_geht_ueber_stdin_und_nicht_hinter_allowed_tools(tmp_path, monkeypatch):
    ablauf = lade_ablauf()
    gates = lade_gates()
    slug = "stdin"
    steps = [step_daten("s1-a", dateien=["tools/a.py"], tests=["backend/tests/test_a.py"])]
    umgebung = repo_bauen(
        tmp_path,
        slug,
        steps,
        einfache_konfig(),
        claude_aktionen=[{"art": "abbrechen", "grund": "Ende", "ausgabe": "OK"}],
    )
    fake_umgebung(monkeypatch, umgebung, slug)

    rc = ablauf.run(
        umgebung.plan,
        None,
        root=umgebung.repo,
        einrichten=lambda worktree: None,
        pruefe=lambda worktree, basis_commit, step: [gates.Pruefung(True, "Fake-Prüfung")],
        pruefe_rot=lambda worktree, testdateien: gates.Pruefung(False, "Tests rot", "grün"),
    )

    assert rc != 0
    aufruf = claude_aufrufe(umgebung.claude_log)[0]
    argumente = aufruf["argv"]
    prompt = aufruf["stdin"]
    assert prompt.strip()
    assert "# Eskalation" in prompt
    assert "## Erlaubte Aktionen" in prompt
    assert "s1-a" in prompt
    assert prompt not in argumente
    assert not any(prompt in arg for arg in argumente)
    assert not any("Erlaubte Aktionen" in arg for arg in argumente)
    freigaben = [
        "Bash(python tools/harness/harness.py hinweis:*)",
        "Bash(python tools/harness/harness.py abbrechen:*)",
        "Bash(python tools/harness/harness.py check:*)",
        f"Edit(docs/plaene/{slug}.md)",
    ]
    for freigabe in freigaben:
        assert freigabe in argumente
    letzte = max(argumente.index(f) for f in freigaben)
    for arg in argumente[letzte + 1 :]:
        assert arg != prompt
        assert "# Eskalation" not in arg
        assert "Erlaubte Aktionen" not in arg
