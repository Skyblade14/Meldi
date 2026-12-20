"""Tests der Nachkorrektur (aus backend/): uv run pytest ../tools/stt_bench/test_nachkorrektur.py"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pytest  # noqa: E402

from nachkorrektur import koelner_phonetik, korrigiere  # noqa: E402


@pytest.mark.parametrize("wort, code", [
    # Beispiele aus der Literatur bzw. Wikipedia
    ("Müller-Lüdenscheidt", "65752682"),
    ("Wikipedia", "3412"),
    ("Breschnew", "17863"),
    ("Meier", "67"),
    ("Mayr", "67"),
    ("Philipp", "351"),
    ("Xaver", "4837"),
    ("Celle", "85"),
    ("Arndt", "0762"),
])
def test_koelner_phonetik(wort, code):
    assert koelner_phonetik(wort) == code


def test_gleich_klingende_namen_haben_gleichen_code():
    assert koelner_phonetik("Maier") == koelner_phonetik("Meyer")
    assert koelner_phonetik("Musterhau") == koelner_phonetik("Musterau")


NAMEN = ["Musterau", "Musterauer Mühle", "Am Rain", "Mühlbachweg", "Mühlweg", "Oberbeispiel", "Unterbeispiel"]


def test_ersetzt_falsch_geschriebenen_namen():
    text, ers = korrigiere("Seniorenheim in Musterhau ausgelöst.", NAMEN)
    assert text == "Seniorenheim in Musterau ausgelöst."
    assert [(e.alt, e.neu) for e in ers] == [("Musterhau", "Musterau")]


def test_mehrere_woerter_mit_fuellwort_am_anfang():
    text, _ = korrigiere("Drehleiter steht am Rhein vor dem Haupteingang.", NAMEN)
    assert text == "Drehleiter steht Am Rain vor dem Haupteingang."


def test_bekannter_name_bleibt_unangetastet():
    text, ers = korrigiere("Glutnester am Mühlweg.", NAMEN)
    assert text == "Glutnester am Mühlweg." and ers == []


def test_fachbegriffe_und_fuellwoerter_werden_nie_ersetzt():
    text, ers = korrigiere("Ölspur auf der Straße, Nachalarmierung erfolgt.", NAMEN + ["Ölspurweg", "Aufder"])
    assert ers == []


def test_ohne_eindeutigen_kandidaten_keine_ersetzung():
    text, ers = korrigiere("Kräfte nach Musterhau.", ["Musterau", "Musterhaue"])
    assert ers == []


@pytest.mark.parametrize("skript", sorted(p.name for p in Path(__file__).resolve().parent.glob("*.py")))
def test_skripte_des_benchmarks_lassen_sich_uebersetzen(skript):
    # Die Skripte laufen sonst in keinem Test, ein Syntaxfehler fiele erst bei der nächsten Messung auf.
    pfad = Path(__file__).resolve().parent / skript
    compile(pfad.read_text(encoding="utf-8"), str(pfad), "exec")


def test_saetze_aus_dem_lokalen_ordner_werden_dazugeladen(tmp_path, monkeypatch):
    import common

    monkeypatch.setattr(common, "LOKAL_DIR", tmp_path)
    ohne = common.load_samples()
    assert "zz01" not in ohne
    (tmp_path / "samples.yaml").write_text('- {id: zz01, field: inhalt, text: "Kräfte nach Musterau."}\n',
                                           encoding="utf-8")
    mit = common.load_samples()
    assert mit["zz01"]["text"] == "Kräfte nach Musterau."
    assert set(ohne) < set(mit)
