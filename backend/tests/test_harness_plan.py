"""Plan lesen und prüfen (`tools/harness/plan.py`, `tools/harness/harness.py check`)."""

import importlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
WEG = object()


def modul(name: str):
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    importlib.invalidate_caches()
    return importlib.import_module(name)


@pytest.fixture
def plan_modul():
    return modul("tools.harness.plan")


@pytest.fixture
def harness_modul():
    return modul("tools.harness.harness")


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    (root / "tools").mkdir(parents=True)
    (root / "tools" / "mutation_schwellen.json").write_text("{}", encoding="utf-8")
    return root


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


def step_daten(kennung: str = "s1-a", **werte) -> dict:
    daten = {
        "id": kennung,
        "welle": 1,
        "titel": f"Titel {kennung}",
        "auftrag": "Etwas umsetzen",
        "kontext": ["CLAUDE.md"],
        "dateien": [f"tools/{kennung}.py"],
        "tests": [f"backend/tests/test_{kennung.replace('-', '_')}.py"],
        "akzeptanz": ["es funktioniert"],
    }
    for schluessel, wert in werte.items():
        if wert is WEG:
            daten.pop(schluessel, None)
        else:
            daten[schluessel] = wert
    return daten


def schreibe_plan(pfad: Path, *steps: dict) -> Path:
    bloecke = []
    for daten in steps:
        zeilen = [f"{schluessel} = {toml_wert(wert)}" for schluessel, wert in daten.items()]
        bloecke.append("```step\n" + "\n".join(zeilen) + "\n```\n")
    pfad.write_text("# Testplan\n\n" + "\n".join(bloecke), encoding="utf-8")
    return pfad


def pruefe(plan_modul, pfad: Path, root: Path) -> list[str]:
    plan = plan_modul.lade_plan(pfad)
    return plan_modul.pruefe_plan(plan, root)


def test_harness_plan_wird_ohne_fehler_gelesen(plan_modul):
    pfad = ROOT / "docs" / "plaene" / "harness.md"
    plan = plan_modul.lade_plan(pfad)
    assert plan.slug == "harness"
    assert plan.pfad == pfad
    assert len(plan.steps) >= 9
    assert {"s1-plan", "s2-opencode", "s9-skill"} <= {step.id for step in plan.steps}
    assert plan_modul.pruefe_plan(plan, ROOT) == []


def test_optionale_felder_haben_standardwerte(plan_modul, tmp_path):
    pfad = schreibe_plan(tmp_path / "plan.md", step_daten())
    step = plan_modul.lade_plan(pfad).steps[0]
    assert step.haengt_ab == []
    assert step.schnittstellen == ""
    assert step.ohne_tests == ""
    assert step.pruefung == "schnell"
    assert step.funktionen == ""
    assert step.funktionen_abschnitt == ""
    assert step.modell == ""


PFLICHTFELDER = ["id", "welle", "titel", "auftrag", "kontext", "dateien", "tests", "akzeptanz"]


@pytest.mark.parametrize("feld", PFLICHTFELDER)
def test_fehlendes_pflichtfeld_wird_mit_step_id_gemeldet(plan_modul, tmp_path, repo, feld):
    pfad = schreibe_plan(tmp_path / "plan.md", step_daten("s1-a", **{feld: WEG}))
    fehler = pruefe(plan_modul, pfad, repo)
    assert fehler
    text = "\n".join(fehler)
    assert feld in text.lower()
    if feld != "id":
        assert "s1-a" in text


def test_doppelte_id_wird_mit_step_id_gemeldet(plan_modul, tmp_path, repo):
    pfad = schreibe_plan(
        tmp_path / "plan.md",
        step_daten("s1-a", dateien=["tools/a.py"], tests=["backend/tests/test_a.py"]),
        step_daten("s1-a", dateien=["tools/b.py"], tests=["backend/tests/test_b.py"]),
    )
    fehler = pruefe(plan_modul, pfad, repo)
    assert any("s1-a" in f for f in fehler)


def test_zyklus_wird_mit_step_id_gemeldet(plan_modul, tmp_path, repo):
    pfad = schreibe_plan(
        tmp_path / "plan.md",
        step_daten("s1-a", haengt_ab=["s1-b"]),
        step_daten("s1-b", haengt_ab=["s1-a"]),
    )
    fehler = pruefe(plan_modul, pfad, repo)
    text = "\n".join(fehler).lower()
    assert any(
        "s1-a" in f or "s1-b" in f for f in fehler
    ) and ("zykl" in text or "kreis" in text)


def test_abhaengigkeit_in_derselben_welle_wird_gemeldet(plan_modul, tmp_path, repo):
    pfad = schreibe_plan(
        tmp_path / "plan.md",
        step_daten("s1-a"),
        step_daten("s1-b", haengt_ab=["s1-a"]),
    )
    fehler = pruefe(plan_modul, pfad, repo)
    assert any("s1-b" in f and "welle" in f.lower() for f in fehler)


def test_abhaengigkeit_in_spaetere_welle_wird_gemeldet(plan_modul, tmp_path, repo):
    pfad = schreibe_plan(
        tmp_path / "plan.md",
        step_daten("s1-a", haengt_ab=["s2-b"]),
        step_daten("s2-b", welle=2),
    )
    fehler = pruefe(plan_modul, pfad, repo)
    assert any("s1-a" in f and "welle" in f.lower() for f in fehler)


def test_unbekannte_abhaengigkeit_wird_gemeldet(plan_modul, tmp_path, repo):
    pfad = schreibe_plan(tmp_path / "plan.md", step_daten("s1-a", haengt_ab=["s9-fehlt"]))
    fehler = pruefe(plan_modul, pfad, repo)
    assert any("s1-a" in f and "s9-fehlt" in f for f in fehler)


def test_schnittstellen_sind_pflicht_wenn_ein_step_davon_abhaengt(plan_modul, tmp_path, repo):
    ohne = schreibe_plan(
        tmp_path / "ohne.md",
        step_daten("s1-a"),
        step_daten("s2-b", welle=2, haengt_ab=["s1-a"]),
    )
    fehler = pruefe(plan_modul, ohne, repo)
    assert any("schnittstellen" in f.lower() for f in fehler)
    assert any("s1-a" in f or "s2-b" in f for f in fehler)

    mit = schreibe_plan(
        tmp_path / "mit.md",
        step_daten("s1-a", schnittstellen="def hilf() -> None"),
        step_daten("s2-b", welle=2, haengt_ab=["s1-a"]),
    )
    assert pruefe(plan_modul, mit, repo) == []


@pytest.mark.parametrize("feld", ["kontext", "dateien", "tests"])
@pytest.mark.parametrize("pfad_wert", ["../ausserhalb.py", "tools/../ausserhalb.py", "data/einsatz.db"])
def test_pfad_ausserhalb_oder_unter_data_wird_gemeldet(plan_modul, tmp_path, repo, feld, pfad_wert):
    pfad = schreibe_plan(tmp_path / "plan.md", step_daten("s1-a", **{feld: [pfad_wert]}))
    fehler = pruefe(plan_modul, pfad, repo)
    text = "\n".join(fehler)
    assert "s1-a" in text
    assert ("ausserhalb" in text) if "ausserhalb" in pfad_wert else ("data" in text)


def test_absoluter_pfad_ausserhalb_des_repos_wird_gemeldet(plan_modul, tmp_path, repo):
    aussen = tmp_path / "ausserhalb.py"
    pfad = schreibe_plan(tmp_path / "plan.md", step_daten("s1-a", dateien=[str(aussen)]))
    fehler = pruefe(plan_modul, pfad, repo)
    text = "\n".join(fehler)
    assert "s1-a" in text
    assert "ausserhalb" in text


def test_ueberschneidende_dateien_in_einer_welle_werden_gemeldet(plan_modul, tmp_path, repo):
    pfad = schreibe_plan(
        tmp_path / "plan.md",
        step_daten("s1-a", dateien=["tools/gemeinsam.py"], tests=["backend/tests/test_a.py"]),
        step_daten("s1-b", dateien=["tools/gemeinsam.py"], tests=["backend/tests/test_b.py"]),
    )
    fehler = pruefe(plan_modul, pfad, repo)
    text = "\n".join(fehler)
    assert "tools/gemeinsam.py" in text
    assert "s1-a" in text or "s1-b" in text


def test_ueberschneidende_tests_in_einer_welle_werden_gemeldet(plan_modul, tmp_path, repo):
    pfad = schreibe_plan(
        tmp_path / "plan.md",
        step_daten("s1-a", dateien=["tools/a.py"], tests=["backend/tests/test_gemeinsam.py"]),
        step_daten("s1-b", dateien=["tools/b.py"], tests=["backend/tests/test_gemeinsam.py"]),
    )
    fehler = pruefe(plan_modul, pfad, repo)
    text = "\n".join(fehler)
    assert "backend/tests/test_gemeinsam.py" in text
    assert "s1-a" in text or "s1-b" in text


def test_glob_ueberschneidung_in_einer_welle_wird_gemeldet(plan_modul, tmp_path, repo):
    pfad = schreibe_plan(
        tmp_path / "plan.md",
        step_daten(
            "s1-a",
            dateien=[".opencode/agents/*.md"],
            tests=["backend/tests/test_a.py"],
        ),
        step_daten(
            "s1-b",
            dateien=[".opencode/agents/tester.md"],
            tests=["backend/tests/test_b.py"],
        ),
    )
    fehler = pruefe(plan_modul, pfad, repo)
    text = "\n".join(fehler)
    assert ".opencode/agents/" in text
    assert "s1-a" in text and "s1-b" in text


def test_dateien_eines_steps_treffen_tests_eines_anderen_steps(plan_modul, tmp_path, repo):
    pfad = schreibe_plan(
        tmp_path / "plan.md",
        step_daten(
            "s1-a",
            dateien=["backend/tests/test_gemeinsam.py"],
            tests=["backend/tests/test_a.py"],
        ),
        step_daten(
            "s1-b",
            dateien=["tools/b.py"],
            tests=["backend/tests/test_gemeinsam.py"],
        ),
    )
    fehler = pruefe(plan_modul, pfad, repo)
    text = "\n".join(fehler)
    assert "backend/tests/test_gemeinsam.py" in text
    assert "s1-a" in text and "s1-b" in text


def test_zwei_steps_einer_welle_mit_funktionen_werden_abgelehnt(plan_modul, tmp_path, repo):
    pfad = schreibe_plan(
        tmp_path / "plan.md",
        step_daten("s1-a", funktionen="Funktion A", funktionen_abschnitt="Bereich"),
        step_daten("s1-b", funktionen="Funktion B", funktionen_abschnitt="Bereich"),
    )
    fehler = pruefe(plan_modul, pfad, repo)
    text = "\n".join(fehler)
    assert "funktionen" in text.lower()
    assert "s1-a" in text and "s1-b" in text


def test_gleiche_datei_in_verschiedenen_wellen_ist_erlaubt(plan_modul, tmp_path, repo):
    pfad = schreibe_plan(
        tmp_path / "plan.md",
        step_daten("s1-a", dateien=["tools/gemeinsam.py"], tests=["backend/tests/test_gemeinsam.py"]),
        step_daten(
            "s2-b",
            welle=2,
            haengt_ab=["s1-a"],
            dateien=["tools/gemeinsam.py"],
            tests=["backend/tests/test_gemeinsam.py"],
        ),
    )
    assert pruefe(plan_modul, pfad, repo) == []


def test_opencode_modell_wird_abgelehnt(plan_modul, tmp_path, repo):
    pfad = schreibe_plan(tmp_path / "plan.md", step_daten("s1-a", modell="opencode/gpt-5"))
    fehler = pruefe(plan_modul, pfad, repo)
    assert any("s1-a" in f and "opencode" in f.lower() for f in fehler)


def test_anderes_modell_ist_erlaubt(plan_modul, tmp_path, repo):
    pfad = schreibe_plan(tmp_path / "plan.md", step_daten("s1-a", modell="deepseek/deepseek-flash#high"))
    assert pruefe(plan_modul, pfad, repo) == []


def test_leere_tests_ohne_ohne_tests_wird_gemeldet(plan_modul, tmp_path, repo):
    pfad = schreibe_plan(tmp_path / "plan.md", step_daten("s1-a", tests=[]))
    fehler = pruefe(plan_modul, pfad, repo)
    text = "\n".join(fehler)
    assert "s1-a" in text
    assert "tests" in text.lower()


def test_leere_tests_mit_ohne_tests_ist_erlaubt(plan_modul, tmp_path, repo):
    pfad = schreibe_plan(
        tmp_path / "plan.md",
        step_daten("s1-a", dateien=["docs/neu.md"], tests=[], ohne_tests="Nur Doku"),
    )
    assert pruefe(plan_modul, pfad, repo) == []


@pytest.mark.parametrize("welle", [0, -1])
def test_welle_muss_ab_eins_sein(plan_modul, tmp_path, repo, welle):
    pfad = schreibe_plan(tmp_path / "plan.md", step_daten("s1-a", welle=welle))
    fehler = pruefe(plan_modul, pfad, repo)
    assert any("s1-a" in f and "welle" in f.lower() for f in fehler)


@pytest.mark.parametrize("kennung", ["plan1", "s-plan", "sx-plan"])
def test_id_muss_dem_format_folgen(plan_modul, tmp_path, repo, kennung):
    pfad = schreibe_plan(tmp_path / "plan.md", step_daten(kennung, dateien=["tools/x.py"], tests=["backend/tests/test_x.py"]))
    fehler = pruefe(plan_modul, pfad, repo)
    assert fehler
    assert kennung in "\n".join(fehler) or "id" in "\n".join(fehler).lower()


def test_unbekannte_pruefung_wird_gemeldet(plan_modul, tmp_path, repo):
    pfad = schreibe_plan(tmp_path / "plan.md", step_daten("s1-a", pruefung="langsam"))
    fehler = pruefe(plan_modul, pfad, repo)
    assert any("s1-a" in f and "pruefung" in f.lower() for f in fehler)


def test_kernmodul_verlangt_mindestens_mutation(plan_modul, tmp_path, repo):
    (repo / "tools" / "mutation_schwellen.json").write_text(
        json.dumps({"backend/app/api/deps.py": 90}), encoding="utf-8"
    )
    schnell = schreibe_plan(
        tmp_path / "schnell.md",
        step_daten("s1-a", dateien=["backend/app/api/deps.py"]),
    )
    fehler = pruefe(plan_modul, schnell, repo)
    assert any("s1-a" in f and "mutation" in f.lower() for f in fehler)

    mutation = schreibe_plan(
        tmp_path / "mutation.md",
        step_daten("s1-a", dateien=["backend/app/api/deps.py"], pruefung="mutation"),
    )
    assert pruefe(plan_modul, mutation, repo) == []


def test_wellen_gruppiert_und_sortiert(plan_modul, tmp_path):
    pfad = schreibe_plan(
        tmp_path / "plan.md",
        step_daten("s2-b", welle=2, haengt_ab=["s1-a"]),
        step_daten("s1-b"),
        step_daten("s1-a"),
    )
    plan = plan_modul.lade_plan(pfad)
    gruppen = plan_modul.wellen(plan)
    assert [[s.id for s in gruppe] for gruppe in gruppen] == [["s1-a", "s1-b"], ["s2-b"]]
    assert all(gruppe[0].welle == i + 1 for i, gruppe in enumerate(gruppen))


def test_harness_befehle_enthaelt_check(harness_modul):
    assert "check" in harness_modul.BEFEHLE
    assert callable(harness_modul.BEFEHLE["check"])


def test_harness_check_liefert_exit_0_bei_gueltigem_plan():
    erg = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "harness" / "harness.py"), "check", str(ROOT / "docs" / "plaene" / "harness.md")],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert erg.returncode == 0, erg.stdout + erg.stderr


def test_harness_check_liefert_exit_1_und_fehler_bei_ungueltigem_plan(tmp_path):
    pfad = schreibe_plan(tmp_path / "plan.md", step_daten("s1-a", modell="opencode/gpt-5"))
    erg = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "harness" / "harness.py"), "check", str(pfad)],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    ausgabe = erg.stdout + erg.stderr
    assert erg.returncode == 1
    assert "s1-a" in ausgabe
    assert "opencode" in ausgabe.lower()


@pytest.mark.parametrize(
    ("pfad_a", "pfad_b"),
    [
        ("tools/a.py", "tools/a.pyi"),
        ("docs/x", "docs/x.md"),
    ],
)
def test_aehnliche_pfade_ohne_platzhalter_ueberschneiden_sich_nicht(
    plan_modul, tmp_path, repo, pfad_a, pfad_b
):
    pfad = schreibe_plan(
        tmp_path / "plan.md",
        step_daten("s1-a", dateien=[pfad_a], tests=["backend/tests/test_a.py"]),
        step_daten("s1-b", dateien=[pfad_b], tests=["backend/tests/test_b.py"]),
    )
    assert pruefe(plan_modul, pfad, repo) == []


def test_verzeichnis_praefix_ohne_platzhalter_ueberschneidet_sich(plan_modul, tmp_path, repo):
    pfad = schreibe_plan(
        tmp_path / "plan.md",
        step_daten("s1-a", dateien=["tools/x"], tests=["backend/tests/test_a.py"]),
        step_daten("s1-b", dateien=["tools/x/a.py"], tests=["backend/tests/test_b.py"]),
    )
    fehler = pruefe(plan_modul, pfad, repo)
    text = "\n".join(fehler)
    assert "tools/x" in text
    assert "s1-a" in text and "s1-b" in text
