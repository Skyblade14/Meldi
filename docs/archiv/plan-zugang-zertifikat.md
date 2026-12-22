# Umsetzungsplan: Zugang per QR-Code und Zertifikat über deSEC

> **Überholt durch [`plan-nur-http.md`](plan-nur-http.md).** Meldi spricht nur HTTP, HTTPS macht ein Reverse Proxy des Betreibers. Caddy, deSEC, lego und die lokale CA sind entfallen. Der Plan bleibt als Verlauf.

Stand: 29.11.2026 · Grundlage: [konzept-fernzugriff.md](../konzept-fernzugriff.md), Schritte 1 und 2 · Für die Umsetzung
in einer neuen Session. Vorher `CLAUDE.md` lesen, die Regeln dort gelten unverändert.

Zwei getrennte Pakete, je ein eigener Branch und Pull Request, **Teil A zuerst**. Vor jedem Merge
`python tools/regression.py voll`. Beide Teile funktionieren ohne Fernzugriff über Mobilfunk. Teil A ersetzt außerdem die freie Rollenwahl
durch eine echte Zugangsprüfung.

---

## Teil A: Zugang per QR-Code

> **Umgesetzt** (Branch `feature/zugang-qr`). Abweichungen vom Plan: Während der Sperre nach zu vielen Fehlversuchen
> kommen gültige Codes weiter durch, nur falsche bekommen `429`. Sonst könnte jedes Gerät im Netz die Anmeldung für
> alle blockieren. Außerdem übernimmt die App einen Code auch bei schon offener Seite (`hashchange`), weil ein zweiter
> Scan mit demselben Pfad die Seite nicht neu lädt.

### A.1 Verhalten

- Jeder Einsatz hat **drei Zugangscodes**, je einen für `melder`, `beobachter` und `elw`. Ein Code besteht aus 128 Bit
  Zufall (`secrets.token_urlsafe(16)`, 22 Zeichen).
- **Rechte je Code:** Der Melder-Code erlaubt nur die Anmeldung als `melder`, der Beobachter-Code nur als
  `beobachter`. Der ELW-Code erlaubt alle drei Rollen.
- **QR-Adresse je Rolle:** `<adresse>/melder/#z=<code>`, `<adresse>/beobachter/#z=<code>`, `<adresse>/elw/#z=<code>`.
  Das Fragment schickt der Browser nie an den Server.
- **Ohne gültigen Code keine Anmeldung.** Statt des Formulars erscheint „Bitte den QR-Code im ELW scannen“.
- **Nach dem Einsatz verfallen die Codes:** Sie gehören zum Einsatz, ein neuer Einsatz bekommt neue.
- **Code ersetzen:** Das ELW kann jeden Code ersetzen. Alle Anmeldungen, die mit dem alten Code entstanden sind,
  enden sofort, außer der eigenen.
- **Code auf dem Handy:** Die App liest den Code beim Laden aus dem Fragment, entfernt das Fragment
  (`history.replaceState`) und hält den Code **nur im Arbeitsspeicher der Seite**. Damit gelingt die Neuanmeldung nach
  Ablauf der Sitzung ohne neuen Scan, und der eingegebene Text bleibt erhalten. Nie in `localStorage`,
  `sessionStorage` oder IndexedDB. Neuladen ohne gültige Sitzung heißt: neu scannen.
- **Weitergeben:** Melder und ELW können den Melder-QR auf dem eigenen Bildschirm zeigen. Beobachter- und ELW-QR zeigt
  nur die ELW-Ansicht.
- **Startfenster:** Es zeigt den Melder-QR, und „Im Browser öffnen“ öffnet die ELW-Ansicht gleich mit dem ELW-Code.

### A.2 Datenmodell (Migration `0006`)

Neue Tabelle `zugang`:

| Spalte | Typ | Hinweis |
|---|---|---|
| `id` | int PK | |
| `einsatz_id` | FK `einsatz.id` | |
| `rolle` | `str_enum(Rolle)` | |
| `code` | `String(64)` | Klartext. Das ELW muss den QR jederzeit wieder anzeigen können, die Daten liegen ohnehin auf demselben Rechner. Kommentar im Modell, warum nicht gehasht. |
| `erstellt_at` | `UTCDateTime` | |
| `ersetzt_at` | `UTCDateTime`, nullable | gesetzt = ungültig |
| `ersetzt_von_anmeldung_id` | FK `anmeldung.id`, nullable | wer ersetzt hat. Bleibt als Nachweis stehen, wird nie gelöscht. |

- Eindeutig: höchstens ein aktiver Code je `(einsatz_id, rolle)`, als partieller Index auf `ersetzt_at IS NULL`
  (SQLite kann das).
- `anmeldung` bekommt `zugang_id` (FK `zugang.id`, nullable für Altbestand). Damit lassen sich beim Ersetzen genau die
  Anmeldungen beenden, die mit dem alten Code entstanden sind.
- Die Migration **beendet alle offenen Anmeldungen** (`abgemeldet_at = jetzt`). Nach dem Update braucht jede Anmeldung
  einen Code. Die Codes selbst erzeugt die Migration nicht (keine Geheimnisse in Migrationen), siehe A.3.
- `anmeldung` per `batch_alter_table`: Fremdschlüssel beachten (`test_migrations.py` prüft Upgrade und Downgrade mit
  Daten). `audit_event` wird nicht angefasst, die Trigger bleiben.
- Modell in `app/models/zugang.py`, Export in `app/models/__init__.py`.

### A.3 Backend

**`app/services/zugang_service.py`** (neu, Fachlogik):

- `sicherstellen(db, einsatz) -> dict[Rolle, Zugang]`: legt fehlende aktive Codes an. Aufruf in `seed.neuer_einsatz`
  und in `main._einsatz_vorbereiten`, damit auch alte Einsatz-Datenbanken Codes bekommen.
- `pruefen(db, code, rolle) -> Zugang`: aktiver Einsatz, aktiver Code, Vergleich per `secrets.compare_digest` gegen
  die drei aktiven Codes. Prüft, ob der Code die Rolle erlaubt. Sonst `ZugangError`.
- `ersetzen(db, einsatz, rolle, durch: Anmeldung) -> tuple[Zugang, list[int]]`: alten Code als ersetzt markieren, neuen
  anlegen, alle Anmeldungen mit `zugang_id` des alten Codes außer `durch` beenden (wie `auth_service.logout`, also auch
  `ablage.verwerfen`). Gibt die beendeten Anmeldungs-IDs zurück, damit die API sie über
  `notifier.trenne_anmeldung` trennt. Logeintrag (`log.warning`) mit Rolle und Namen, nie mit Code.
- `links(zugaenge, adresse) -> dict[Rolle, str]`
- **Fehlversuche:** global, im Speicher, z.B. höchstens 20 falsche Codes pro Minute, danach `429` für 60 s und
  `log.warning`. Global statt je IP, weil der Server hinter Caddy und dem späteren Relay für den Mobilfunk die Client-IP nicht ohne Weiteres kennt. Bei
  128 Bit ist Raten ohnehin aussichtslos, die Grenze macht Angriffe vor allem im Log sichtbar.

**`auth_service.login`** bekommt `zugang: Zugang | None = None` und schreibt `zugang_id`. Die Prüfung passiert in der
API über `zugang_service.pruefen`. So bleiben die Hilfen in den UI-Tests (`erzeuge_nachrichten`) unverändert
nutzbar.

**API:**

| Methode & Pfad | Rolle | Zweck |
|---|---|---|
| `POST /api/auth/login` | – | `LoginRequest` bekommt `zugang: str` (Pflicht, max. 64). Falscher oder ersetzter Code ergibt `403` „Zugangscode ungültig oder ersetzt. Bitte den QR-Code im ELW neu scannen.“ Kein `401`, weil `api.ts` das als abgelaufene Sitzung behandelt. |
| `GET /api/auth/funktionen` | angemeldet **oder** gültiger Code im Header `X-Meldi-Zugang` | sonst `401`. Header statt Query, damit der Code nie in Zugriffslogs landet. |
| `GET /api/zugang` | elw, melder | Links, die die Rolle weitergeben darf: ELW alle drei, Melder nur `melder`, je `{rolle, link, erstellt_at}` |
| `GET /api/zugang/{rolle}/qr.svg` | elw (alle), melder (nur `melder`) | QR-Code als SVG (`segno`), `image/svg+xml`, `no-store` wie alle `/api`-Antworten |
| `POST /api/zugang/{rolle}/ersetzen` | elw | neuer Code, beendete Sitzungen getrennt. Antwort wie `GET /api/zugang`. |
| `GET /api/zugang/starter` | nur mit Header `X-Meldi-Starter` | ELW- und Melder-Link für das Startfenster, siehe unten |

- Router `app/api/zugang.py`, Einbindung in `main.py`. Schemas in `app/schemas/zugang.py`.
- **Startfenster-Zugang:** Das Startfenster erzeugt je Start ein Token (`secrets.token_urlsafe(32)`) und gibt es nur dem
  Server-Kindprozess als `MELDI_STARTER_TOKEN` mit, **nicht** Caddy und nicht `os.environ`. Der Endpunkt vergleicht per
  `compare_digest`. Ohne gesetztes Token oder bei falschem Header antwortet er mit `404`. Grund: Hinter Caddy kommen
  alle Anfragen von `127.0.0.1`, eine Prüfung der Absenderadresse schützt also nicht.
- **`MELDI_ADRESSE`** (neu in `config.py`, z.B. `https://192.168.8.10`): Basis der Links. Das Startfenster setzt sie aus
  `Dienste.adresse`. Leer bedeutet, dass die Links aus dem `Host` der Anfrage entstehen (Entwicklung). Den Host wie in
  `content_security_policy` mit `GUELTIGER_HOST` prüfen.
- `GET /api/health` bleibt ohne Anmeldung. Die Antwort verrät nichts über den Einsatz. Eine Beschränkung auf
  `127.0.0.1` wäre hinter Caddy wirkungslos. Das Konzept ist in diesem Punkt korrigiert.
- `/api/docs` und `/api/openapi.json` bleiben, sie zeigen keine Daten.
- **Abhängigkeit:** `segno` (BSD-3, reines Python) in `backend/pyproject.toml`, `uv lock`.
- **CLI:** `uv run meldi zugang [--adresse URL]` gibt die drei Links des aktiven Einsatzes aus. Das ist für die
  Entwicklung (`npm run dev` mit `--adresse http://localhost:5173`) und für `deploy/start-dev.sh` bzw.
  `start-lan-test.sh`, die bisher feste Adressen ausgeben.

### A.4 Startfenster (`app/starter/`)

- `prozesse.server_umgebung`: `MELDI_STARTER_TOKEN` und `MELDI_ADRESSE` setzen. Das Token liegt am
  `Dienste`-Objekt. `dienste_fuer` gibt es Caddy ausdrücklich nicht mit.
- `prozesse.zugang(token) -> dict | None`: holt `GET http://127.0.0.1:8000/api/zugang/starter` wie `health()` direkt
  beim Server, ohne Proxy.
- `fenster.zeige_betrieb`: Melder-QR anzeigen (`segno` als PNG, `CTkImage` über Pillow, das schon Abhängigkeit ist),
  darunter „Melder scannen diesen Code“. Laden, sobald `health` ok ist. Bis dahin ein Platzhalter.
- `_browser_oeffnen`: den ELW-Link öffnen statt `dienste.adresse`. Ob `webbrowser.open` unter Windows das Fragment
  behält, auf echter Hardware prüfen und in die Roadmap-Liste „Test auf echter Hardware“ aufnehmen.
- Das Startfenster kennt weiterhin weder FastAPI noch Datenbankmodelle, es spricht nur HTTP mit dem Server.
- Ein neuer Code nach „Ersetzen“ erscheint beim nächsten Abruf. Das Startfenster holt die Links im bestehenden Takt
  nach.

### A.5 Frontend

- **`shared/zugang.ts`** (neu): `uebernimmZugangAusAdresse()` liest `#z=…`, ruft
  `history.replaceState(null, "", location.pathname + location.search)` und merkt den Code in einer Modulvariablen.
  Dazu `zugang(): string | null`. Aufruf als Erstes in jeder `main.ts` (start, melder, elw, beobachter), vor
  `createApp`. Mit Vitest-Tests.
- **`shared/api.ts`:** `login(name, rolle, funktion, zugang)`, `funktionen()` mit Header `X-Meldi-Zugang`, falls ein
  Code da ist. Neu: `zugaenge()`, `qrUrl(rolle)`, `ersetzeZugang(rolle)`.
- **`shared/LoginForm.vue`:** Ohne Code statt des Formulars eine Karte „Bitte den QR-Code im ELW scannen“. Bei `403`
  vom Login dieselbe Karte mit dem Hinweis, dass der Code ersetzt wurde.
- **Melder (`melder/App.vue`):** Knopf „Weiteren Melder hinzufügen“ im Kopf oder unter dem Formular, ≥ 44 px. Er öffnet
  eine Vollbild-Ansicht mit `<img :src="api.qrUrl('melder')">`, kurzer Erklärung und „Schließen“. Das Formular bleibt
  im Speicher erhalten.
- **ELW:** neue Komponente `elw/Zugang.vue`, erreichbar wie `Anmeldungen.vue`. Drei QR-Codes mit Rolle und Erklärung,
  je „Code ersetzen“ mit Bestätigung („Alle mit diesem Code angemeldeten Geräte werden abgemeldet“).
- **Beobachter:** keine Weitergabe.
- **Startseite:** Kacheln bleiben, dazu der Hinweis „Zugang nur über den QR-Code des ELW“. Die QR-Codes führen direkt in
  die Ansichten, nicht auf die Startseite.
- `img-src 'self'` deckt das SVG ab, die CSP bleibt unverändert.

### A.6 Tests

Backend (`backend/tests/`):

- `conftest.py`: Hilfsfunktion `code(rolle)` liest den aktiven Code über `zugang_service`. `_client` und die Fixtures
  `melder`, `melder2`, `elw`, `beobachter` melden sich mit Code an.
- `test_rechte.py`: `MATRIX` um die neuen Routen ergänzen. `GET /api/auth/funktionen` wird `ANGEMELDET` (ohne Code und
  ohne Sitzung `401`). `/api/zugang/starter` passt nicht in das Rollenschema: eigene Liste `NUR_STARTER` und die
  Vollständigkeitsprüfung (`vorhanden == set(MATRIX)`) entsprechend erweitern. Eigener Test für
  `GET /api/zugang/elw/qr.svg` als Melder ergibt `403`.
- `test_api.py` (bzw. neues `test_zugang.py`, wenn es übersichtlicher bleibt):
  - Login ohne Code `422`, mit falschem Code `403`, mit Code einer anderen Rolle `403`, ELW-Code für alle Rollen ok
  - `funktionen` mit Code-Header ok, ohne Code und Sitzung `401`
  - Ersetzen: alter Code `403`, Sitzungen mit altem Code `401`, eigene Sitzung bleibt, WebSocket der beendeten
    Anmeldungen wird getrennt, `ersetzt_von_anmeldung_id` gesetzt
  - Fehlversuche: nach der Grenze `429`
  - Starter-Endpunkt: ohne Token `404`, falsches Token `404`, richtiges Token liefert Links mit `MELDI_ADRESSE`
  - Neuer Einsatz bekommt neue Codes. Alte Datenbank ohne Codes bekommt sie beim Start.
- `test_migrations.py`: `0006` hoch und runter mit Daten. Offene Anmeldungen sind danach beendet.
- `test_regeln.py`: Der Code steht in keiner Logzeile (Login, Fehlversuch, Ersetzen mit `caplog`) und nicht in
  `nachricht.json` bzw. `einsatz.json` der Ablage.
- `test_starter.py`: Das Token steht in der Umgebung des Servers, nicht in der von Caddy und nicht in `os.environ`.
  `MELDI_ADRESSE` passt zu `Dienste.adresse`.

UI (`backend/tests/ui/`):

- `conftest.anmelden()` öffnet `/{ansicht}/#z={code}`, `ApiMelder` meldet sich mit Code an.
- Der `waechter` prüft zusätzlich: Nach dem Laden steht kein `#z=` mehr in `page.url`, und kein Code steht in
  `localStorage` oder `sessionStorage`.
- Neues `test_zugang.py`:
  1. QR-Link öffnen, Fragment ist weg, anmelden, Nachricht senden, ELW sieht sie.
  2. Ohne Code erscheint der Hinweis, kein Formular.
  3. ELW ersetzt den Melder-Code: Das Melder-Handy landet bei der Anmeldung mit Hinweis, der alte Link geht nicht mehr.
  4. Melder öffnet „Weiteren Melder hinzufügen“, der QR ist sichtbar und geladen (`naturalWidth > 0`).
  5. Sitzung läuft ab (`beende_sitzungen()`), Neuanmeldung gelingt ohne neuen Scan, der Text bleibt.

### A.7 Dokumentation

- `CLAUDE.md`: Den Absatz „Seit Phase 5 gibt es keine PIN …“ ersetzen. Zugang über Codes je Einsatz und Rolle,
  Prüfung in `zugang_service`. Neue Konvention: Codes nie loggen.
- `docs/architecture.md`: 4.1 (Ablauf mit Code), 5 (Endpunkte, Fehlercodes `403`/`429`), 6 (`zugang`,
  `anmeldung.zugang_id`), 8.2 (Anmeldung, Rechte), 8.4 (`MELDI_ADRESSE`, `MELDI_STARTER_TOKEN`), 10 (E14 ersetzen durch
  „Zugang per QR-Code je Einsatz und Rolle“, verworfen: PIN-Liste, freie Rollenwahl), 11 (Risiko „Keine Passwörter“
  anpassen).
- `docs/betrieb.md`: „Achtung“-Hinweis oben anpassen, neuer Abschnitt „Zugang“ (QR zeigen, weitergeben, ersetzen, nicht
  per Messenger, Ausdruck vernichten).
- `docs/tester-anleitung.md`: Anmeldung per QR. (Die Anleitung ist inzwischen entfernt, sie beschrieb den privaten
  Testaufbau.)
- `ROADMAP.md`: „Zugriff regeln“ als erledigt entfernen bzw. auf den Rest kürzen (Abstimmung mit der/dem DSB), Punkt
  „Fragment bei `webbrowser.open` unter Windows“ zu „Test auf echter Hardware“.
- `CHANGELOG.md`: Eintrag unter „Unveröffentlicht“.

### A.8 Fertig, wenn

- Anmeldung ist nur mit gültigem Code möglich, serverseitig geprüft, auch für `funktionen`.
- Codes tauchen nie in Logs, Ablage, Browser-Speicher oder Adressleiste auf (nach dem Laden).
- Ersetzen beendet die betroffenen Sitzungen sofort, auch per WebSocket.
- `python tools/regression.py voll` ist grün und `pre-commit run --all-files` sauber.

---

## Teil B: Zertifikat über deSEC

Ziel: Die Handys im ELW-WLAN öffnen `https://meldi.<name>.dedyn.io/` ohne installiertes Zertifikat. Für den späteren
Mobilfunk-Betrieb kommt ein zweiter Name dazu (Konzept, Abschnitte 5 und 6), deshalb ist alles auf eine Liste von
Namen ausgelegt.

### B.1 Entscheidung: `lego` statt Caddy-Sonderbuild

Das offizielle Caddy-Release enthält kein deSEC-Modul. Ein eigenes Build mit `xcaddy` bräuchte Go und wäre schwer mit
fester Prüfsumme in `WERKZEUGE` zu halten. Stattdessen holt **`lego`** (go-acme/lego, MIT-Lizenz, Provider `desec`
seit v3.7) das Zertifikat. Caddy liest es als Datei (`tls <cert> <key>`). `lego.exe` kommt wie Caddy und uv als
offizielles Release mit Prüfsumme ins Paket.

Umgesetzt mit lego v5.7.0 (`lego_v5.7.0_windows_amd64.zip`). `--email` ist optional (wenn, dann ein Funktionspostfach
der Feuerwehr, nie eine private Adresse). lego v5 hat kein `renew` mehr: `run` stellt aus oder erneuert selbst, wenn
`--renew-days` erreicht ist oder Let's Encrypt es per ARI verlangt. ARI bleibt an.

### B.2 Einrichtung (einmalig, in `betrieb.md` beschreiben)

1. Konto bei deSEC für die Feuerwehr (Funktionspostfach, das tatsächlich gelesen wird), Name unter `dedyn.io` anlegen.
2. **Meldi nutzt die Subdomain `meldi.<name>.dedyn.io`**, nicht den Namen selbst. Am Namen selbst (Apex) erlaubt deSEC
   keinen CNAME. Außerdem bekommt der spätere Mobilfunk-Betrieb einen eigenen Namen daneben (`mobil.<name>`, Konzept,
   Abschnitt 5), der per DynDNS auf das Relay zeigt.
3. **A-Record für `meldi.<name>` auf die feste WLAN-Adresse** des ELW-Rechners (DHCP-Reservierung im ELW-Router). Von
   Hand im deSEC-Webinterface, kein dynamisches Update. So braucht der Betrieb kein Internet für DNS.
4. **CAA-Eintrag** am Namen: `0 issue "letsencrypt.org; accounturi=<ACME-Konto von lego>; validationmethods=dns-01"`.
   Dann bekommt niemand sonst ein Zertifikat für den Namen, auch nicht, wer später das Relay betreibt. Die Konto-URI steht
   nach dem ersten Lauf von lego in `<data>/zertifikat/accounts/<Server-Host>/<email oder noemail@example.com>/account.json`
   (Feld `registration.accountURL`). Die Reihenfolge (erst ohne CAA, dann mit) steht in `betrieb.md`.
5. **Token** mit Richtlinie nur für `_acme-challenge.meldi.<name>`, Typ TXT. Kein Token mit Rechten zur
   Token-Verwaltung.
6. Datei `<MELDI_DATA_DIR>/zertifikat.json` anlegen:
   `{"namen": ["meldi.<name>.dedyn.io"], "desec_token": "…", "email": "…"}`, optional `"server"` (z.B.
   `letsencrypt-staging` zum Ausprobieren ohne Rate-Limits). `email` ist optional. Der erste Name ist der WLAN-Name. Ein
   Zertifikat deckt alle Namen der Liste ab. Der Datenordner überlebt Updates, das löst
   nebenbei den Roadmap-Punkt „Eigene Caddy-Einstellungen gehen beim Update verloren“ für diesen Fall.
7. Router: Ausnahme vom DNS-Rebind-Schutz für den Namen. Ohne Internet im Einsatz: lokaler DNS-Eintrag im Router,
   falls er das kann. Auf dem ELW-Rechner selbst ein Eintrag in der `hosts`-Datei (Name → 127.0.0.1), damit die eigene
   Ansicht auch offline geht.

Den echten Namen nie ins Repository schreiben, er steht nur in `zertifikat.json` im Datenordner. `tools/leak_check.py`
lehnt jeden Namen unter `dedyn.io` ab, außer Platzhaltern wie `meldi.<name>.dedyn.io` und `meldi.beispiel.dedyn.io`
(für Tests).

**Verfall bei deSEC:** Namen, die sechs Monate lang nicht geändert werden, löscht deSEC nach einer Warnung mit vier
Wochen Frist. Jede Zertifikatserneuerung ändert den `_acme-challenge`-Eintrag und hält den Namen aktiv. Wird der
ELW-Rechner länger nicht mit Internet gestartet, muss jemand auf die Warnung reagieren. In `betrieb.md` aufnehmen,
ebenso im Startfenster als Hinweis, wenn das vorhandene Zertifikat älter als 120 Tage ist.

### B.3 Startfenster

Neues Modul **`app/starter/zertifikat.py`**, ohne Oberfläche, ohne FastAPI und Datenbank:

- `lade_einstellungen(data_dir) -> Einstellungen | None`: liest und prüft `zertifikat.json`. Fehlt die Datei, bleibt
  alles wie heute (`tls internal`).
- `lego_kommando(einstellungen, data_dir, programm) -> list[str]`: `lego --log.format text run --accept-tos --path
  <data_dir>/zertifikat --dns desec --cert.name meldi --domains <name1> [--domains <name2> …] [--email …] [--server …]
  --force-cert-domains --no-random-sleep --renew-days 30`. `--force-cert-domains` stellt bei geänderter Namensliste neu
  aus. Der Token nur in der Umgebung des lego-Prozesses (`DESEC_TOKEN`), nie in der von Server oder Caddy.
- `besorgen(...) -> Ergebnis`: im Hintergrund-Thread des Startfensters, mit Zeitgrenze (vor dem Start 180 s und
  abbrechbar, im Betrieb 600 s, `DESEC_PROPAGATION_TIMEOUT=90`), unter Windows im Job-Objekt, Ausgabe nach
  `data/logs/lego.log`. Immer `run`, lego entscheidet selbst, ob es erneuert. Ein vorhandenes, unbrauchbares
  Zertifikat (Schlüssel fehlt, falscher Name, Staging) mit `--renew-force`.
- `gueltig_bis(pfad) -> datetime | None`: Ablaufdatum über `cryptography.x509`. Dafür `cryptography` als Abhängigkeit
  aufnehmen, es ist verbreitet und hat Wheels für Windows. Die Standardbibliothek kann X.509 nicht lesen.
- **Entscheidung über den Betrieb:**

| Lage | Caddy | Anzeige im Startfenster |
|---|---|---|
| keine `zertifikat.json` | `deploy/Caddyfile` wie heute | wie heute |
| Zertifikat brauchbar, mehr als 30 Tage Rest, Namen unverändert | `deploy/Caddyfile.zertifikat`, lego startet nicht | „gültig bis …“ |
| Zertifikat brauchbar, höchstens 30 Tage Rest oder Namen geändert | `deploy/Caddyfile.zertifikat` sofort, lego danach im Hintergrund, bei Erfolg Caddy-Neustart | „gültig bis …, wird erneuert…“. Bei weniger als 14 Tagen und fehlgeschlagener Erneuerung gelb: „Erneuerung fehlgeschlagen, Internet prüfen“ |
| kein brauchbares Zertifikat | lego vor dem Start (Knopf „Ohne Zertifikat starten“ bricht ab), bei Misserfolg `deploy/Caddyfile` (lokale CA) | rot: „Kein Zertifikat: Handys ohne installiertes Zertifikat kommen nicht hinein“ |
| `zertifikat.json` fehlerhaft | `deploy/Caddyfile` (lokale CA), lego startet nicht | rot: „zertifikat.json fehlerhaft: …“ |

- `prozesse.dienste_fuer()`: Liefert Caddy das Zertifikat aus, ist der Host dessen erster Name (WLAN), auch gegen ein
  gesetztes `MELDI_HOST`. `MELDI_ADRESSE` wird damit `https://<erster Name>`. Die Wahl der Betriebsart kommt erst mit
  dem Fernzugriff.
- Prüfung beim Start (nur Warnung): Löst der Name nicht auf eine eigene Adresse auf, erscheint „DNS-Eintrag zeigt nicht
  auf diesen Rechner“. Das nutzt den Namensdienst des Systems wie bisher `meldi_host()`.
- Caddy liest Datei-Zertifikate nur beim Start. Erneuert wird beim Start eines Einsatzes, mit brauchbarem Zertifikat
  im Hintergrund, danach startet das Startfenster Caddy neu (die Handys verlieren kurz die Verbindung). Im laufenden
  Einsatz nur bei höchstens 7 Tagen Rest, höchstens einmal am Tag. Ein abgelaufenes Zertifikat zeigt das Fenster rot.
- Ein Staging-Zertifikat ist nur brauchbar, wenn `server` Staging ist, dann mit gelbem Hinweis.
- Externe Verbindungen: `lego` spricht mit Let's Encrypt und deSEC. Das ist die schon dokumentierte Ausnahme
  „Zertifikatserneuerung“ (`architecture.md`, Abschnitt 2) ohne Einsatzdaten. Dort `lego` und deSEC namentlich nennen.

### B.4 Caddy

Neue Datei **`deploy/Caddyfile.zertifikat`**:

- Seite `https://{$MELDI_HOST}` mit `tls {$MELDI_TLS_CERT} {$MELDI_TLS_KEY}`.
- Seite `https://localhost` weiter mit `tls internal`, damit der Browser am ELW-Rechner auch ohne DNS funktioniert.
- `default_sni {$MELDI_HOST}`. `encode`, `request_body` und `reverse_proxy` wie in `deploy/Caddyfile`. Den gemeinsamen
  Teil per `import` eines Snippets teilen, falls das ohne dritte Datei sauber geht. Sonst kurz doppelt halten und in
  beiden Dateien darauf verweisen.
- Den auskommentierten Block „Produktiv-Variante … dns hetzner“ in `deploy/Caddyfile` entfernen bzw. auf
  `Caddyfile.zertifikat` verweisen.
- `prozesse.caddy_kommando(datei)` bekommt die gewählte Datei. Die Caddy-Umgebung enthält `MELDI_HOST`,
  `MELDI_TLS_CERT` und `MELDI_TLS_KEY`, sonst nichts Neues.

### B.5 Paket und Installer

- `tools/paket.py`: `WERKZEUGE` um das lego-Release (Windows amd64) und dessen LICENSE erweitern,
  `lizenzen/lego-LICENSE.txt`. `VERSIONIERT` um `deploy/Caddyfile.zertifikat`, `PFLICHT` um `deploy/bin/lego.exe` und
  `deploy/Caddyfile.zertifikat`.
- `CLAUDE.md`, Stolperfallen „Release-Paket“: lego zu den Werkzeugen, deren Version Dependabot nicht pflegt.
- `deploy/installieren.ps1` braucht voraussichtlich nichts, der Datenordner bleibt bei Updates erhalten. Prüfen und den
  Rauchtest in `release.yml` mit vorhandener `zertifikat.json` (Dummy, ohne Netz) laufen lassen: Das Startfenster darf
  daran nicht scheitern.

### B.6 Tests

- `test_starter.py` (ohne Netz, ohne echtes lego):
  - `lade_einstellungen`: fehlt, unvollständig, gültig
  - `lego_kommando`: alle Namen als `--domains`, `email` und `server` nur wenn gesetzt, Token nicht in der Kommandozeile
  - Umgebungen: `DESEC_TOKEN` nur bei lego, nie bei Server oder Caddy
  - Entscheidungstabelle aus B.3 mit selbst erzeugten Zertifikaten (`cryptography`, abgelaufen, bald ablaufend,
    gültig) und einem Fake-lego (kleines Python-Skript als Kommando, Erfolg bzw. Fehler)
  - Im Zertifikat-Betrieb ist der Host der erste Name aus `zertifikat.json`, ein Zertifikat für mehrere Namen wird mit
    allen `--domains` angefordert
- `test_regeln.py`: In versionierten Dateien steht kein `dedyn.io`-Name außer dem Platzhalter. Das ergänzt
  `leak_check.py`, falls der das nicht schon abdeckt.
- Kein UI-Test nötig, die Oberfläche der App ändert sich nicht.

### B.7 Dokumentation

- `docs/betrieb.md`: Abschnitt „HTTPS-Zertifikat“, Variante B neu schreiben (deSEC, lego, `zertifikat.json`, Router,
  `hosts`), Variante A bleibt als Rückfall.
- `docs/architecture.md`: 8.2 Netz, 9 Verteilungssicht (Zertifikat), 10 neue Entscheidung „lego mit Datei-Zertifikat
  statt Caddy-Build mit DNS-Modul“, 2 externe Verbindungen.
- `ROADMAP.md`: „HTTPS ohne Zertifikatsinstallation“ und „Eigene Caddy-Einstellungen“ entsprechend kürzen. Unter „Test
  auf echter Hardware“: Zertifikat holen und erneuern, Rebind-Schutz des ELW-Routers, Betrieb ohne Internet mit
  `hosts`-Eintrag.
- `CHANGELOG.md`.

### B.8 Fertig, wenn

- Mit gültiger `zertifikat.json` holt das Startfenster ein Zertifikat, und Caddy liefert es aus. Ohne Datei läuft alles
  wie heute.
- Eine fehlgeschlagene Erneuerung blockiert den Start nicht und wird angezeigt.
- Der deSEC-Token steht nur in `zertifikat.json` und in der Umgebung von lego.
- `python tools/regression.py voll` ist grün, der Rauchtest in `release.yml` besteht.
- Von Hand geprüft (unter Linux möglich): echtes Zertifikat für einen Testnamen, Android-Handy im selben WLAN öffnet die
  Seite ohne Warnung.

---

## Nicht Teil dieses Plans

- Fernzugriff über Mobilfunk (Schritt 3 ff. im Konzept, Relay am Heimanschluss in Abschnitt 6). Es gibt dann je
  Einsatz eine Betriebsart, WLAN oder Mobilfunk, mit je einem eigenen Namen. `meldi.<name>` bleibt der WLAN-Name aus
  diesem Plan. `zertifikat.json` und `lego` sollten deshalb so gebaut werden, dass später ein zweiter Name dazukommen
  kann (Liste statt Einzelwert ist billig, ein Umbau später nicht).
- Zusätzlicher Caddy-Port mit PROXY protocol für das Relay
- Anzeige oder Bearbeitung von `zertifikat.json` im Startfenster. Vorerst von Hand anlegen, eine Oberfläche ggf.
  später.
