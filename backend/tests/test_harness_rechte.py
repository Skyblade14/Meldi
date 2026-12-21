"""Rechte der opencode-Agents in der Harness (opencode.json, .opencode/agents, Reviewer).

Die Agents laufen mit `--auto`. Was hier nicht verboten ist, dürfen sie also. Die Regeln werden wie bei opencode
ausgewertet: `*` passt auf alles (auch `/`), die letzte passende Regel gewinnt, ohne Treffer wird gefragt.
"""

import json
import re
from fnmatch import fnmatchcase
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CONFIG = json.loads((ROOT / "opencode.json").read_text(encoding="utf-8"))
AGENTS = ROOT / ".opencode" / "agents"


def entscheide(regeln: list[dict], action: str, resource: str) -> str:
    ergebnis = "ask"
    for regel in regeln:
        muster = regel["resource"]
        # Wie bei opencode passt "befehl *" auch auf den Befehl ohne Argumente.
        passt = fnmatchcase(resource, muster) or (muster.endswith(" *") and resource == muster[:-2])
        if fnmatchcase(action, regel["action"]) and passt:
            ergebnis = regel["effect"]
    return ergebnis


def recht(action: str, resource: str) -> str:
    return entscheide(CONFIG["permissions"], action, resource)


@pytest.mark.parametrize(
    "befehl",
    [
        "git push origin harness/x",
        "git commit -m x",
        "git reset --hard",
        "git checkout main",
        "gh pr merge 1",
        "gh pr edit 1 --add-label tests-entfernt-ok",
        "curl -s http://localhost:1",
        "wget http://localhost:1",
        "pip install requests",
        "npm install left-pad",
        "uv add requests",
        "rm -rf backend",
        "MELDI_TESTS_ENTFERNEN_OK=1 python tools/regression.py schnell",
    ],
)
def test_gefaehrliche_befehle_sind_verboten(befehl):
    assert recht("shell", befehl) == "deny"


@pytest.mark.parametrize(
    "befehl",
    ["uv run pytest -q tests/test_api.py", "npm test", "npm run typecheck", "python tools/regression.py schnell", "cd backend"],
)
def test_testbefehle_sind_erlaubt(befehl):
    assert recht("shell", befehl) == "allow"


def test_alles_ohne_regel_ist_verboten():
    assert CONFIG["permissions"][0] == {"action": "*", "resource": "*", "effect": "deny"}
    for action in ("webfetch", "websearch", "skill", "subagent", "question", "unbekannt"):
        assert recht(action, "irgendwas") == "deny"


def test_zugriff_ausserhalb_des_worktrees_ist_verboten():
    assert recht("external_directory", "/home/x/geheim.txt") == "deny"


@pytest.mark.parametrize(
    "pfad", [".env", "backend/.env", ".leak-begriffe.local", "zertifikat.json", "data/meldi.db", "x/data/einsatz/a.wav"]
)
def test_sensible_dateien_sind_nicht_lesbar(pfad):
    assert recht("read", pfad) == "deny"


@pytest.mark.parametrize(
    "pfad",
    [
        "opencode.json",
        ".opencode/agents/tester.md",
        ".claude/agents/reviewer.md",
        ".git/config",
        ".github/workflows/tests.yml",
        "tools/testschutz.py",
        "tools/mutation_schwellen.json",
        "tools/regression.py",
        "tools/leak_check.py",
    ],
)
def test_eigene_regeln_und_schutz_sind_nicht_aenderbar(pfad):
    assert recht("edit", pfad) == "deny"


def test_code_und_tests_sind_aenderbar():
    assert recht("edit", "backend/app/services/zugang_service.py") == "allow"
    assert recht("edit", "backend/tests/test_api.py") == "allow"


def test_nur_deepseek_ist_als_anbieter_erlaubt():
    policies = CONFIG["policies"]
    assert entscheide(policies, "provider.use", "deepseek") == "allow"
    for anbieter in ("opencode", "openrouter", "anthropic", "openai"):
        assert entscheide(policies, "provider.use", anbieter) == "deny"


def test_kein_kostenloses_modell_ist_eingetragen():
    dateien = [ROOT / "opencode.json", *AGENTS.glob("*.md")]
    for datei in dateien:
        assert not re.search(r"(?<![.\w])opencode/", datei.read_text(encoding="utf-8")), datei.name


@pytest.mark.parametrize("name", ["tester", "implementierer", "fixer"])
def test_agents_existieren_und_verbieten_commits(name):
    text = (AGENTS / f"{name}.md").read_text(encoding="utf-8")
    kopf = text.split("---")[1]
    assert re.search(r"^model: deepseek/", kopf, re.M)
    assert "Keine Commits" in text


def test_implementierer_darf_tests_nicht_aendern():
    assert "Ändere nie Tests" in (AGENTS / "implementierer.md").read_text(encoding="utf-8")


def test_reviewer_ist_opus_und_liefert_befunde_als_json():
    text = (ROOT / ".claude" / "agents" / "reviewer.md").read_text(encoding="utf-8")
    kopf = text.split("---")[1]
    assert re.search(r"^model: opus$", kopf, re.M)
    schema = re.search(r"```json\n(.*?)```", text, re.S).group(1)
    for feld in ("befunde", "datei", "zeile", "schwere", "text", "vorschlag"):
        assert f'"{feld}"' in schema


def test_zustand_der_harness_ist_gitignored():
    zeilen = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert ".harness/" in zeilen
