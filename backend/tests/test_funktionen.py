"""Der Funktionskatalog `docs/funktionen.md` stimmt mit den Tests überein.

Jeder dort genannte Test muss existieren, und jeder UI-Test muss dort stehen. So bleibt sichtbar, was Meldi kann und
welcher Test es schützt: Ein umbenannter Test oder ein neuer Ablauf kommt nicht am Katalog vorbei.
Nur Standardbibliothek, damit der Test überall in der schnellen Suite läuft.
"""

import ast
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
PROJECT_DIR = TESTS_DIR.parents[1]
FRONTEND_DIR = PROJECT_DIR / "frontend"
KATALOG = PROJECT_DIR / "docs" / "funktionen.md"

OHNE_TESTS = "Nicht automatisch geprüft"
TRENNER = " · "
VITEST_TRENNER = " › "

# Markdown-Codespanne: Titel mit ` darin stehen in ``…``.
CODESPANNE = re.compile(r"(`+)(?!`)(.+?)(?<!`)\1(?!`)")
_TEXT = r"""(?:"((?:[^"\\\n]|\\.)*)"|'((?:[^'\\\n]|\\.)*)'|`((?:[^`\\]|\\.)*)`)"""
VITEST_AUFRUF = re.compile(r"\b(?:it|test)(?:\.(?:skip|only|todo|concurrent|fails))*\(\s*" + _TEXT)
VITEST_EACH = re.compile(r"\b(?:it|test)(?:\.(?:skip|only|concurrent))*\.each\b")
NACH_EACH = re.compile(r"\)\s*\(\s*" + _TEXT)


@dataclass
class Punkt:
    zeile: int
    abschnitt: str | None
    text: str
    verweise: list[str] = field(default_factory=list)
    rest: str = ""  # was hinter dem Trenner außer Verweisen und Kommas steht


def _inhalt(spanne: re.Match[str]) -> str:
    inhalt = spanne.group(2)
    if len(inhalt) > 1 and inhalt.startswith(" ") and inhalt.endswith(" ") and inhalt.strip():
        inhalt = inhalt[1:-1]
    return inhalt


def lies_katalog(text: str) -> list[Punkt]:
    """Aufzählungspunkte mit Abschnitt und Zeilennummer. Eingerückte Folgezeilen gehören zum Punkt davor."""
    punkte: list[Punkt] = []
    abschnitt = None
    aktuell = None
    for nr, zeile in enumerate(text.splitlines(), start=1):
        if zeile.startswith("## "):
            abschnitt, aktuell = zeile[3:].strip(), None
        elif zeile.startswith("- "):
            aktuell = Punkt(nr, abschnitt, zeile[2:])
            punkte.append(aktuell)
        elif aktuell and zeile[:1].isspace() and zeile.strip():
            aktuell.text += " " + zeile.strip()
        else:
            aktuell = None
    for p in punkte:
        if TRENNER in p.text:
            teil = p.text.split(TRENNER, 1)[1]
            p.verweise = [_inhalt(m) for m in CODESPANNE.finditer(teil)]
            p.rest = CODESPANNE.sub("", teil).replace(",", "").strip()
    return punkte


def pytest_tests(pfad: Path) -> set[str]:
    """`test_name` auf Modulebene und `Klasse::test_name`, auch async."""
    funktionen = (ast.FunctionDef, ast.AsyncFunctionDef)
    namen: set[str] = set()
    for knoten in ast.parse(pfad.read_text(encoding="utf-8")).body:
        if isinstance(knoten, funktionen) and knoten.name.startswith("test"):
            namen.add(knoten.name)
        elif isinstance(knoten, ast.ClassDef):
            namen |= {f"{knoten.name}::{k.name}" for k in knoten.body if isinstance(k, funktionen) and k.name.startswith("test")}
    return namen


def _text(m: re.Match[str]) -> str:
    roh = next(g for g in m.groups() if g is not None)
    return re.sub(r"\\(.)", r"\1", roh)


def vitest_titel(quelltext: str) -> set[str]:
    """Titel aller `it(`/`test(`-Aufrufe, bei `it.each([...])("Titel %s", …)` der Titel nach der Tabelle."""
    titel = {_text(m) for m in VITEST_AUFRUF.finditer(quelltext)}
    for each in VITEST_EACH.finditer(quelltext):
        if m := NACH_EACH.search(quelltext, each.end()):
            titel.add(_text(m))
    return titel


def ui_testdateien(projekt: Path = PROJECT_DIR) -> list[Path]:
    """Nur versionierte Dateien: Liegengebliebene Bastel-Tests sollen den Katalog nicht stören."""
    try:
        aus = subprocess.run(
            ["git", "ls-files", "-z", "backend/tests/ui"], cwd=projekt, capture_output=True, check=True
        ).stdout.decode("utf-8")
        dateien = [projekt / p for p in aus.split("\0") if p]
    except (OSError, subprocess.CalledProcessError):
        dateien = list((projekt / "backend" / "tests" / "ui").glob("*.py"))
    return sorted(p for p in dateien if p.name.startswith("test_") and p.suffix == ".py" and p.is_file())


def ui_tests(dateien: list[Path], tests_dir: Path = TESTS_DIR) -> list[str]:
    return sorted(
        f"{d.relative_to(tests_dir).as_posix()}::{name}" for d in dateien for name in pytest_tests(d)
    )


def _sicherer_pfad(basis: Path, relativ: str) -> Path | None:
    teile = Path(relativ)
    if teile.is_absolute() or ".." in teile.parts or not relativ:
        return None
    return basis / teile


class Pruefer:
    def __init__(self, tests_dir: Path, frontend_dir: Path) -> None:
        self.tests_dir, self.frontend_dir = tests_dir, frontend_dir
        self._pytest: dict[Path, set[str]] = {}
        self._vitest: dict[Path, set[str]] = {}

    def fehler(self, verweis: str) -> str | None:
        if "::" in verweis:
            return self._pytest_fehler(verweis)
        if VITEST_TRENNER in verweis:
            return self._vitest_fehler(verweis)
        return (
            f"`{verweis}` ist kein Testverweis. Form: `datei.py::test_name` (relativ zu backend/tests) "
            f"oder `src/datei.test.ts › Titel` (relativ zu frontend)"
        )

    def _pytest_fehler(self, verweis: str) -> str | None:
        datei, _, name = verweis.partition("::")
        pfad = _sicherer_pfad(self.tests_dir, datei)
        if pfad is None or not datei.endswith(".py") or name.count("::") > 1 or not name:
            return f"`{verweis}`: Form `datei.py::test_name` oder `datei.py::Klasse::test_name` erwartet"
        if not pfad.is_file():
            return f"`{verweis}`: Datei backend/tests/{datei} gibt es nicht"
        if pfad not in self._pytest:
            self._pytest[pfad] = pytest_tests(pfad)
        if name not in self._pytest[pfad]:
            return f"`{verweis}`: Test {name} steht nicht in backend/tests/{datei} (umbenannt oder gelöscht?)"
        return None

    def _vitest_fehler(self, verweis: str) -> str | None:
        datei, _, titel = verweis.partition(VITEST_TRENNER)
        pfad = _sicherer_pfad(self.frontend_dir, datei)
        if pfad is None or not datei.endswith(".ts"):
            return f"`{verweis}`: Form `src/datei.test.ts › Titel` erwartet"
        if not pfad.is_file():
            return f"`{verweis}`: Datei frontend/{datei} gibt es nicht"
        if pfad not in self._vitest:
            self._vitest[pfad] = vitest_titel(pfad.read_text(encoding="utf-8"))
        if titel not in self._vitest[pfad]:
            return f"`{verweis}`: Kein it(\"{titel}\") in frontend/{datei} (Titel geändert oder Test gelöscht?)"
        return None


def probleme(text: str, ui_namen: list[str], tests_dir: Path = TESTS_DIR, frontend_dir: Path = FRONTEND_DIR) -> list[str]:
    pruefer = Pruefer(tests_dir, frontend_dir)
    gefunden: list[str] = []
    genannt: set[str] = set()
    for p in lies_katalog(text):
        if p.abschnitt is None or p.abschnitt == OHNE_TESTS:
            continue
        wo = f"Zeile {p.zeile}"
        if not p.verweise:
            gefunden.append(f"{wo}: Punkt ohne Test. Hinter „{TRENNER.strip()}“ mindestens einen Test in Backticks nennen")
            continue
        if p.rest:
            gefunden.append(f"{wo}: Hinter „{TRENNER.strip()}“ nur Tests in Backticks, durch Kommas getrennt: „{p.rest}“")
        doppelt = sorted({v for v in p.verweise if p.verweise.count(v) > 1})
        gefunden += [f"{wo}: `{v}` steht doppelt im selben Punkt" for v in doppelt]
        for v in dict.fromkeys(p.verweise):
            genannt.add(v)
            if fehler := pruefer.fehler(v):
                gefunden.append(f"{wo}: {fehler}")
    gefunden += [
        f"UI-Test fehlt im Katalog. In docs/funktionen.md beim passenden Punkt eintragen (oder einen neuen Punkt anlegen): `{n}`"
        for n in ui_namen
        if n not in genannt
    ]
    return gefunden


def test_katalog_passt_zu_den_tests():
    namen = ui_tests(ui_testdateien())
    assert len(namen) > 50, "UI-Tests nicht gefunden, stimmt der Pfad?"
    gefunden = probleme(KATALOG.read_text(encoding="utf-8"), namen)
    assert not gefunden, "docs/funktionen.md passt nicht zu den Tests:\n" + "\n".join(gefunden)


# --- Der Prüfer selbst ---


def _testbaum(tmp_path: Path) -> tuple[Path, Path]:
    tests = tmp_path / "backend" / "tests"
    (tests / "ui").mkdir(parents=True)
    (tests / "test_a.py").write_text(
        "def test_eins():\n    pass\n\nasync def test_zwei():\n    pass\n\n"
        "class TestGruppe:\n    def test_drin(self):\n        pass\n\ndef hilfe():\n    pass\n",
        encoding="utf-8",
    )
    (tests / "ui" / "test_ablauf.py").write_text("def test_klick():\n    pass\n\ndef test_tippen():\n    pass\n", encoding="utf-8")
    frontend = tmp_path / "frontend"
    (frontend / "src").mkdir(parents=True)
    (frontend / "src" / "x.test.ts").write_text(
        'describe("Gruppe", () => {\n'
        '  it("zählt „richtig“", () => {});\n'
        "  it('mit \\'Zitat\\'', () => {});\n"
        "  test(`als Vorlage`, () => {});\n"
        '  it("schreibt nach `schliesse` nichts", () => {});\n'
        '  it.each([\n    [1, "a"],\n    [2, "b"],\n  ])("Fall %i: %s", (n, s) => {});\n'
        "});\n",
        encoding="utf-8",
    )
    return tests, frontend


def test_vitest_titel_erkennt_anfuehrungszeichen_und_each(tmp_path):
    _, frontend = _testbaum(tmp_path)
    titel = vitest_titel((frontend / "src" / "x.test.ts").read_text(encoding="utf-8"))
    assert {"zählt „richtig“", "mit 'Zitat'", "als Vorlage", "schreibt nach `schliesse` nichts", "Fall %i: %s"} <= titel
    assert "Gruppe" not in titel  # describe zählt nicht


def test_gueltiger_katalog_ohne_probleme(tmp_path):
    tests, frontend = _testbaum(tmp_path)
    text = (
        "# Titel\n\n- Einleitung ohne Test\n\n## Bereich\n\n"
        "- Funktion · `test_a.py::test_eins`, `test_a.py::test_zwei`,\n"
        "  `test_a.py::TestGruppe::test_drin`, `src/x.test.ts › zählt „richtig“`\n"
        "- Mit Backtick im Titel · ``src/x.test.ts › schreibt nach `schliesse` nichts``, `src/x.test.ts › Fall %i: %s`\n"
        "- Abläufe · `ui/test_ablauf.py::test_klick`, `ui/test_ablauf.py::test_tippen`\n\n"
        f"## {OHNE_TESTS}\n\n- Echte Handys\n"
    )
    ui = ui_tests([tests / "ui" / "test_ablauf.py"], tests)
    assert ui == ["ui/test_ablauf.py::test_klick", "ui/test_ablauf.py::test_tippen"]
    assert probleme(text, ui, tests, frontend) == []


def test_fehler_werden_alle_mit_zeile_gemeldet(tmp_path):
    tests, frontend = _testbaum(tmp_path)
    text = (
        "## Bereich\n"
        "- Ohne Test\n"  # 2
        "- Falscher Name · `test_a.py::test_drei`, `test_a.py::hilfe`\n"  # 3
        "- Fehlende Datei · `test_b.py::test_eins`, `src/y.test.ts › egal`\n"  # 4
        "- Falscher Titel · `src/x.test.ts › zählt richtig`\n"  # 5
        "- Doppelt · `test_a.py::test_eins`, `test_a.py::test_eins`\n"  # 6
        "- Ohne Backticks · `test_a.py::test_eins`, test_a.py::test_zwei\n"  # 7
        "- Kein Verweis · `zertifikat.json`, `../geheim.py::test_x`\n"  # 8
    )
    gefunden = probleme(text, ["ui/test_ablauf.py::test_klick"], tests, frontend)
    erwartet = [
        ("Zeile 2:", "ohne Test"),
        ("Zeile 3:", "test_drei"),
        ("Zeile 3:", "hilfe"),
        ("Zeile 4:", "backend/tests/test_b.py gibt es nicht"),
        ("Zeile 4:", "frontend/src/y.test.ts gibt es nicht"),
        ("Zeile 5:", "zählt richtig"),
        ("Zeile 6:", "doppelt"),
        ("Zeile 7:", "nur Tests in Backticks"),
        ("Zeile 8:", "kein Testverweis"),
        ("Zeile 8:", "Form `datei.py::test_name`"),
        ("UI-Test fehlt", "eintragen"),
    ]
    for anfang, teil in erwartet:
        assert any(g.startswith(anfang) and teil in g for g in gefunden), (anfang, teil, gefunden)
    assert len(gefunden) == len(erwartet), gefunden


def test_ui_testdateien_ohne_git(tmp_path):
    tests, _ = _testbaum(tmp_path)
    (tests / "ui" / "conftest.py").write_text("", encoding="utf-8")
    assert ui_testdateien(tmp_path) == [tests / "ui" / "test_ablauf.py"]
