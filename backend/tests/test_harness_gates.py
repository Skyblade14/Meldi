"""Prüfungen eines Harness-Steps (tools/harness/gates.py)."""

import importlib.util
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

PY_VORHER = '''
import pytest

def test_a():
    assert 1
    assert 2

def test_b():
    with pytest.raises(ValueError):
        int("x")
'''

TS_VORHER = """
describe("x", () => {
  it("rechnet", () => {
    expect(1).toBe(1)
  })
})
"""


def lade_gates():
    pfad = ROOT / "tools" / "harness" / "gates.py"
    spec = importlib.util.spec_from_file_location("harness_gates", pfad)
    modul = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modul)
    return modul


@pytest.fixture
def gates():
    return lade_gates()


def git(ordner: Path, *argumente: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *argumente],
        cwd=ordner, check=True, capture_output=True, text=True,
    ).stdout


def repo_anlegen(ordner: Path, dateien: dict[str, str]) -> str:
    for pfad, inhalt in dateien.items():
        datei = ordner / pfad
        datei.parent.mkdir(parents=True, exist_ok=True)
        datei.write_text(inhalt, encoding="utf-8")
    git(ordner, "init", "-q")
    git(ordner, "add", ".")
    git(ordner, "commit", "-q", "-m", "basis")
    return git(ordner, "rev-parse", "HEAD").strip()


@pytest.fixture
def test_repo(tmp_path):
    basis = repo_anlegen(
        tmp_path,
        {
            "backend/tests/test_x.py": PY_VORHER,
            "frontend/src/x.test.ts": TS_VORHER,
        },
    )
    (tmp_path / "tools").mkdir(exist_ok=True)
    shutil.copy2(ROOT / "tools" / "testschutz.py", tmp_path / "tools" / "testschutz.py")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-q", "-m", "werkzeuge")
    return tmp_path, basis


def aendern(repo: Path, datei: str, alt: str, neu: str) -> None:
    pfad = repo / datei
    pfad.write_text(pfad.read_text(encoding="utf-8").replace(alt, neu), encoding="utf-8")


def ip(*teile: int) -> str:
    return ".".join(map(str, teile))


def test_geaendert_nennt_geaenderte_neue_und_geloeschte_pfade(gates, tmp_path):
    basis = repo_anlegen(tmp_path, {"aendern.txt": "alt\n", "weg.txt": "x\n", "behalten.txt": "b\n"})
    (tmp_path / "aendern.txt").write_text("neu\n", encoding="utf-8")
    (tmp_path / "weg.txt").unlink()
    (tmp_path / "neu.txt").write_text("frisch\n", encoding="utf-8")
    (tmp_path / "behalten.txt").write_text("zwischenstand\n", encoding="utf-8")
    git(tmp_path, "add", "behalten.txt")
    git(tmp_path, "commit", "-q", "-m", "zwischen")

    ergebnis = gates.geaendert(tmp_path, basis)

    assert sorted(ergebnis) == ["aendern.txt", "behalten.txt", "neu.txt", "weg.txt"]


def test_pruefe_scope_erlaubt_treffer_und_meldet_ausreisser(gates):
    erlaubt = ["backend/tests/test_*.py", "docs/*.md"]

    innen = gates.pruefe_scope(["backend/tests/test_api.py", "docs/funktionen.md"], erlaubt)
    assert innen.ok is True

    aussen = gates.pruefe_scope(["backend/tests/test_api.py", "tools/testschutz.py"], erlaubt)
    assert aussen.ok is False

    viele = gates.pruefe_scope([f"fremd{i}.txt" for i in range(100)], erlaubt)
    assert viele.ok is False
    assert len(viele.auszug.splitlines()) <= 80


def test_hashe_und_pruefe_unveraendert_bemerken_geaenderte_testdatei(gates, tmp_path):
    datei = tmp_path / "backend" / "tests" / "test_x.py"
    datei.parent.mkdir(parents=True)
    datei.write_text(PY_VORHER, encoding="utf-8")

    vorher = gates.hashe(tmp_path, ["backend/tests/test_x.py"])
    assert set(vorher) == {"backend/tests/test_x.py"}
    assert gates.pruefe_unveraendert(vorher, vorher).ok is True

    datei.write_text(PY_VORHER + "\n# geändert\n", encoding="utf-8")
    nachher = gates.hashe(tmp_path, ["backend/tests/test_x.py"])
    assert nachher != vorher
    ergebnis = gates.pruefe_unveraendert(vorher, nachher)
    assert ergebnis.ok is False


def test_testschutz_besteht_bei_unveraenderten_tests(gates, test_repo):
    arbeit, basis = test_repo
    assert gates.testschutz(arbeit, basis).ok is True


def test_testschutz_erkennt_entfernten_test(gates, test_repo):
    arbeit, basis = test_repo
    aendern(arbeit, "backend/tests/test_x.py", "def test_b", "def hilfe_b")
    ergebnis = gates.testschutz(arbeit, basis)
    assert ergebnis.ok is False


def test_testschutz_ignoriert_freigabe_aus_der_umgebung(gates, test_repo, monkeypatch):
    arbeit, basis = test_repo
    monkeypatch.setenv("MELDI_TESTS_ENTFERNEN_OK", "1")
    aendern(arbeit, "backend/tests/test_x.py", "def test_b", "def hilfe_b")
    ergebnis = gates.testschutz(arbeit, basis)
    assert ergebnis.ok is False


def test_tests_rot_bestaetigt_fehlschlag_und_lehnt_gruenen_test_ab(gates):
    ordner = ROOT / "backend" / "tests"
    kennung = f"{os.getpid()}"
    rot_name = f"test_harness_gates_tmp_rot_{kennung}.py"
    gruen_name = f"test_harness_gates_tmp_gruen_{kennung}.py"
    rot = ordner / rot_name
    gruen = ordner / gruen_name
    rot.write_text("def test_absichtlich_rot():\n    assert False\n", encoding="utf-8")
    gruen.write_text("def test_gruen():\n    assert True\n", encoding="utf-8")
    try:
        rot_ergebnis = gates.tests_rot(ROOT, [f"backend/tests/{rot_name}"])
        assert rot_ergebnis.ok is True

        gruen_ergebnis = gates.tests_rot(ROOT, [f"backend/tests/{gruen_name}"])
        assert gruen_ergebnis.ok is False
    finally:
        rot.unlink(missing_ok=True)
        gruen.unlink(missing_ok=True)


def test_tests_rot_ohne_pytest_im_lauf_ist_nicht_rot(gates, tmp_path, monkeypatch):
    worktree = tmp_path / "worktree"
    (worktree / "backend" / "tests").mkdir(parents=True)
    (worktree / "backend" / "tests" / "test_x.py").write_text(
        "def test_absichtlich_rot():\n    assert False\n", encoding="utf-8"
    )
    skript = tmp_path / "fake_uv.py"
    skript.write_text(
        "import sys\n"
        "print('No module named pytest', file=sys.stderr)\n"
        "sys.exit(1)\n",
        encoding="utf-8",
    )
    if os.name == "nt":
        fake_uv = tmp_path / "uv.cmd"
        fake_uv.write_text(f'@"{sys.executable}" "{skript}" %*\r\n', encoding="utf-8")
    else:
        fake_uv = tmp_path / "uv"
        fake_uv.write_text(f"#!{sys.executable}\n{skript.read_text(encoding='utf-8')}", encoding="utf-8")
        fake_uv.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ.get("PATH", ""))

    ergebnis = gates.tests_rot(worktree, ["backend/tests/test_x.py"])

    assert ergebnis.ok is False


def test_regression_gibt_fehlschlag_mit_hoechstens_80_zeilen_auszug_zurueck(gates, tmp_path):
    skript = tmp_path / "tools" / "regression.py"
    skript.parent.mkdir(parents=True)
    skript.write_text(
        "import sys\n"
        "for i in range(1, 201):\n"
        "    print(f'zeile {i}')\n"
        "sys.exit(1)\n",
        encoding="utf-8",
    )

    ergebnis = gates.regression(tmp_path, "schnell")

    assert ergebnis.ok is False
    zeilen = ergebnis.auszug.splitlines()
    assert 1 <= len(zeilen) <= 80
    assert zeilen[-1].strip() == "zeile 200"


def test_leak_prueft_nur_die_uebergebenen_dateien(gates, tmp_path):
    (tmp_path / "tools").mkdir()
    shutil.copy2(ROOT / "tools" / "leak_check.py", tmp_path / "tools" / "leak_check.py")
    adresse = ip(8, 8, 8, 8)
    (tmp_path / "befund.md").write_text(f"https://{adresse}/melder/\n", encoding="utf-8")
    (tmp_path / "sauber.md").write_text("nur ein Text\n", encoding="utf-8")

    assert gates.leak(tmp_path, ["befund.md"]).ok is False
    assert gates.leak(tmp_path, ["sauber.md"]).ok is True


@pytest.mark.parametrize(
    ("stufe", "geaendert", "erwartet"),
    [
        ("schnell", ["backend/app/services/message_service.py"], "mutation"),
        ("voll", ["frontend/src/shared/api.ts"], "mutation"),
        ("schnell", ["backend/tests/test_api.py", "docs/funktionen.md"], "schnell"),
        ("mutation", [], "mutation"),
    ],
)
def test_stufe_fuer_hebt_auf_mutation_bei_kernmodul(gates, stufe, geaendert, erwartet):
    assert gates.stufe_fuer(stufe, geaendert) == erwartet
