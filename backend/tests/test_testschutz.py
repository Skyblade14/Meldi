"""Der Test-Schutz, der verhindert, dass Tests unbemerkt wegfallen oder schwächer werden."""

import importlib.util
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
    "testschutz", Path(__file__).resolve().parents[2] / "tools" / "testschutz.py"
)
testschutz = importlib.util.module_from_spec(spec)
spec.loader.exec_module(testschutz)

PY_VORHER = '''
import pytest

def test_a():
    assert 1
    assert 2

def test_b():
    with pytest.raises(ValueError):
        int("x")

class TestGruppe:
    def test_c(self):
        expect(1).to_be(1)
'''

TS_VORHER = """
describe("x", () => {
  it("rechnet", () => {
    expect(1).toBe(1)
    expect(2).toBe(2)
  })
  it.each([1, 2])("Fall %i", (n) => {
    expect(n).toBeTruthy()
  })
})
"""


def git(ordner: Path, *argumente: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *argumente],
        cwd=ordner, check=True, capture_output=True,
    )


@pytest.fixture
def repo(tmp_path, monkeypatch):
    if shutil.which("git") is None:
        pytest.skip("git fehlt")
    (tmp_path / "backend/tests").mkdir(parents=True)
    (tmp_path / "frontend/src").mkdir(parents=True)
    (tmp_path / "backend/tests/test_x.py").write_text(PY_VORHER, encoding="utf-8")
    (tmp_path / "frontend/src/x.test.ts").write_text(TS_VORHER, encoding="utf-8")
    git(tmp_path, "init", "-q")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-q", "-m", "basis")
    monkeypatch.setattr(testschutz, "ROOT", tmp_path)
    monkeypatch.delenv(testschutz.FREIGABE, raising=False)
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    monkeypatch.setattr(sys, "argv", ["testschutz", "--basis", "HEAD"])
    return tmp_path


def aendern(repo: Path, datei: str, alt: str, neu: str) -> None:
    pfad = repo / datei
    pfad.write_text(pfad.read_text(encoding="utf-8").replace(alt, neu), encoding="utf-8")


def test_zaehlt_tests_und_pruefungen():
    py = testschutz.pytest_tests("t.py", PY_VORHER)
    assert {k: v.pruefungen for k, v in py.items()} == {"t.py::test_a": 2, "t.py::test_b": 1, "t.py::TestGruppe::test_c": 1}
    ts = testschutz.vitest_tests("x.test.ts", TS_VORHER)
    assert {k: v.pruefungen for k, v in ts.items()} == {"x.test.ts › rechnet": 2, "x.test.ts › Fall %i": 1}


def test_unveraendert_besteht(repo, capsys):
    assert testschutz.main() == 0
    assert "Kein Test entfernt" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("datei", "alt", "neu", "erwartet"),
    [
        ("backend/tests/test_x.py", "def test_b", "def hilfe_b", "Entfernt oder umbenannt"),
        ("backend/tests/test_x.py", "    assert 2\n", "", "Weniger Prüfungen"),
        ("backend/tests/test_x.py", "def test_a", "@pytest.mark.skip\ndef test_a", "Neu übersprungen"),
        ("frontend/src/x.test.ts", '    expect(2).toBe(2)\n', "", "Weniger Prüfungen"),
        ("frontend/src/x.test.ts", 'it("rechnet"', 'it.skip("rechnet"', "Neu übersprungen"),
        ("frontend/src/x.test.ts", 'it("rechnet"', 'it.only("rechnet"', "`.only` gefunden"),
        ("frontend/src/x.test.ts", '"Fall %i"', '"Fall Nr. %i"', "Entfernt oder umbenannt"),
    ],
)
def test_abschwaechen_faellt_auf(repo, capsys, datei, alt, neu, erwartet):
    aendern(repo, datei, alt, neu)
    assert testschutz.main() == 1
    ausgabe = capsys.readouterr().out
    assert erwartet in ausgabe
    assert "Abgelehnt" in ausgabe


def test_geloeschte_datei_faellt_auf(repo, capsys):
    (repo / "frontend/src/x.test.ts").unlink()
    assert testschutz.main() == 1
    assert "x.test.ts › rechnet" in capsys.readouterr().out


def test_freigabe_laesst_durch_und_steht_im_bericht(repo, capsys, monkeypatch, tmp_path_factory):
    zusammenfassung = tmp_path_factory.mktemp("gh") / "summary.md"
    monkeypatch.setenv(testschutz.FREIGABE, "1")
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(zusammenfassung))
    aendern(repo, "backend/tests/test_x.py", "def test_b", "def hilfe_b")
    assert testschutz.main() == 0
    assert "Freigegeben" in zusammenfassung.read_text(encoding="utf-8")


def test_neue_tests_und_mehr_pruefungen_sind_erlaubt(repo, capsys):
    aendern(repo, "backend/tests/test_x.py", "    assert 2\n", "    assert 2\n    assert 3\n")
    (repo / "backend/tests/test_y.py").write_text(
        "import pytest\n\n@pytest.mark.skipif(True, reason='nur Windows')\ndef test_neu():\n    assert 1\n",
        encoding="utf-8",
    )
    assert testschutz.main() == 0
    ausgabe = capsys.readouterr().out
    assert "backend/tests/test_y.py::test_neu" in ausgabe
    assert "teilweise übersprungen" in ausgabe


def test_geaenderte_conftest_wird_gemeldet(repo, capsys):
    (repo / "backend/tests/conftest.py").write_text("# neu\n", encoding="utf-8")
    assert testschutz.main() == 0
    assert "backend/tests/conftest.py" in capsys.readouterr().out
