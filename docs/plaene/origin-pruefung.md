# Plan: Ändernde Anfragen nur von Meldi selbst (Paket 3)

Stand: 22.12.2026 · Heikel: ja (`api/deps.py`, `main.py`) · Prüfstufe: voll **und** mutation

## Ziel (Kontext)

Das Sitzungs-Cookie ist `SameSite=Strict`. Das hält fremde Domains ab, aber nicht andere Dienste derselben Domain
(`cloud.beispiel.org` neben `meldi.beispiel.org`). Ist so ein Dienst kompromittiert und im Browser des ELW offen, kann er
mit der gültigen Anmeldung Anfragen auslösen, im schlimmsten Fall `POST /api/zugang/{rolle}/ersetzen`: Wer mit dem alten Code
angemeldet ist, fliegt raus. PR #65 schließt das nur für den Live-Kanal.

Danach lehnt der Server jede ändernde Anfrage ab, die eine fremde Seite im Browser auslöst. Das gilt an einer Stelle für
alle Endpunkte, auch für künftige. Für die eigenen Seiten ändert sich nichts.

## Kein Ziel

- Live-Kanal: Seine Prüfung aus #65 (Regeln, Log, Code 1008) bleibt unverändert.
- Lesende Anfragen (GET, HEAD, OPTIONS). Fremde Seiten können die Antwort nicht lesen, und Links zu Meldi müssen weiter gehen.
- CORS, CSRF-Token, `Referrer-Policy`, Cookie-Attribute, Frontend-Code.
- Obergrenze für vorläufige Uploads (Sitzung „planner“).

## Messung (22.12.2026, Wegwerf-Server, Seite mit `Referrer-Policy: no-referrer` wie bei Meldi)

| Anfrage | Chromium 160 | WebKit 27.2 |
|---|---|---|
| eigene Seite, `fetch` POST/PUT (leer, JSON, Multipart) | `Origin` echt, `Sec-Fetch-Site: same-origin` | ebenso |
| anderer Port desselben Hosts, Formular | `Origin: null`, `same-site` | `Origin: null`, `same-site` |
| anderer Port desselben Hosts, `fetch` `no-cors` | `Origin` echt, `same-site` | `Origin: null`, `same-site` |

Das `SameSite=Strict`-Cookie ging beim fremden Formular in Chromium mit. Firefox und Safari vor 16.4 sind nicht gemessen.

## Entscheidungen

- **`Sec-Fetch-Site` zuerst, `Origin` nur als Ersatz** (Nutzer, 22.12.): Der Browser setzt den Header selbst, Skripte können ihn nicht
  fälschen, und er hängt weder vom Host-Header noch von `MELDI_ADRESSE` ab. Ein falsch eingestellter Proxy sperrt so niemanden aus.
- **Nur `same-origin` gilt**, auch `none` nicht: Meldi ändert Daten nur per `fetch` von der eigenen Seite.
- **Ist `Sec-Fetch-Site` da, entscheidet er allein.** Ein passender `Origin` hebt eine Ablehnung nicht auf und umgekehrt.
- **Fehlt er, gilt `eigene_herkunft()` aus #65** (alte Browser, Aufruf ohne HTTPS).
- **`Origin: null` wird dann abgelehnt** (Nutzer, 22.12.): Fremde Formulare kommen genau so an. Restrisiko: Sendet ein iPhone vor iOS 16.4
  bei Meldi selbst `null`, scheitert dort schon die Anmeldung, mit klarer Meldung.
- **Fehlen beide, ist die Anfrage erlaubt**: Kein aktueller Browser lässt bei POST/PUT beide weg. So kommen nur Programme ohne fremdes Cookie (Tests, Skripte).
- **In der Middleware statt als Dependency**: FastAPI liest den Body vor den Dependencies. Nur davor wird ohne Einlesen
  abgelehnt, und neue Endpunkte sind automatisch dabei.
- **In der vorhandenen Middleware `security_headers`** statt in einer zweiten: So trägt auch die Ablehnung CSP und `no-store`, und die Reihenfolge kann niemand vertauschen.
- **403, nicht 401**: 401 behandelt das Frontend als abgelaufene Sitzung.

## Umsetzung

1. **`backend/app/api/deps.py`**
   - `eigene_herkunft()` nimmt `HTTPConnection` (`starlette.requests`, Basis von `Request` und `WebSocket`) statt `WebSocket`. Nur Typ und
     Docstring ändern sich, die Logik nicht.
   - Neu, direkt darunter: `LESENDE_METHODEN`, `FREMDE_ANFRAGE` und `fremde_aenderung()` (siehe Schnittstellen). Der Kommentar erklärt, warum
     `SameSite` nicht reicht und warum `Sec-Fetch-Site` Vorrang hat.
2. **`backend/app/main.py`**, `security_headers` in `create_app`: Vor `call_next` `fremde_aenderung(request)` fragen. Wenn ja, `log.warning` und
   `JSONResponse({"detail": FREMDE_ANFRAGE}, 403)` statt `call_next`. Die Header-Zeilen danach gelten für beide Wege.
3. **Doku**
   - `docs/architecture.md`: Tabelle in 8, Zeile „Session“ (Regel für ändernde Anfragen neben dem Live-Kanal); Absatz „Fehlercodes“ (`403` auch für
     Anfragen fremder Seiten).
   - `site/doku/eigener-proxy.md`, Punkt Host-Header: Bei älteren Browsern hängen auch Anmelden und Senden daran. `Sec-Fetch-Site` und `Origin` nicht entfernen oder ändern.
   - `docs/betrieb.md`, „Anforderungen an den Proxy“: derselbe Hinweis in einem Halbsatz.
   - `CHANGELOG.md` unter „Unveröffentlicht“, `docs/funktionen.md` (siehe unten).

## Schnittstellen

```python
# app/api/deps.py
LESENDE_METHODEN = frozenset({"GET", "HEAD", "OPTIONS"})
FREMDE_ANFRAGE = "Anfrage abgelehnt, sie kommt nicht von Meldi selbst. Am ELW den Reverse Proxy und die Adresse für Handys prüfen"
def eigene_herkunft(verbindung: HTTPConnection) -> bool: ...
def fremde_aenderung(request: Request) -> bool: ...   # True = ablehnen
```

| Methode | `Sec-Fetch-Site` | `Origin` | Ergebnis |
|---|---|---|---|
| GET, HEAD, OPTIONS | egal | egal | durchlassen |
| alle anderen | genau `same-origin` | egal | durchlassen |
| alle anderen | anderer Wert, auch `none` oder leer | egal | 403 |
| alle anderen | fehlt | fehlt | durchlassen |
| alle anderen | fehlt | passt zu Host oder `MELDI_ADRESSE` | durchlassen |
| alle anderen | fehlt | passt nicht, `null`, leer, unlesbar | 403 |

- Antwort: `403`, `{"detail": FREMDE_ANFRAGE}`, mit allen Sicherheitsheadern und unter `/api/` mit `Cache-Control: no-store`. Die Meldung endet ohne Punkt,
  weil das Formular „Nicht übermittelt: …. Bitte erneut senden.“ daraus macht.
- Log (WARNING, Logger `meldi`), Werte als `%r` gegen gefälschte Zeilen: `Anfrage abgelehnt: %s %r, Sec-Fetch-Site %r, Origin %r, Host %r` mit Methode und
  `request.url.path` (ohne Query, nie Cookie oder `X-Meldi-Zugang`).

## Akzeptanz

1. Jede ändernde Route aus `MATRIX` antwortet mit `Sec-Fetch-Site: same-site` mit 403 und `FREMDE_ANFRAGE`, für jede Rolle und ohne Anmeldung (nicht 401).
2. Dieselben Routen mit `Sec-Fetch-Site: same-origin` antworten wie ohne den Header (Rechtematrix unverändert).
3. `ersetzen` von fremder Seite als ELW: 403, der Code bleibt derselbe, der Melder bleibt angemeldet.
4. `logout` von fremder Seite: 403, `GET /api/auth/me` danach 200.
5. Foto und Aufnahme als Multipart von fremder Seite: 403, kein vorläufiger Upload, `FakeSTT` nicht aufgerufen.
6. `cross-site`, `none`, leer und `SAME-ORIGIN` ergeben 403, auch wenn der `Origin` passt.
7. `same-origin` geht durch, auch wenn Host und Adresse nicht zum `Origin` passen (Proxy ändert den Host, Adresse falsch eingetragen).
8. Ohne `Sec-Fetch-Site` durchgelassen: Proxy mit unverändertem Host, Proxy ändert Host und Adresse stimmt, `localhost:8000`, `localhost:5173`
   (`npm run dev`), `192.168.8.10:8443` (LAN-Test), kein `Origin`.
9. Ohne `Sec-Fetch-Site` abgelehnt: andere Subdomain, anderer Port, `null`, leer, unlesbar.
10. Lesende Anfragen mit `cross-site` gehen weiter: `GET /api/health` und `GET /api/messages` als ELW ergeben 200.
11. Die Ablehnung liest den Body nicht (0 Bytes abgenommen) und trägt CSP und `no-store`.
12. Eine Ablehnung schreibt genau eine Logzeile im Format oben. Zugangscode und Cookie stehen nicht darin.
13. Browser: Eine Seite auf anderem Port desselben Hosts schickt im Browser des ELW ein Formular an `ersetzen`. Antwort 403, Codes unverändert.
14. Browser: Antwortet der Server beim Absenden mit diesem 403, bleiben Text und Formular stehen, die Meldung erscheint, kein Wechsel zur Anmeldung. Nach dem
    Neuladen ist die Nachricht noch auf dem Handy.
15. Alle bestehenden Tests zum Live-Kanal laufen unverändert.

## Tests

### Integration und UI (schreibt der Tester)

`backend/tests/test_rechte.py` (dort, damit die Mutationstests sie sehen), neuer Abschnitt „Herkunft ändernder Anfragen“:

- `test_aendernde_endpunkte_lehnen_fremde_seiten_ab` (1): parametrisiert über **alle Einträge aus `MATRIX` außer GET** und alle Rollen. Neue Endpunkte sind so
  automatisch dabei, denn `test_jeder_endpunkt_steht_in_der_matrix` erzwingt den Eintrag. Dazu prüfen, dass die Liste nicht leer ist.
- `test_aendernde_endpunkte_von_der_eigenen_seite` (2), `test_fremde_seite_ersetzt_keinen_code` (3), `test_fremde_seite_meldet_niemanden_ab` (4),
  `test_fremde_seite_laedt_nichts_hoch` (5)
- `test_sec_fetch_site_entscheidet_allein` (6, 7), `test_ohne_sec_fetch_site_gilt_die_herkunft` (8, 9): Header über den vorhandenen Helfer `_herkunft(monkeypatch, …)`
- `test_lesen_geht_von_ueberall` (10), `test_abgelehnte_aenderung_steht_im_log` (12)

`backend/tests/test_ueberlast.py`: `test_fremde_seite_wird_ohne_lesen_abgelehnt` (11, Body) mit `rohe_anfrage`. `backend/tests/test_regeln.py`:
`test_ablehnung_fremder_seiten_traegt_sicherheitsheader` (11, Header).

UI:

- `ui/test_zugang.py::test_fremde_seite_derselben_domain_ersetzt_keinen_code` (13): **eigener Browser-Kontext ohne `waechter`**, weil er fremde
  Adressen als Verstoß meldet, eine Meldi-Seite ist nicht beteiligt. Anmelden über `context.request.post("/api/auth/login")` (setzt das Cookie). Die fremde
  Seite liefert `page.route("http://127.0.0.1:9/**", …fulfill…)` mit einem Formular auf `<server>/api/zugang/melder/ersetzen`, Klick in
  `expect_navigation()`, Status 403, Code in der Datenbank unverändert. In Chromium ausprobiert, das Cookie geht mit. `fetch` statt Formular blockiert Chromium dort selbst.
- `ui/test_melden.py::test_abgelehnte_nachricht_bleibt_auf_dem_handy` (14): 403 für `POST /api/messages` per `page.route`, `waechter.erlaube(...)` und
  `waechter.erwarte_puffer()`. Dieser Test ist **von Anfang an grün**: Er hält vorhandenes Verhalten fest.

### Unit (schreibt die Umsetzung)

`backend/tests/test_rechte.py`: `test_fremde_aenderung` direkt an der Funktion, je Methode (GET, HEAD, OPTIONS, POST, PUT, PATCH, DELETE), für überlebende Mutanten.

## Funktionskatalog

Abschnitt „Rechte und Datenschutz“, nach dem Eintrag zum Live-Kanal:

> Ändern (Senden, Hochladen, Status, Code ersetzen, An- und Abmelden) geht nur von Meldi selbst, nicht von anderen Diensten derselben Domain. Ein falsch
> eingestellter Reverse Proxy sperrt aktuelle Browser dabei nicht aus. Eine abgelehnte Nachricht bleibt auf dem Handy · (alle Tests von oben)

## Prüfen

- `python tools/regression.py voll`, dann `mutation` (Schwelle `deps.py` 90, nie senken), `python tools/testschutz.py`.
- Von Hand: `npm run dev` gegen den Server auf :8000, anmelden, Nachricht mit Foto senden, Code ersetzen, abmelden.
- Vor dem nächsten Einsatz einmal mit einem echten iPhone und Android über den echten Proxy anmelden und senden (Nutzer).

## Stolperfallen

- PR #65 ist seit 22.12.2026 auf `origin/main`, mit `eigene_herkunft()` und ihren Tests. Vor dem Branch `git fetch`, das lokale `main` kann älter sein.
- `TestClient` und `context.request` senden weder `Origin` noch `Sec-Fetch-Site`, bestehende Tests bleiben deshalb gültig. Schlägt einer fehl, ist der Code verdächtig.
- Eine zu große `Content-Length` lehnt FastAPI je nach Grenze schon vor der Middleware mit 413 ab. Für Test 11 eine Größe unter der Grenze wählen.
- Die bestehenden Tests rufen `eigene_herkunft` mit `SimpleNamespace(headers=…)` auf: nur `headers` benutzen, kein `isinstance`.
- Bei einem 403 zur Anmeldung zeigt `LoginForm.vue` „Bitte den QR-Code im ELW scannen“ und darunter die Meldung. Das ist hingenommen.
- Bei 403 verwirft `RecordButton.vue` eine gerade gesprochene Aufnahme. Das ist hingenommen: Die Anmeldung durchläuft dieselbe Prüfung und scheitert vorher.
- Konflikte mit der Sitzung „planner“ (Upload-Obergrenze) sind nur in `CHANGELOG.md`, `docs/funktionen.md` und `docs/architecture.md` zu erwarten: beide Seiten behalten.

## Änderungen während der Umsetzung
