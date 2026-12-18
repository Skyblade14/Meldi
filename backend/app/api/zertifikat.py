"""Root-Zertifikat der lokalen CA für die Handys. Ohne Anmeldung: Es ist öffentlich, und vor der Installation
sieht das Handy ohnehin nur eine Zertifikatswarnung. Der Schlüssel (root.key) wird nie ausgeliefert."""

from html import escape

from fastapi import APIRouter, HTTPException, Response
from fastapi.responses import HTMLResponse

from app.config import get_settings
from app.services import ca

router = APIRouter(prefix="/zertifikat", tags=["zertifikat"])

DATEI = "meldi-root.crt"

# Eine Antwort darf nicht veralten: Wechselt die CA, soll das Handy den neuen Fingerabdruck sehen.
KEIN_CACHE = {"Cache-Control": "no-cache"}

SEITE = """<!doctype html>
<html lang="de">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light dark">
<title>Meldi-Zertifikat installieren</title>
<style>
  body { font: 18px/1.5 system-ui, sans-serif; margin: 0 auto; max-width: 40rem; padding: 1rem; }
  h1 { font-size: 1.5rem; }
  h2 { font-size: 1.15rem; margin-top: 1.5rem; }
  code { font-size: 1rem; word-break: break-all; }
  .knopf { display: block; box-sizing: border-box; min-height: 48px; padding: 0.75rem 1rem; margin: 1rem 0;
           border-radius: 8px; background: #b3261e; color: #fff; text-align: center; text-decoration: none;
           font-weight: 600; }
  .hinweis { opacity: 0.8; font-size: 1rem; }
</style>
</head>
<body>
<h1>Meldi-Zertifikat installieren</h1>
<p>Einmal je Handy. Danach öffnet sich der Melder ohne Warnung.</p>
<p>Fingerabdruck (SHA-256):<br><code data-testid="fingerabdruck">@@FINGERABDRUCK@@</code></p>
<a class="knopf" href="/zertifikat/@@DATEI@@">Zertifikat laden</a>

<h2>Android</h2>
<ol>
  <li>Zertifikat laden.</li>
  <li>Einstellungen, Sicherheit, Weitere Sicherheitseinstellungen, Verschlüsselung und Anmeldedaten,
      Zertifikat installieren, CA-Zertifikat.</li>
  <li>Warnung mit „Trotzdem installieren“ bestätigen und die Datei @@DATEI@@ auswählen.</li>
</ol>

<h2>iPhone</h2>
<ol>
  <li>Zertifikat laden und „Zulassen“ wählen.</li>
  <li>Einstellungen, oben „Profil geladen“, Installieren.</li>
  <li>Einstellungen, Allgemein, Info, Zertifikatsvertrauenseinstellungen: Vollständiges Vertrauen für das
      Meldi-Zertifikat einschalten.</li>
</ol>

<h2>Firefox unter Android</h2>
<ol>
  <li>Zertifikat wie unter Android installieren.</li>
  <li>In Firefox: Einstellungen, Über Firefox, fünfmal auf das Logo tippen.</li>
  <li>Zurück in den Einstellungen: Secret Settings, „Use third party CA certificates“ einschalten.</li>
</ol>

<p class="hinweis">Zum Vergleich: Der Fingerabdruck muss mit dem auf dem ausgedruckten Code bzw. in der ELW-Ansicht unter „Zugang“ übereinstimmen.</p>
<p>Danach: Zurück zum QR-Code des Melders, scannen und anmelden.</p>
</body>
</html>
"""


def _lade() -> ca.RootZertifikat:
    try:
        return ca.lade_root(get_settings().ca_root)
    except ca.KeinZertifikat as fehler:
        raise HTTPException(404, str(fehler)) from fehler


@router.get("", response_class=HTMLResponse)
def anleitung() -> HTMLResponse:
    root = _lade()
    # Kein str.format: Das CSS enthält geschweifte Klammern.
    html = SEITE.replace("@@FINGERABDRUCK@@", escape(root.fingerabdruck)).replace("@@DATEI@@", DATEI)
    return HTMLResponse(html, headers=KEIN_CACHE)


@router.get(f"/{DATEI}")
def zertifikat_datei() -> Response:
    return Response(
        _lade().daten,
        media_type="application/x-x509-ca-cert",
        headers={"Content-Disposition": f'attachment; filename="{DATEI}"', **KEIN_CACHE},
    )
