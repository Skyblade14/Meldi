"""Review der Harness: Reviewer, Fixer, Nachreview und Eskalation (tools/harness/review.py).

Die Tests laufen in einem temporären Git-Repository mit Branch harness/<slug> und dem Worktree,
den der Lauf anlegt. Fake-claude (MELDI_HARNESS_CLAUDE) liefert je Aufruf konfigurierte Befunde,
Fake-opencode (MELDI_HARNESS_OPENCODE) spielt den Fixer. Die Prüfungen (testschutz, leak,
regression) sind harmlose Skripte, die ihre Aufrufe protokollieren.
"""

import json
import os
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

FAKE_CLAUDE = '''
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ARGV = sys.argv[1:]


def wert(flag):
    if flag in ARGV:
        return ARGV[ARGV.index(flag) + 1]
    return ""


def naechste(pfad):
    try:
        n = int(pfad.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        n = 0
    pfad.write_text(str(n + 1), encoding="utf-8")
    return n


LOG_DIR = Path(os.environ["FAKE_CLAUDE_LOG"])
LOG_DIR.mkdir(parents=True, exist_ok=True)
nummer = naechste(LOG_DIR / "alle.txt")
ist_reviewer = wert("--agent") == "reviewer"
roh_stdin = ""
if not sys.stdin.isatty():
    try:
        roh_stdin = sys.stdin.read()
    except OSError:
        roh_stdin = ""

reviewer_nummer = naechste(LOG_DIR / "reviewer.txt") if ist_reviewer else None
aufruf = {
    "nummer": nummer,
    "reviewer_nummer": reviewer_nummer,
    "argv": ARGV,
    "stdin": roh_stdin,
    "cwd": os.getcwd(),
    "zeit": time.time_ns(),
}
(LOG_DIR / f"{nummer:04d}.json").write_text(json.dumps(aufruf, ensure_ascii=False), encoding="utf-8")

if ist_reviewer:
    config = json.loads(Path(os.environ["FAKE_CLAUDE_CONFIG"]).read_text(encoding="utf-8"))
    antworten = config.get("antworten") or [{"befunde": []}]
    obj = antworten[min(reviewer_nummer, len(antworten) - 1)]
    ausgabe = {
        "type": "result",
        "subtype": "success",
        "is_error": False,
        "result": json.dumps(obj, ensure_ascii=False),
        "structured_output": obj,
    }
else:
    config = json.loads(Path(os.environ["FAKE_CLAUDE_CONFIG"]).read_text(encoding="utf-8"))
    aktion = config.get("eskalation") or {}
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
    ausgabe = {
        "type": "result",
        "subtype": "success",
        "is_error": False,
        "result": aktion.get("ausgabe", "keine Aktion"),
        "structured_output": {},
    }
print(json.dumps(ausgabe, ensure_ascii=False), flush=True)
'''

FAKE_OPENCODE = '''
import json
import os
import sys
from pathlib import Path

ARGV = sys.argv[1:]


def wert(flag):
    if flag in ARGV:
        return ARGV[ARGV.index(flag) + 1]
    return ""


def naechste(pfad):
    try:
        n = int(pfad.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        n = 0
    pfad.write_text(str(n + 1), encoding="utf-8")
    return n


AGENT = wert("--agent")
# Wie opencode run: Die Nachricht kommt über stdin.
AUFTRAG = sys.stdin.read()
LOG_DIR = Path(os.environ["FAKE_OPENCODE_LOG"])
LOG_DIR.mkdir(parents=True, exist_ok=True)
nummer = naechste(LOG_DIR / "zaehler.txt")
aufruf = {
    "nummer": nummer,
    "agent": AGENT,
    "auftrag": AUFTRAG,
    "argv": ARGV,
    "stdin": AUFTRAG,
    "cwd": os.getcwd(),
}
(LOG_DIR / f"{nummer:04d}.json").write_text(json.dumps(aufruf, ensure_ascii=False), encoding="utf-8")

config_pfad = os.environ.get("FAKE_OPENCODE_CONFIG")
config = json.loads(Path(config_pfad).read_text(encoding="utf-8")) if config_pfad else {}
eintrag = config.get(AGENT, {})
if AGENT == "fixer":
    for pfad, text in eintrag.get("anhaengen", {}).items():
        ziel = Path.cwd() / pfad
        ziel.parent.mkdir(parents=True, exist_ok=True)
        with ziel.open("a", encoding="utf-8") as datei:
            datei.write(text)

print(json.dumps({"type": "text", "part": {"text": "fertig"}}, ensure_ascii=False), flush=True)
print(
    json.dumps(
        {"type": "step_finish", "part": {"cost": 0.0, "tokens": {"input": 0, "output": 0, "reasoning": 0}}}
    ),
    flush=True,
)
'''

PLAN_MARKDOWN = """# Testplan

Ein Plan für das Review.

```step
id = "s1-a"
welle = 1
titel = "Quelle anlegen"
auftrag = "Lege tools/quelle.py an."
kontext = ["tools/quelle.py"]
dateien = ["tools/quelle.py"]
tests = ["backend/tests/test_quelle.py"]
akzeptanz = ["tools/quelle.py existiert"]
```
"""


def werkzeug_skript(name: str) -> str:
    return (
        "import json, os, sys\n"
        "with open(os.environ['FAKE_CHECKS_LOG'], 'a', encoding='utf-8') as datei:\n"
        f"    datei.write(json.dumps({{'werkzeug': {name!r}, 'argv': sys.argv[1:]}}, ensure_ascii=False) + '\\n')\n"
        "sys.exit(0)\n"
    )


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


def fake_programm(tmp_path: Path, name: str, inhalt: str) -> Path:
    inhalt = textwrap.dedent(inhalt).lstrip("\n")
    if os.name == "nt":
        skript = tmp_path / f"{name}.py"
        skript.write_text(inhalt, encoding="utf-8")
        launcher = tmp_path / f"{name}.cmd"
        launcher.write_text(f'@"{sys.executable}" "{skript}" %*\r\n', encoding="utf-8")
        return launcher
    launcher = tmp_path / name
    launcher.write_text(f"#!{sys.executable}\n{inhalt}", encoding="utf-8")
    launcher.chmod(0o755)
    return launcher


def repo_bauen(
    tmp_path: Path,
    slug: str,
    *,
    claude_antworten: list[dict] | None = None,
    claude_eskalation: dict | None = None,
    opencode_config: dict | None = None,
) -> dict:
    repo = tmp_path / "repo"
    repo.mkdir()
    shutil.copytree(
        ROOT / "tools" / "harness",
        repo / "tools" / "harness",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    # Die echten Prüfungen brauchen Backend, Node usw. Hier genügen harmlose Skripte, die protokollieren.
    for name in ("testschutz", "leak_check", "regression"):
        (repo / "tools" / f"{name}.py").write_text(werkzeug_skript(name), encoding="utf-8")
    (repo / "docs" / "plaene").mkdir(parents=True)
    plan_pfad = repo / "docs" / "plaene" / f"{slug}.md"
    plan_pfad.write_text(PLAN_MARKDOWN, encoding="utf-8")
    (repo / ".gitignore").write_text(".harness/\n", encoding="utf-8")
    git(repo, "init", "-q")
    git(repo, "symbolic-ref", "HEAD", "refs/heads/main")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "basis")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")

    zweig = f"harness/{slug}"
    git(repo, "checkout", "-q", "-b", zweig)
    quelle = "QUELLCODE-ORIGINAL\n" + "".join(f"fueller_{i} = {i}\n" for i in range(1, 20))
    (repo / "tools" / "quelle.py").write_text(quelle, encoding="utf-8")
    git(repo, "add", "tools/quelle.py")
    git(repo, "commit", "-q", "-m", "umsetzung")
    git(repo, "checkout", "-q", "main")

    # Zustand und Worktree wie nach harness.py run.
    harness_ordner = repo / ".harness" / slug
    harness_ordner.mkdir(parents=True, exist_ok=True)
    zustand = {
        "slug": slug,
        "branch": zweig,
        "status": "fertig",
        "steps": {},
        "wellen": {},
        "hinweise": {},
    }
    (harness_ordner / "state.json").write_text(
        json.dumps(zustand, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    worktree = repo / ".harness" / "wt" / slug / "_lauf"
    worktree.parent.mkdir(parents=True, exist_ok=True)
    git(repo, "worktree", "add", str(worktree), zweig)

    konfig_claude = tmp_path / "claude_config.json"
    konfig_claude.write_text(
        json.dumps(
            {
                "antworten": claude_antworten or [{"befunde": []}],
                "eskalation": claude_eskalation or {},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    konfig_opencode = tmp_path / "opencode_config.json"
    konfig_opencode.write_text(
        json.dumps(opencode_config or {}, ensure_ascii=False), encoding="utf-8"
    )
    claude_log = tmp_path / "claude_log"
    claude_log.mkdir()
    opencode_log = tmp_path / "opencode_log"
    opencode_log.mkdir()
    checks_log = tmp_path / "checks.log"
    claude_prog = fake_programm(tmp_path, "fake_claude", FAKE_CLAUDE)
    opencode_prog = fake_programm(tmp_path, "fake_opencode", FAKE_OPENCODE)
    return {
        "repo": repo,
        "plan": plan_pfad,
        "worktree": worktree,
        "slug": slug,
        "claude_config": konfig_claude,
        "claude_log": claude_log,
        "claude_prog": claude_prog,
        "opencode_config": konfig_opencode,
        "opencode_log": opencode_log,
        "opencode_prog": opencode_prog,
        "checks_log": checks_log,
    }


def starte_review(monkeypatch, umgebung: dict) -> subprocess.CompletedProcess:
    monkeypatch.setenv("MELDI_HARNESS_CLAUDE", str(umgebung["claude_prog"]))
    monkeypatch.setenv("FAKE_CLAUDE_CONFIG", str(umgebung["claude_config"]))
    monkeypatch.setenv("FAKE_CLAUDE_LOG", str(umgebung["claude_log"]))
    monkeypatch.setenv("FAKE_REPO", str(umgebung["repo"]))
    monkeypatch.setenv("FAKE_SLUG", str(umgebung["slug"]))
    monkeypatch.setenv("MELDI_HARNESS_OPENCODE", str(umgebung["opencode_prog"]))
    monkeypatch.setenv("FAKE_OPENCODE_CONFIG", str(umgebung["opencode_config"]))
    monkeypatch.setenv("FAKE_OPENCODE_LOG", str(umgebung["opencode_log"]))
    monkeypatch.setenv("FAKE_CHECKS_LOG", str(umgebung["checks_log"]))
    cli = umgebung["repo"] / "tools" / "harness" / "harness.py"
    return subprocess.run(
        [sys.executable, str(cli), "review", str(umgebung["plan"])],
        cwd=umgebung["repo"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        stdin=subprocess.DEVNULL,
    )


def log_aufrufe(ordner: Path, *, agent: str | None = None) -> list[dict]:
    ergebnisse = []
    for pfad in ordner.glob("*.json"):
        daten = json.loads(pfad.read_text(encoding="utf-8"))
        if agent is not None and daten.get("agent") != agent:
            continue
        ergebnisse.append(daten)
    ergebnisse.sort(key=lambda d: d.get("nummer", d.get("zeit", 0)))
    return ergebnisse


def aufruf_text(aufruf: dict) -> str:
    return "\n".join(str(t) for t in aufruf.get("argv", [])) + "\n" + str(aufruf.get("stdin", ""))


def checks_aufrufe(pfad: Path) -> list[dict]:
    if not pfad.is_file():
        return []
    return [json.loads(zeile) for zeile in pfad.read_text(encoding="utf-8").splitlines() if zeile.strip()]


def wert_nach(argumente: list[str], flag: str) -> str:
    return argumente[argumente.index(flag) + 1]


def test_mit_fake_claude_ohne_befunde_endet_review_ohne_fixer(tmp_path, monkeypatch):
    umgebung = repo_bauen(tmp_path, "ohnebefund", claude_antworten=[{"befunde": []}])

    ergebnis = starte_review(monkeypatch, umgebung)

    assert ergebnis.returncode == 0, ergebnis.stdout + ergebnis.stderr
    claude_aufrufe = log_aufrufe(umgebung["claude_log"])
    assert len(claude_aufrufe) == 1
    argv = claude_aufrufe[0]["argv"]
    assert "-p" in argv
    assert wert_nach(argv, "--agent") == "reviewer"
    assert wert_nach(argv, "--model") == "opus"
    assert wert_nach(argv, "--output-format") == "json"
    assert "--json-schema" in argv
    assert not log_aufrufe(umgebung["opencode_log"], agent="fixer")

    review_datei = umgebung["repo"] / ".harness" / "ohnebefund" / "review.json"
    assert review_datei.is_file()
    assert isinstance(json.loads(review_datei.read_text(encoding="utf-8")), (dict, list))


def test_befunde_hoch_und_mittel_erreichen_fixer_niedrig_nicht(tmp_path, monkeypatch):
    befunde = {
        "befunde": [
            {
                "datei": "tools/quelle.py",
                "zeile": 1,
                "schwere": "hoch",
                "text": "HOCH-BEFUND-Q7",
                "vorschlag": "sofort beheben",
            },
            {
                "datei": "tools/quelle.py",
                "zeile": 2,
                "schwere": "mittel",
                "text": "MITTEL-BEFUND-Q8",
                "vorschlag": "beheben",
            },
            {
                "datei": "tools/quelle.py",
                "zeile": 3,
                "schwere": "niedrig",
                "text": "NIEDRIG-BEFUND-Q9",
                "vorschlag": "optional",
            },
        ]
    }
    umgebung = repo_bauen(
        tmp_path,
        "befunde",
        claude_antworten=[befunde, {"befunde": []}],
        opencode_config={"fixer": {"anhaengen": {"tools/quelle.py": "\nKORREKTUR-Q7\n"}}},
    )

    ergebnis = starte_review(monkeypatch, umgebung)

    assert ergebnis.returncode == 0, ergebnis.stdout + ergebnis.stderr
    fixer = log_aufrufe(umgebung["opencode_log"], agent="fixer")
    assert len(fixer) == 1
    auftrag = aufruf_text(fixer[0])
    assert "HOCH-BEFUND-Q7" in auftrag
    assert "MITTEL-BEFUND-Q8" in auftrag
    assert "NIEDRIG-BEFUND-Q9" not in auftrag

    review_text = (umgebung["repo"] / ".harness" / "befunde" / "review.json").read_text(encoding="utf-8")
    assert "HOCH-BEFUND-Q7" in review_text

    checks = checks_aufrufe(umgebung["checks_log"])
    assert any(eintrag["werkzeug"] == "testschutz" for eintrag in checks)
    assert any(eintrag["werkzeug"] == "leak_check" for eintrag in checks)
    assert any(
        eintrag["werkzeug"] == "regression" and "voll" in eintrag["argv"] for eintrag in checks
    )


def test_zweite_runde_bekommt_nur_den_korrektur_diff(tmp_path, monkeypatch):
    befunde = {
        "befunde": [
            {
                "datei": "tools/quelle.py",
                "zeile": 1,
                "schwere": "hoch",
                "text": "HOCH-DIFF-Q1",
                "vorschlag": "korrigieren",
            }
        ]
    }
    umgebung = repo_bauen(
        tmp_path,
        "diffprobe",
        claude_antworten=[befunde, {"befunde": []}],
        opencode_config={"fixer": {"anhaengen": {"tools/quelle.py": "\nKORREKTUR-MARKE-XY\n"}}},
    )

    ergebnis = starte_review(monkeypatch, umgebung)

    assert ergebnis.returncode == 0, ergebnis.stdout + ergebnis.stderr
    claude_aufrufe = log_aufrufe(umgebung["claude_log"])
    assert len(claude_aufrufe) >= 2
    erste = aufruf_text(claude_aufrufe[0])
    zweite = aufruf_text(claude_aufrufe[1])
    assert "QUELLCODE-ORIGINAL" in erste
    assert "KORREKTUR-MARKE-XY" in zweite
    assert "QUELLCODE-ORIGINAL" not in zweite


def test_nachreview_bekommt_offene_befunde_der_vorrunde_statt_des_plans(tmp_path, monkeypatch):
    befunde = {
        "befunde": [
            {
                "datei": "tools/quelle.py",
                "zeile": 1,
                "schwere": "hoch",
                "text": "HOCH-NACHREVIEW-N1",
                "vorschlag": "korrigieren",
            },
            {
                "datei": "tools/quelle.py",
                "zeile": 2,
                "schwere": "niedrig",
                "text": "NIEDRIG-NACHREVIEW-N2",
                "vorschlag": "optional",
            },
        ]
    }
    umgebung = repo_bauen(
        tmp_path,
        "nachreview",
        claude_antworten=[befunde, {"befunde": []}],
        opencode_config={"fixer": {"anhaengen": {"tools/quelle.py": "\nKORREKTUR-N3\n"}}},
    )

    ergebnis = starte_review(monkeypatch, umgebung)

    assert ergebnis.returncode == 0, ergebnis.stdout + ergebnis.stderr
    claude_aufrufe = log_aufrufe(umgebung["claude_log"])
    assert len(claude_aufrufe) == 2
    erste = aufruf_text(claude_aufrufe[0])
    zweite = aufruf_text(claude_aufrufe[1])
    assert "Lege tools/quelle.py an." in erste
    assert "Lege tools/quelle.py an." not in zweite
    assert "Ein Plan für das Review." not in zweite
    assert "HOCH-NACHREVIEW-N1" in zweite
    assert "NIEDRIG-NACHREVIEW-N2" not in zweite
    assert "KORREKTUR-N3" in zweite


def test_nach_zwei_runden_mit_offenen_befunden_wird_eskaliert(tmp_path, monkeypatch):
    offen = {
        "befunde": [
            {
                "datei": "tools/quelle.py",
                "zeile": 1,
                "schwere": "hoch",
                "text": "OFFENER-BEFUND-Z",
                "vorschlag": "korrigieren",
            }
        ]
    }
    umgebung = repo_bauen(
        tmp_path,
        "eskalprobe",
        claude_antworten=[offen] * 5,
        opencode_config={"fixer": {"anhaengen": {"tools/quelle.py": "\nWEITERE-KORREKTUR\n"}}},
    )

    ergebnis = starte_review(monkeypatch, umgebung)

    assert ergebnis.returncode == 10, ergebnis.stdout + ergebnis.stderr
    eskalation = umgebung["repo"] / ".harness" / "eskalprobe" / "eskalation.md"
    assert eskalation.is_file()
    assert eskalation.read_text(encoding="utf-8").strip()
    assert len(log_aufrufe(umgebung["claude_log"])) >= 2
    assert (umgebung["repo"] / ".harness" / "eskalprobe" / "review.json").is_file()


def test_hinweis_der_eskalation_beendet_review_mit_exit_10(tmp_path, monkeypatch):
    offen = {
        "befunde": [
            {
                "datei": "tools/quelle.py",
                "zeile": 1,
                "schwere": "hoch",
                "text": "OFFENER-BEFUND-H",
                "vorschlag": "korrigieren",
            }
        ]
    }
    umgebung = repo_bauen(
        tmp_path,
        "hinweiseskal",
        claude_antworten=[offen] * 5,
        claude_eskalation={"art": "hinweis", "step": "s1-a", "text": "HINWEIS-REVIEW"},
        opencode_config={"fixer": {"anhaengen": {"tools/quelle.py": "\nKORREKTUR-H\n"}}},
    )

    ergebnis = starte_review(monkeypatch, umgebung)

    assert ergebnis.returncode == 10, ergebnis.stdout + ergebnis.stderr
    zustand = json.loads(
        (umgebung["repo"] / ".harness" / "hinweiseskal" / "state.json").read_text(encoding="utf-8")
    )
    assert zustand.get("hinweise", {}).get("s1-a") == "HINWEIS-REVIEW"
    assert (umgebung["repo"] / ".harness" / "hinweiseskal" / "eskalation.md").is_file()
