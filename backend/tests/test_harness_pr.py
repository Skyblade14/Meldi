"""Der PR-Schritt der Harness (tools/harness/pr.py).

Die Tests laufen in einem temporären Git-Repository mit einem lokalen Bare-Remote. Statt `gh` und opencode
werden Fake-Programme eingesetzt: `gh` wird über PATH gefunden und protokolliert jeden Aufruf, opencode über
`MELDI_HARNESS_OPENCODE` samt Skript `run` im Repository (wie in test_harness_ablauf.py).
"""

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

FAKE_OPENCODE = '''\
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
LOG = Path(os.environ["FAKE_OPENCODE_LOG"])
with LOG.open("a", encoding="utf-8") as datei:
    datei.write(
        json.dumps(
            {"agent": AGENT, "argv": ARGV, "auftrag": AUFTRAG, "cwd": os.getcwd()},
            ensure_ascii=False,
        )
        + "\\n"
    )
if AGENT == "fixer":
    ziel = Path("tools/gefixt.txt")
    alt = ziel.read_text(encoding="utf-8") if ziel.exists() else ""
    ziel.write_text(alt + f"Runde {time.time_ns()}\\n", encoding="utf-8")
print(json.dumps({"type": "text", "part": {"text": "fertig"}}, ensure_ascii=False), flush=True)
print(
    json.dumps(
        {"type": "step_finish", "part": {"cost": 0.0, "tokens": {"input": 0, "output": 0, "reasoning": 0}}}
    ),
    flush=True,
)
'''

FAKE_GH = '''\
import json
import os
import sys
from pathlib import Path

ARGV = sys.argv[1:]
LOG = Path(os.environ["FAKE_GH_LOG"])
with LOG.open("a", encoding="utf-8") as datei:
    eintrag = {"argv": ARGV, "cwd": os.getcwd()}
    if "pr" in ARGV and "create" in ARGV:
        if "--body" in ARGV:
            eintrag["body"] = ARGV[ARGV.index("--body") + 1]
        else:
            for arg in ARGV:
                if arg.startswith("--body="):
                    eintrag["body"] = arg[len("--body=") :]
        if "--body-file" in ARGV:
            pfad = Path(ARGV[ARGV.index("--body-file") + 1])
            if pfad.is_file():
                eintrag["body"] = pfad.read_text(encoding="utf-8")
    datei.write(json.dumps(eintrag, ensure_ascii=False) + "\\n")

CONFIG = json.loads(Path(os.environ["FAKE_GH_CONFIG"]).read_text(encoding="utf-8"))
STATE = Path(os.environ["FAKE_GH_STATE"])
if STATE.exists():
    daten = json.loads(STATE.read_text(encoding="utf-8"))
else:
    daten = {"checks": 0}
PR_URL = CONFIG.get("pr_url", "https://github.invalid/beispiel/meldi/pull/7")

if "pr" in ARGV and "checks" in ARGV:
    if "--json" in ARGV:
        zustand = (
            "FAILURE"
            if int(daten.get("checks", 0)) < int(CONFIG.get("rot_runden", 0))
            else "SUCCESS"
        )
        print(
            json.dumps(
                [
                    {
                        "name": "Tests (ubuntu-latest)",
                        "state": zustand,
                        "link": "https://github.invalid/beispiel/meldi/actions/runs/4242/job/7",
                    }
                ]
            ),
            flush=True,
        )
        sys.exit(0)
    daten["checks"] = int(daten.get("checks", 0)) + 1
    STATE.write_text(json.dumps(daten), encoding="utf-8")
    if daten["checks"] <= int(CONFIG.get("rot_runden", 0)):
        print("Tests (ubuntu-latest)\\tfail\\tCI rot", flush=True)
        sys.exit(1)
    print("Tests (ubuntu-latest)\\tpass\\tCI grün", flush=True)
    sys.exit(0)

if "run" in ARGV and "list" in ARGV:
    print(json.dumps([{"databaseId": 4242, "conclusion": "failure"}]), flush=True)
    sys.exit(0)

if "run" in ARGV and "view" in ARGV:
    stelle = ARGV.index("view")
    if stelle + 1 >= len(ARGV) or ARGV[stelle + 1].startswith("-"):
        print("run or job ID required when not running interactively", file=sys.stderr, flush=True)
        sys.exit(1)
    zeilen = int(CONFIG.get("log_zeilen", 200))
    for nr in range(1, zeilen + 1):
        ende = " FEHLER-MARKE" if nr == zeilen else ""
        print(f"FAKE-CI-ZEILE-{nr:03d}{ende}", flush=True)
    sys.exit(0)

if "pr" in ARGV and "create" in ARGV:
    print(PR_URL, flush=True)
    sys.exit(0)

if "pr" in ARGV and "view" in ARGV:
    if "--json" in ARGV:
        print(json.dumps({"number": 7, "url": PR_URL, "state": "OPEN"}), flush=True)
    elif "--jq" in ARGV:
        print("7", flush=True)
    else:
        print(PR_URL, flush=True)
    sys.exit(0)

sys.exit(0)
'''

FAKE_CLAUDE = '''\
import json
import os
import subprocess
import sys
from pathlib import Path

CONFIG = json.loads(Path(os.environ["FAKE_GH_CONFIG"]).read_text(encoding="utf-8"))
aktion = CONFIG.get("claude_aktion") or {}
if aktion.get("art") == "hinweis":
    repo = Path(os.environ["FAKE_REPO"])
    slug = os.environ["FAKE_SLUG"]
    erg = subprocess.run(
        [
            sys.executable,
            str(repo / "tools" / "harness" / "harness.py"),
            "hinweis",
            slug,
            aktion.get("step", "s1-a"),
            aktion.get("text", "HINWEIS"),
        ],
        cwd=repo,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    if erg.returncode != 0:
        print(erg.stdout + erg.stderr, file=sys.stderr, flush=True)
        sys.exit(3)
print(aktion.get("ausgabe", "OK"), flush=True)
'''

PLAN_STEPS = [
    {
        "id": "s1-a",
        "welle": 1,
        "titel": "Erster Schritt",
        "auftrag": "Lege A an.",
        "kontext": ["CLAUDE.md"],
        "dateien": ["tools/a.py"],
        "tests": ["backend/tests/test_a.py"],
        "akzeptanz": ["A ist da"],
    },
    {
        "id": "s1-b",
        "welle": 1,
        "titel": "Zweiter Schritt",
        "auftrag": "Lege B an.",
        "kontext": ["CLAUDE.md"],
        "dateien": ["tools/b.py"],
        "tests": ["backend/tests/test_b.py"],
        "akzeptanz": ["B ist da"],
    },
]

PLAN_KOPF = """# Plan: Probeplan

## Ziel

Das Ziel des Probeplans ist ein leerer Testlauf.

## Steps

"""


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


def fake_programm_anlegen(bin_dir: Path, name: str, inhalt: str) -> Path:
    bin_dir.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        skript = bin_dir / f"{name}_fake.py"
        skript.write_text(inhalt, encoding="utf-8")
        wrapper = bin_dir / f"{name}.cmd"
        wrapper.write_text(f'@"{sys.executable}" "{skript}" %*\r\n', encoding="utf-8")
        return wrapper
    wrapper = bin_dir / name
    wrapper.write_text(f"#!{sys.executable}\n" + inhalt, encoding="utf-8")
    os.chmod(wrapper, 0o755)
    return wrapper


def fake_gh_anlegen(bin_dir: Path) -> Path:
    return fake_programm_anlegen(bin_dir, "gh", FAKE_GH)


def repo_bauen(
    tmp_path: Path,
    *,
    rot_runden: int = 0,
    log_zeilen: int = 200,
    claude_aktion: dict | None = None,
):
    repo = tmp_path / "repo"
    repo.mkdir()
    shutil.copytree(
        ROOT / "tools" / "harness",
        repo / "tools" / "harness",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    for name in ("regression.py", "testschutz.py", "leak_check.py"):
        (repo / "tools" / name).write_text("import sys\nsys.exit(0)\n", encoding="utf-8")
    (repo / "run").write_text(FAKE_OPENCODE, encoding="utf-8")
    (repo / "CLAUDE.md").write_text("# Regeln\n", encoding="utf-8")
    (repo / ".gitignore").write_text(".harness/\n", encoding="utf-8")

    (repo / "docs" / "plaene").mkdir(parents=True)
    plan_pfad = repo / "docs" / "plaene" / "probeplan.md"
    plan_pfad.write_text(PLAN_KOPF + plan_markdown(PLAN_STEPS), encoding="utf-8")
    (repo / "docs" / "funktionen.md").write_text(
        "# Was Meldi kann\n\n"
        "## Entwicklung\n\n"
        "- Bestehende Funktion · `test_bestand.py::test_bestand`\n",
        encoding="utf-8",
    )

    (repo / "backend" / "tests" / "ui").mkdir(parents=True)
    (repo / "backend" / "tests" / "conftest.py").write_text("# Basis\n", encoding="utf-8")
    (repo / "backend" / "tests" / "ui" / "conftest.py").write_text(
        "def waechter():\n    pass\n", encoding="utf-8"
    )
    (repo / "backend" / "pyproject.toml").write_text(
        '[tool.pytest.ini_options]\naddopts = \'-m "not ui"\'\n', encoding="utf-8"
    )
    (repo / "frontend").mkdir()
    (repo / "frontend" / "vite.config.ts").write_text("export default {}\n", encoding="utf-8")

    git(repo, "init", "-q")
    git(repo, "config", "user.name", "Test")
    git(repo, "config", "user.email", "test@example.invalid")
    git(repo, "config", "commit.gpgsign", "false")
    git(repo, "symbolic-ref", "HEAD", "refs/heads/main")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "basis")

    remote = tmp_path / "remote.git"
    remote.mkdir()
    git(remote, "init", "--bare", "-q")
    git(repo, "remote", "add", "origin", str(remote))
    git(repo, "push", "-q", "-u", "origin", "main")
    git(repo, "update-ref", "refs/remotes/origin/main", git(repo, "rev-parse", "main").strip())

    git(repo, "checkout", "-q", "-b", "harness/probeplan")
    katalog = (repo / "docs" / "funktionen.md").read_text(encoding="utf-8")
    (repo / "docs" / "funktionen.md").write_text(
        katalog + "- Neue Funktion für die Probe · `test_probe.py::test_probe`\n", encoding="utf-8"
    )
    (repo / "backend" / "tests" / "conftest.py").write_text("# Basis\n# geändert\n", encoding="utf-8")
    (repo / "backend" / "tests" / "ui" / "conftest.py").write_text(
        "def waechter():\n    pass\n\n# Wächter geändert\n", encoding="utf-8"
    )
    (repo / "backend" / "pyproject.toml").write_text(
        '[tool.pytest.ini_options]\naddopts = \'-m "not ui" -q\'\n', encoding="utf-8"
    )
    (repo / "frontend" / "vite.config.ts").write_text(
        "export default {}\n// Vitest-Konfiguration geändert\n", encoding="utf-8"
    )
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "harness: Steps und Testinfrastruktur")

    zustand = repo / ".harness" / "probeplan" / "state.json"
    zustand.parent.mkdir(parents=True)
    zustand.write_text(
        json.dumps(
            {"slug": "probeplan", "branch": "harness/probeplan", "status": "fertig", "steps": {}},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    bin_dir = tmp_path / "bin"
    gh = fake_gh_anlegen(bin_dir)
    claude = fake_programm_anlegen(bin_dir, "claude", FAKE_CLAUDE)
    konfig = tmp_path / "gh_config.json"
    konfig.write_text(
        json.dumps(
            {
                "rot_runden": rot_runden,
                "log_zeilen": log_zeilen,
                "claude_aktion": claude_aktion or {},
            }
        ),
        encoding="utf-8",
    )
    gh_log = tmp_path / "gh.log"
    gh_state = tmp_path / "gh_state.json"
    opencode_log = tmp_path / "opencode.log"

    umgebung = dict(os.environ)
    umgebung["PATH"] = str(bin_dir) + os.pathsep + umgebung.get("PATH", "")
    umgebung["MELDI_HARNESS_GH"] = str(gh)
    umgebung["MELDI_HARNESS_CLAUDE"] = str(claude)
    umgebung["MELDI_HARNESS_OPENCODE"] = sys.executable
    umgebung["GH_TOKEN"] = "testtoken"
    umgebung["FAKE_GH_LOG"] = str(gh_log)
    umgebung["FAKE_GH_CONFIG"] = str(konfig)
    umgebung["FAKE_GH_STATE"] = str(gh_state)
    umgebung["FAKE_OPENCODE_LOG"] = str(opencode_log)
    umgebung["FAKE_REPO"] = str(repo)
    umgebung["FAKE_SLUG"] = "probeplan"
    return repo, remote, plan_pfad, umgebung, gh_log, opencode_log


def pr_ausfuehren(repo: Path, plan_pfad: Path, umgebung: dict) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(repo / "tools" / "harness" / "harness.py"), "pr", str(plan_pfad)],
        cwd=repo,
        env=umgebung,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def log_lesen(pfad: Path) -> list[dict]:
    if not pfad.is_file():
        return []
    return [json.loads(zeile) for zeile in pfad.read_text(encoding="utf-8").splitlines() if zeile.strip()]


def flag_wert(argv: list[str], flag: str) -> str | None:
    if flag in argv and argv.index(flag) + 1 < len(argv):
        return argv[argv.index(flag) + 1]
    for arg in argv:
        if arg.startswith(flag + "="):
            return arg[len(flag) + 1 :]
    return None


def pr_create_eintrag(eintraege: list[dict]) -> dict:
    treffer = [e for e in eintraege if "pr" in e["argv"] and "create" in e["argv"]]
    assert treffer, f"kein gh pr create aufgerufen: {eintraege!r}"
    return treffer[-1]


def test_mit_fake_gh_entsteht_pr_mit_steps_und_testinfrastruktur(tmp_path):
    repo, remote, plan_pfad, umgebung, gh_log, _ = repo_bauen(tmp_path)
    ergebnis = pr_ausfuehren(repo, plan_pfad, umgebung)
    assert ergebnis.returncode == 0, ergebnis.stdout + ergebnis.stderr

    assert "refs/heads/harness/probeplan" in git(remote, "show-ref")

    eintraege = log_lesen(gh_log)
    create = pr_create_eintrag(eintraege)
    argv = create["argv"]
    assert flag_wert(argv, "--base") == "main"
    titel = flag_wert(argv, "--title") or ""
    assert "Probeplan" in titel
    body = create.get("body") or flag_wert(argv, "--body") or ""
    assert body

    assert "Ziel des Probeplans" in body
    for kennung, titel_step in (("s1-a", "Erster Schritt"), ("s1-b", "Zweiter Schritt")):
        assert kennung in body or titel_step in body
    assert "Neue Funktion für die Probe" in body
    assert "docs/plaene/probeplan.md" in body

    assert "backend/tests/conftest.py" in body or "tests/conftest.py" in body
    assert "ui/conftest.py" in body or "waechter" in body or "Wächter" in body
    assert "addopts" in body or "pyproject.toml" in body
    assert "vite.config.ts" in body or "vitest" in body.casefold()


def test_pr_text_geht_als_datei_und_kein_argument_enthaelt_einen_zeilenumbruch(tmp_path):
    # Unter Windows läuft gh über cmd.exe, das Argumente am Zeilenumbruch abschneidet.
    repo, _, plan_pfad, umgebung, gh_log, _ = repo_bauen(tmp_path)
    ergebnis = pr_ausfuehren(repo, plan_pfad, umgebung)
    assert ergebnis.returncode == 0, ergebnis.stdout + ergebnis.stderr

    create = pr_create_eintrag(log_lesen(gh_log))
    argv = create["argv"]
    assert "--body-file" in argv
    assert "--body" not in argv
    assert all("\n" not in arg and "\r" not in arg for arg in argv)
    body = create.get("body") or ""
    assert "Ziel des Probeplans" in body
    assert body.count("\n") > 3


def test_kein_erzeugter_befehl_enthaelt_label_merge_oder_auto(tmp_path):
    repo, _, plan_pfad, umgebung, gh_log, _ = repo_bauen(tmp_path)
    ergebnis = pr_ausfuehren(repo, plan_pfad, umgebung)
    assert ergebnis.returncode == 0, ergebnis.stdout + ergebnis.stderr

    eintraege = log_lesen(gh_log)
    assert eintraege
    verboten = re.compile(r"(?i)(?<![a-z])(label|merge|auto)(?![a-z])")
    for eintrag in eintraege:
        argv = eintrag["argv"]
        ohne_body: list[str] = []
        ueberspringen = False
        for arg in argv:
            if ueberspringen:
                ueberspringen = False
                continue
            if arg == "--body":
                ueberspringen = True
                continue
            if arg.startswith("--body="):
                continue
            ohne_body.append(arg)
        for arg in ohne_body:
            treffer = verboten.search(arg)
            assert treffer is None, f"verbotenes Wort {treffer.group(0)!r} in Befehl {argv!r}"


def test_rote_ci_ruft_fixer_mit_log_auszug_und_fuehrt_zum_gruenen_pr(tmp_path):
    repo, remote, plan_pfad, umgebung, gh_log, opencode_log = repo_bauen(tmp_path, rot_runden=1)
    ergebnis = pr_ausfuehren(repo, plan_pfad, umgebung)
    assert ergebnis.returncode == 0, ergebnis.stdout + ergebnis.stderr

    fixer = [e for e in log_lesen(opencode_log) if e.get("agent") == "fixer"]
    assert len(fixer) == 1
    auftrag = fixer[0]["auftrag"]
    assert "FAKE-CI-ZEILE-200" in auftrag
    assert "FEHLER-MARKE" in auftrag
    assert "FAKE-CI-ZEILE-001" not in auftrag
    kopien = re.findall(r"FAKE-CI-ZEILE-\d+", auftrag)
    assert 1 <= len(kopien) <= 150

    eintraege = log_lesen(gh_log)
    checks = [e for e in eintraege if "pr" in e["argv"] and "checks" in e["argv"]]
    assert len(checks) >= 2
    views = [e for e in eintraege if "run" in e["argv"] and "view" in e["argv"]]
    assert views
    assert "4242" in views[0]["argv"]
    assert "Runde" in git(remote, "show", "refs/heads/harness/probeplan:tools/gefixt.txt")


def test_nach_drei_roten_runden_wird_eskaliert(tmp_path):
    repo, _, plan_pfad, umgebung, gh_log, opencode_log = repo_bauen(tmp_path, rot_runden=100)
    ergebnis = pr_ausfuehren(repo, plan_pfad, umgebung)
    assert ergebnis.returncode == 10, ergebnis.stdout + ergebnis.stderr

    fixer = [e for e in log_lesen(opencode_log) if e.get("agent") == "fixer"]
    assert len(fixer) == 3
    for aufruf in fixer:
        assert "FAKE-CI-ZEILE-200" in aufruf["auftrag"]
    checks = [e for e in log_lesen(gh_log) if "pr" in e["argv"] and "checks" in e["argv"]]
    assert len(checks) >= 3

    eskalation = repo / ".harness" / "probeplan" / "eskalation.md"
    assert eskalation.is_file()
    text = eskalation.read_text(encoding="utf-8")
    assert "CI" in text or "FAKE-CI-ZEILE-" in text


def test_hinweis_nach_drei_roten_runden_endet_nicht_erfolgreich(tmp_path):
    repo, _, plan_pfad, umgebung, gh_log, opencode_log = repo_bauen(
        tmp_path,
        rot_runden=100,
        claude_aktion={
            "art": "hinweis",
            "step": "s1-a",
            "text": "CI-HINWEIS-Q",
        },
    )
    ergebnis = pr_ausfuehren(repo, plan_pfad, umgebung)
    assert ergebnis.returncode == 10, ergebnis.stdout + ergebnis.stderr

    zustand = json.loads(
        (repo / ".harness" / "probeplan" / "state.json").read_text(encoding="utf-8")
    )
    assert zustand.get("hinweise", {}).get("s1-a") == "CI-HINWEIS-Q"
    assert (repo / ".harness" / "probeplan" / "eskalation.md").is_file()


def test_harness_cli_kennt_pr_unterbefehl():
    skript = ROOT / "tools" / "harness" / "harness.py"
    ergebnis = subprocess.run(
        [sys.executable, str(skript), "pr", "--help"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert ergebnis.returncode == 0, ergebnis.stdout + ergebnis.stderr
    assert "--help" in ergebnis.stdout or "usage" in ergebnis.stdout.lower()


FAKE_GH_NACH_DEM_WARTEN = '''\
import json
import os
import sys
from pathlib import Path

ARGV = sys.argv[1:]
LOG = Path(os.environ["FAKE_GH_LOG"])
with LOG.open("a", encoding="utf-8") as datei:
    datei.write(json.dumps({"argv": ARGV, "cwd": os.getcwd()}, ensure_ascii=False) + "\\n")

STATE = Path(os.environ["FAKE_GH_STATE"])
daten = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {"watch": 0}


def speichere():
    STATE.write_text(json.dumps(daten), encoding="utf-8")


if "pr" in ARGV and "checks" in ARGV:
    if "--json" in ARGV:
        if int(daten.get("watch", 0)) == 0:
            print(
                json.dumps(
                    [
                        {
                            "name": "Tests (ubuntu-latest)",
                            "state": "PENDING",
                            "link": "https://github.invalid/beispiel/meldi/actions/runs/1111/job/1",
                        }
                    ]
                ),
                flush=True,
            )
        else:
            print(
                json.dumps(
                    [
                        {
                            "name": "Tests (ubuntu-latest)",
                            "state": "SUCCESS",
                            "link": "https://github.invalid/beispiel/meldi/actions/runs/3333/job/3",
                        },
                        {
                            "name": "Tests (windows-latest)",
                            "state": "FAILURE",
                            "link": "https://github.invalid/beispiel/meldi/actions/runs/2222/job/2",
                        },
                    ]
                ),
                flush=True,
            )
        sys.exit(0)
    daten["watch"] = int(daten.get("watch", 0)) + 1
    speichere()
    if daten["watch"] == 1:
        print("Tests (windows-latest)\\tfail\\tCI rot", flush=True)
        sys.exit(1)
    print("Tests (ubuntu-latest)\\tpass\\tCI grün", flush=True)
    sys.exit(0)

if "run" in ARGV and "list" in ARGV:
    print(json.dumps([{"databaseId": 9999, "conclusion": "success"}]), flush=True)
    sys.exit(0)

if "run" in ARGV and "view" in ARGV:
    for nr in range(1, 5):
        print(f"FAKE-CI-ZEILE-{nr:03d}", flush=True)
    sys.exit(0)

if "pr" in ARGV and "create" in ARGV:
    print("https://github.invalid/beispiel/meldi/pull/7", flush=True)
    sys.exit(0)

sys.exit(0)
'''


def test_run_id_stammt_aus_den_checks_nach_dem_warten(tmp_path):
    repo, _, plan_pfad, umgebung, gh_log, opencode_log = repo_bauen(tmp_path)
    bin_dir = tmp_path / "bin_nach_dem_warten"
    gh = fake_programm_anlegen(bin_dir, "gh", FAKE_GH_NACH_DEM_WARTEN)
    umgebung["MELDI_HARNESS_GH"] = str(gh)
    umgebung["PATH"] = str(bin_dir) + os.pathsep + umgebung.get("PATH", "")

    ergebnis = pr_ausfuehren(repo, plan_pfad, umgebung)
    assert ergebnis.returncode == 0, ergebnis.stdout + ergebnis.stderr

    eintraege = log_lesen(gh_log)
    views = [e for e in eintraege if "run" in e["argv"] and "view" in e["argv"]]
    assert views
    assert "2222" in views[0]["argv"]
    assert "1111" not in views[0]["argv"]
    fixer = [e for e in log_lesen(opencode_log) if e.get("agent") == "fixer"]
    assert len(fixer) == 1
