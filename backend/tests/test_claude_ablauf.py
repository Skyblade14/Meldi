"""Skills und Agents für den Ablauf /planen und /umsetzen passen zusammen (docs/entwicklung.md)."""

import re
from pathlib import Path

import pytest

CLAUDE = Path(__file__).resolve().parents[2] / ".claude"


def lies(pfad: str) -> tuple[dict[str, str], str]:
    """Kopf (flache Schlüssel) und Text einer Skill- oder Agent-Datei."""
    _, kopf, text = (CLAUDE / pfad).read_text(encoding="utf-8").split("---\n", 2)
    felder = dict(zeile.split(": ", 1) for zeile in kopf.splitlines() if zeile.strip())
    return felder, text


@pytest.mark.parametrize("skill", ["planen", "umsetzen"])
def test_skills_starten_nur_auf_aufruf(skill):
    kopf, _ = lies(f"skills/{skill}/SKILL.md")
    assert kopf["name"] == skill
    assert kopf["disable-model-invocation"] == "true"


def test_umsetzen_nennt_nur_vorhandene_agents():
    _, text = lies("skills/umsetzen/SKILL.md")
    genannt = set(re.findall(r"Subagent `([\w-]+)`", text))
    assert genannt == {"tester", "reviewer"}
    for name in genannt:
        assert lies(f"agents/{name}.md")[0]["name"] == name


@pytest.mark.parametrize(("agent", "modell"), [("tester", "sonnet"), ("reviewer", "opus")])
def test_agents_haben_festes_modell_und_effort(agent, modell):
    # Ohne Angabe gälte die persönliche Einstellung des Nutzers (/effort, /model).
    kopf, _ = lies(f"agents/{agent}.md")
    assert kopf["model"] == modell
    assert kopf["effort"] == "high"


def test_tester_committet_nicht_und_schwaecht_keine_tests():
    _, text = lies("agents/tester.md")
    assert "Keine Commits" in text
    assert "Bestehende Tests bleiben, wie sie sind" in text


def test_reviewer_hat_keine_schreibwerkzeuge():
    werkzeuge = {w.strip() for w in lies("agents/reviewer.md")[0]["tools"].split(",")}
    assert werkzeuge.isdisjoint({"Edit", "Write", "NotebookEdit"})
