"""Smoke-Test mit WebKit-Engine und iPhone-Maßen. Ersetzt kein echtes iPhone, findet aber grobe Safari-Fehler.

Unter Linux braucht WebKit Systembibliotheken: sudo .venv/bin/playwright install-deps webkit
"""

import os
from pathlib import Path

import pytest
from playwright.sync_api import Error, expect

from tests.ui.conftest import IPHONE, anmelden, jpeg, sende_text

pytestmark = pytest.mark.ui


def _ohne_snap_umgebung() -> dict[str, str]:
    """VS Code als Snap vererbt seine Bibliothekspfade ans Terminal, daran scheitert der Netzwerkprozess von WebKit."""
    umgebung = dict(os.environ)
    for name, original in os.environ.items():
        if name.endswith("_VSCODE_SNAP_ORIG"):
            ziel = name.removesuffix("_VSCODE_SNAP_ORIG")
            if original:
                umgebung[ziel] = original
            else:
                umgebung.pop(ziel, None)
    return umgebung


@pytest.fixture(scope="module")
def webkit(playwright):
    try:
        browser = playwright.webkit.launch(env=_ohne_snap_umgebung())
    except Error as exc:
        if os.environ.get("CI"):
            raise  # In der CI ist WebKit installiert. Ein stilles Überspringen fiele dort niemandem auf.
        pytest.skip(f"WebKit nicht startbar: {exc.message.splitlines()[0]}")
    yield browser
    browser.close()


@pytest.fixture
def iphone(webkit, server, waechter, playwright):
    contexts = []

    def oeffnen(profil: Path | None = None):
        if profil:
            # Ein flüchtiger WebKit-Kontext von Playwright lehnt Blobs in IndexedDB ab, Safari mit Profil nimmt sie an.
            geraet = {k: v for k, v in playwright.devices[IPHONE].items() if k != "default_browser_type"}
            context = playwright.webkit.launch_persistent_context(
                profil, env=_ohne_snap_umgebung(), base_url=server.url, **geraet
            )
        else:
            context = webkit.new_context(base_url=server.url, **playwright.devices[IPHONE])
        contexts.append(context)
        waechter.beobachte(context, handy=True)
        return context.new_page()

    yield oeffnen
    waechter.abschluss()
    waechter.kontexte.clear()
    for context in contexts:
        context.close()


def test_melden_und_live_mitlesen(iphone):
    """Prüft auch, dass der WebSocket unter der CSP in WebKit durchkommt."""
    beobachter = iphone()
    anmelden(beobachter, "beobachter", "Bea")
    expect(beobachter.get_by_test_id("verbindung")).to_have_text("● live")
    melder = iphone()
    anmelden(melder, "melder", "Max", "EA Brand")
    sende_text(melder, "ELW", "Hallo aus WebKit")
    expect(beobachter.get_by_test_id("nachricht-karte")).to_contain_text("Hallo aus WebKit")


def test_offline_sammeln_mit_foto_und_von_hand_senden(iphone, tmp_path, waechter):
    """Blobs in IndexedDB und die Rückkehr der Verbindung unter WebKit (Safari)."""
    waechter.erlaube(r"Load failed|Fetch API cannot load|ERR_FAILED")
    beobachter = iphone()
    anmelden(beobachter, "beobachter", "Bea")
    expect(beobachter.get_by_test_id("verbindung")).to_have_text("● live")
    melder = iphone(tmp_path / "profil")
    anmelden(melder, "melder", "Max", "EA Brand")

    def abbrechen(route):
        route.abort()

    melder.context.route("**/api/**", abbrechen)
    melder.evaluate("window.dispatchEvent(new Event('offline'))")
    expect(melder.get_by_test_id("offline-leiste")).to_be_visible()
    melder.get_by_label("An", exact=True).fill("ELW")
    melder.get_by_label("Inhalt", exact=True).fill("Aus dem Funkloch")
    melder.set_input_files("input[type=file]", jpeg(tmp_path / "lage.jpg"))
    expect(melder.get_by_test_id("foto-kachel").locator("img")).to_be_visible()
    melder.get_by_role("button", name="Absenden").click()
    expect(melder.get_by_test_id("puffer-eintrag")).to_contain_text("1 Foto")
    expect(beobachter.get_by_test_id("nachricht-karte")).to_have_count(0)

    melder.context.unroute("**/api/**", abbrechen)
    melder.evaluate("window.dispatchEvent(new Event('online'))")
    expect(melder.get_by_test_id("offline-leiste")).to_have_count(0)
    expect(beobachter.get_by_test_id("nachricht-karte")).to_have_count(0)  # von selbst geht nichts raus
    melder.get_by_test_id("puffer-eintrag").get_by_role("button", name="Öffnen").click()
    expect(melder.get_by_test_id("foto-kachel").locator("img")).to_be_visible()
    melder.get_by_role("button", name="Absenden").click()
    expect(beobachter.get_by_test_id("nachricht-karte")).to_contain_text("Aus dem Funkloch")
    expect(melder.get_by_test_id("puffer-eintrag")).to_have_count(0)


def test_seite_startet_ohne_verbindung_aus_dem_cache_des_service_workers(iphone, waechter):
    """Der Service Worker unter WebKit (Safari): Nach einmaligem Laden öffnet sich die Seite auch ohne Netz."""
    # WebKit meldet die scheiternde Prüfung beim ELW manchmal als Fehler der Seite, nur mit dem Rest der Meldung
    waechter.erlaube(
        r"Load failed|Fetch API cannot load|ERR_FAILED|WebKit encountered an internal error|/api/health due to access control checks"
    )
    melder = iphone()
    anmelden(melder, "melder", "Max", "EA Brand")
    melder.wait_for_function("navigator.serviceWorker.ready.then((r) => !!r.active)")
    melder.reload()
    melder.wait_for_function("!!navigator.serviceWorker.controller")
    expect(melder.locator("header.top .wer")).to_have_text("EA Brand · Max")

    melder.context.set_offline(True)
    melder.reload()
    expect(melder.locator("header.top .wer")).to_have_text("Offline · EA Brand · Max")
    melder.get_by_label("An", exact=True).fill("ELW")
    melder.get_by_label("Inhalt", exact=True).fill("Aus dem Cache gestartet")
    melder.get_by_role("button", name="Absenden").click()
    expect(melder.get_by_test_id("puffer-eintrag")).to_contain_text("Nicht gesendet")

    beobachter = iphone()
    anmelden(beobachter, "beobachter", "Bea")
    expect(beobachter.get_by_test_id("verbindung")).to_have_text("● live")
    melder.context.set_offline(False)
    melder.evaluate("window.dispatchEvent(new Event('online'))")
    expect(melder.locator("header.top .wer")).to_have_text("EA Brand · Max")  # vom Server bestätigt
    expect(beobachter.get_by_test_id("nachricht-karte")).to_have_count(0)  # von selbst geht nichts raus
    melder.get_by_test_id("puffer-eintrag").get_by_role("button", name="Öffnen").click()
    melder.get_by_role("button", name="Absenden").click()
    expect(beobachter.get_by_test_id("nachricht-karte")).to_contain_text("Aus dem Cache gestartet")
    expect(melder.get_by_test_id("puffer-eintrag")).to_have_count(0)
