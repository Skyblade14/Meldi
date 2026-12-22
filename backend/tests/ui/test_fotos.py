import shutil

import pytest
from PIL import Image
from playwright.sync_api import expect

from app.config import get_settings
from app.db import new_session
from app.models import Nachricht
from app.services import ablage
from tests.ui.conftest import PUFFER_JS, jpeg, warte_bis

pytestmark = pytest.mark.ui

FOTO_INPUT = "input[type=file]"


def kacheln(page):
    return page.get_by_test_id("foto-kachel")


def absenden(page):
    return page.get_by_role("button", name="Absenden")


def fuelle_text(page) -> None:
    page.get_by_label("An", exact=True).fill("ELW")
    page.get_by_label("Inhalt", exact=True).fill("Lagebild")


def warte_auf_upload(page) -> None:
    expect(page.locator(".fotos .status")).to_have_count(0)


def gespeichert() -> tuple[Nachricht, list]:
    with new_session() as db:
        n = db.query(Nachricht).one()
        fotos = [a for a in n.anhaenge if a.art == "foto"]
    return n, fotos


def bild_aus_ablage(n, anhang) -> Image.Image:
    return Image.open(get_settings().ablage_root / n.ablage_ordner / anhang.dateiname)


def test_gps_kommt_an_und_grosse_fotos_werden_verkleinert(melder_seite, tmp_path):
    fuelle_text(melder_seite)
    melder_seite.set_input_files(FOTO_INPUT, jpeg(tmp_path / "gross.jpg", 4000, 3000, gps=True))
    warte_auf_upload(melder_seite)
    absenden(melder_seite).click()
    expect(melder_seite.get_by_role("status")).to_contain_text("Nr. 1")
    n, fotos = gespeichert()
    assert len(fotos) == 1
    assert fotos[0].meta["gps"] == pytest.approx({"lat": 52.52, "lon": 13.405})
    assert bild_aus_ablage(n, fotos[0]).size == (2560, 1920)


def test_hochkant_foto_wird_gedreht(melder_seite, tmp_path):
    fuelle_text(melder_seite)
    melder_seite.set_input_files(FOTO_INPUT, jpeg(tmp_path / "hoch.jpg", 800, 600, orientierung=6))
    warte_auf_upload(melder_seite)
    absenden(melder_seite).click()
    expect(melder_seite.get_by_role("status")).to_contain_text("Nr. 1")
    n, fotos = gespeichert()
    assert bild_aus_ablage(n, fotos[0]).size == (600, 800)


def test_limit_von_fuenf_fotos(melder_seite, tmp_path, waechter):
    waechter.erwarte_puffer()  # der Entwurf im Formular bleibt im Puffer
    for i in range(5):
        melder_seite.set_input_files(FOTO_INPUT, jpeg(tmp_path / f"{i}.jpg", 100, 100))
        expect(kacheln(melder_seite)).to_have_count(i + 1)
        warte_auf_upload(melder_seite)
    expect(melder_seite.get_by_role("button", name="Foto aufnehmen")).to_have_count(0)
    expect(melder_seite.get_by_text("(5/5)")).to_be_visible()


def test_kaputte_datei_zeigt_den_grund_am_knopf(melder_seite, tmp_path):
    kaputt = tmp_path / "kaputt.jpg"
    kaputt.write_bytes(b"das ist kein jpeg")
    fuelle_text(melder_seite)
    melder_seite.set_input_files(FOTO_INPUT, kaputt)
    expect(melder_seite.get_by_text("Foto nicht lesbar")).to_be_visible()
    expect(absenden(melder_seite)).to_be_disabled()
    expect(melder_seite.get_by_text("Fehlerhaftes Foto entfernen")).to_be_visible()
    melder_seite.get_by_role("button", name="Foto entfernen").click()
    expect(absenden(melder_seite)).to_be_enabled()
    expect(melder_seite.get_by_text("Fehlerhaftes Foto entfernen")).to_have_count(0)
    absenden(melder_seite).click()
    expect(melder_seite.get_by_role("status")).to_contain_text("Nr. 1")


def test_upload_fehler_mit_erneut(melder_seite, tmp_path, waechter):
    # Ohne Antwort des ELW bleibt das Foto stumm im Puffer (test_offline.py). Eine Absage des Servers zeigt der Knopf.
    waechter.erlaube("status of 503")
    melder_seite.route("**/api/uploads/foto", lambda r: r.fulfill(status=503, json={"detail": "ELW überlastet"}), times=1)
    fuelle_text(melder_seite)
    melder_seite.set_input_files(FOTO_INPUT, jpeg(tmp_path / "a.jpg"))
    erneut = melder_seite.get_by_role("button", name="erneut")
    expect(erneut).to_be_visible()
    expect(absenden(melder_seite)).to_be_disabled()
    erneut.click()
    warte_auf_upload(melder_seite)
    expect(absenden(melder_seite)).to_be_enabled()
    absenden(melder_seite).click()
    expect(melder_seite.get_by_role("status")).to_contain_text("Nr. 1")
    assert len(gespeichert()[1]) == 1


def halte_upload(page) -> list:
    gehalten: list = []
    page.route("**/api/uploads/foto", lambda route: gehalten.append(route))
    return gehalten


def test_absenden_gesperrt_solange_ein_foto_laedt(melder_seite, tmp_path, waechter):
    waechter.erwarte_puffer()  # der Entwurf im Formular bleibt im Puffer
    gehalten = halte_upload(melder_seite)
    fuelle_text(melder_seite)
    melder_seite.set_input_files(FOTO_INPUT, jpeg(tmp_path / "a.jpg"))
    expect(melder_seite.get_by_text("lädt …")).to_be_visible()
    expect(absenden(melder_seite)).to_be_disabled()
    expect(melder_seite.get_by_text("Foto wird noch hochgeladen")).to_be_visible()
    warte_bis(melder_seite, lambda: gehalten)
    gehalten[0].continue_()
    warte_auf_upload(melder_seite)
    expect(absenden(melder_seite)).to_be_enabled()


def test_entfernen_waehrend_des_uploads(melder_seite, tmp_path):
    gehalten = halte_upload(melder_seite)
    fuelle_text(melder_seite)
    melder_seite.set_input_files(FOTO_INPUT, jpeg(tmp_path / "a.jpg"))
    warte_bis(melder_seite, lambda: gehalten)
    melder_seite.get_by_role("button", name="Foto entfernen").click()
    expect(kacheln(melder_seite)).to_have_count(0)
    gehalten[0].continue_()
    absenden(melder_seite).click()
    expect(melder_seite.get_by_role("status")).to_contain_text("Nr. 1")
    assert gespeichert()[1] == []


# --- Voller Speicher im ELW ---

SPEICHER_VOLL = "Speicher im ELW voll"
NICHT_UEBERMITTELT = (
    "Nicht übermittelt: Speicher im ELW voll. Bitte erst andere offene Nachrichten senden, es später erneut versuchen "
    "oder nur den Text ohne Anhänge senden."
)


def freier_platz(monkeypatch, gigabyte: float) -> None:
    """Was der ELW als frei misst. Die echte Platte wird nie gefüllt."""
    frei = int(gigabyte * 1024**3)
    monkeypatch.setattr(ablage, "freier_platz", lambda _pfad: (frei, 500 * 1024**3), raising=False)


def lade_neu_und_oeffne_den_entwurf(page) -> None:
    warte_bis(page, lambda: page.evaluate(PUFFER_JS) == 1)
    page.reload()
    eintrag = page.get_by_test_id("puffer-eintrag")
    expect(eintrag).to_contain_text("1 Foto")
    eintrag.get_by_role("button", name="Öffnen").click()
    expect(page.get_by_label("An", exact=True)).to_have_value("ELW")
    expect(page.get_by_label("Inhalt", exact=True)).to_have_value("Lagebild")
    expect(kacheln(page).locator("img")).to_be_visible()


def pruefe_abgelehnte_kachel(page) -> None:
    expect(kacheln(page)).to_contain_text(SPEICHER_VOLL)
    expect(kacheln(page).get_by_role("button", name="erneut")).to_be_visible()


def sende_mit_erneut_und_pruefe(page) -> None:
    kacheln(page).get_by_role("button", name="erneut").click()
    warte_auf_upload(page)
    absenden(page).click()
    expect(page.get_by_role("status")).to_contain_text("Nr. 1")
    n, fotos = gespeichert()
    assert n.inhalt == "Lagebild"
    assert len(fotos) == 1
    assert bild_aus_ablage(n, fotos[0]).size == (800, 600)


def test_foto_bei_vollem_speicher_bleibt_auf_dem_handy_und_kommt_spaeter_an(
    melder_seite, tmp_path, waechter, monkeypatch
):
    waechter.erlaube("status of 507")
    freier_platz(monkeypatch, 0.5)
    fuelle_text(melder_seite)
    melder_seite.set_input_files(FOTO_INPUT, jpeg(tmp_path / "a.jpg"))
    pruefe_abgelehnte_kachel(melder_seite)

    lade_neu_und_oeffne_den_entwurf(melder_seite)
    pruefe_abgelehnte_kachel(melder_seite)  # beim Öffnen erneut versucht und wieder abgelehnt

    freier_platz(monkeypatch, 100)
    sende_mit_erneut_und_pruefe(melder_seite)


def test_absenden_bei_vollem_speicher_nennt_den_grund_und_behaelt_text_und_foto(
    melder_seite, tmp_path, waechter, monkeypatch
):
    """Das Foto war schon oben, der ELW hat es nicht mehr (Neustart) und inzwischen keinen Platz, es neu anzunehmen."""
    waechter.erlaube("status of 409")
    waechter.erlaube("status of 507")
    freier_platz(monkeypatch, 100)
    fuelle_text(melder_seite)
    melder_seite.set_input_files(FOTO_INPUT, jpeg(tmp_path / "a.jpg"))
    expect(kacheln(melder_seite).locator("img")).to_be_visible()
    warte_bis(melder_seite, lambda: list(get_settings().vorlaeufig_dir.rglob("*.json")))
    warte_auf_upload(melder_seite)
    shutil.rmtree(get_settings().vorlaeufig_dir)  # wie beim Serverstart
    freier_platz(monkeypatch, 0.5)

    absenden(melder_seite).click()
    expect(melder_seite.get_by_text(NICHT_UEBERMITTELT, exact=True)).to_be_visible()
    expect(melder_seite.get_by_label("Inhalt", exact=True)).to_have_value("Lagebild")
    expect(kacheln(melder_seite).locator("img")).to_be_visible()
    with new_session() as db:
        assert db.query(Nachricht).count() == 0  # nicht ohne das Foto angekommen

    lade_neu_und_oeffne_den_entwurf(melder_seite)
    pruefe_abgelehnte_kachel(melder_seite)
    freier_platz(monkeypatch, 100)
    sende_mit_erneut_und_pruefe(melder_seite)
