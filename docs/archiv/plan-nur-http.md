# Umsetzungsplan: Meldi nur über HTTP, HTTPS macht ein beliebiger Reverse Proxy

> **Umgesetzt** (PR #59). Der Plan bleibt als Verlauf und Begründung.

Stand: 21.12.2026 · Ersetzt die Schritte 2 bis 5 von `docs/archiv/plan-vorbau.md` und die Verbindungsart aus
`docs/archiv/plan-verbindung.md`. Vorher `CLAUDE.md` lesen. Es gelten alle Regeln, die zum deSEC-Token entfällt (Abschnitt 6).

Ein Pull Request, Branch `nur-http`. Umsetzung in dieser Sitzung: Sonnet-Subagents je Schritt, Opus-Review, dann
`python tools/regression.py voll`, `mutation` und PR.

---

## 1. Ziel und Abgrenzung

- **Meldi spricht nur HTTP.** Der Server lauscht wie heute auf `127.0.0.1:8000` (einstellbar). HTTPS für die Handys
  liefert ein Reverse Proxy, den der Betreiber selbst wählt und einrichtet. Das Repository gibt dafür keinen Weg vor,
  es beschreibt nur die Anforderungen an den Proxy (`site/doku/eigener-proxy.md`). `deploy/beispiele/nginx.conf`
  bleibt als Beispiel.
- **Der ELW-PC** öffnet Meldi über `http://localhost:8000`. `localhost` gilt als sicherer Kontext, Secure-Cookie,
  WebSocket und Mikrofon funktionieren dort ohne TLS.
- **Neu:** Die öffentliche Adresse (HTTPS-Adresse des Proxys) wird im Startfenster eingetragen statt nur in
  `einstellungen.json`.
- **Entfällt:** eigener Caddy-Build, Caddyfiles, deSEC und lego, lokale CA samt Verteilen des Root-Zertifikats
  (`/zertifikat`, QR-Code „Zertifikat“), Verbindungsart Lokal/deSEC im Startfenster, `MELDI_HOST`, Caddy im Paket und
  in CI.
- **Bleibt:** die Proxy-Schnittstelle aus Schritt 1 von `plan-vorbau.md` (Host durchreichen, `X-Forwarded-*` nur von
  `proxy_adressen`, WebSocket, `MELDI_ADRESSE`, Lauschadresse und Port), die Prüfung `mikrofonVerfuegbar`
  (`useRecorder.ts`, „Mikrofon nur über HTTPS verfügbar“), `deploy/start-lan-test.sh` als reines Entwicklungswerkzeug
  (eigene CA per openssl unter `data/tls/`, nicht im Paket), der Leak-Schutz für `dedyn.io` (schützt weiter vor echten
  Namen in der Doku).
- **Kein Ziel:** Eingabe von Lauschadresse, Port und `proxy_adressen` im Startfenster (bleiben in `einstellungen.json`,
  selten nötig), Adresse im laufenden Betrieb ändern (gilt ab dem nächsten Start), Fernzugang.

## 2. Entscheidungen (mit dem Nutzer abgestimmt, 21.12.2026)

1. Meldi liefert keinen TLS-Weg mehr mit, auch kein Paket „mit HTTPS“. Es gibt ein Paket.
2. Root-CA-Verteilung entfällt ganz. Wer eine eigene CA nutzt, verteilt sie selbst.
3. Die Adresse kommt ins Startfenster, im selben PR.
4. `start-lan-test.sh` bleibt als Entwicklungswerkzeug.
5. Umsetzung ohne Harness (sie kann keine Tests entfernen), mit Subagents und Opus-Review.
6. Von mir festgelegt, beim Review änderbar: `MELDI_HOST` und `host_warnung` entfallen (nur Caddy brauchte sie);
   die Firewall-Regel für 80/443 im Installer entfällt (Meldi lauscht lokal, wer eine LAN-Lauschadresse setzt, öffnet
   den Port selbst); alte Pläne (`plan-vorbau.md`, `plan-verbindung.md`, `plan-zugang-zertifikat.md`) bleiben mit
   einem Vermerk „Überholt durch plan-nur-http.md“ oben; `konzept-fernzugriff.md` bleibt als Idee mit Vermerk, dass
   TLS künftig am Proxy endet.

## 3. Adresse im Startfenster

- Startansicht, an Stelle der Zeile „Verbindung“: Feldtitel „Adresse für Handys“, `CTkEntry` (Höhe `_FELD_HOEHE`),
  Platzhalter `https://meldi.beispiel.org`, vorbelegt mit `adresse` aus `einstellungen.json`. Darunter grau:
  „HTTPS-Adresse Ihres Reverse Proxys. Ohne sie gibt es keine QR-Codes für die Handys.“ Nur Latin-1 (»«, `-`, `...`).
- `proxy._adresse` wird öffentlich als `pruefe_adresse(wert: object) -> str` (gleiche Regeln, `ProxyFehler` mit der
  bisherigen Meldung ohne Präfix `einstellungen.json`).
- Beim Klick auf „Starten“, vor der Ordneranalyse: Feld prüfen. Ungültig: Meldung per `messagebox.showerror`, kein
  Start, kein Einsatz angelegt, nichts gespeichert. Gültig: in `arbeit()` vor `eigener_proxy()` per
  `schreibe_einstellung(data_dir, adresse=<wert>)` speichern (leer speichert `""`). Damit gilt der Wert für
  `MELDI_ADRESSE` dieses Starts. Speichern scheitert (`OSError`): Start bricht mit Meldung ab, weil die QR-Codes sonst
  eine andere Adresse zeigten als eingetragen.
- `http://` bleibt erlaubt, mit dem gelben Hinweis `ADRESSE_HTTP` wie heute. `ADRESSE_FEHLT` lautet neu: „Die Adresse
  für Handys fehlt. Im Startfenster eintragen, z. B. https://meldi.beispiel.org. Bis dahin gibt es keine QR-Codes.“
- Betriebsansicht: Zeile „Meldi lauscht auf 127.0.0.1:8000“ (statt „Eigener Proxy, …“), die Adresse steht wie heute
  in der Adresszeile. Hinweise aus `EigenerProxy.hinweise` unverändert.

Akzeptanz (Tests in `backend/tests/test_starter.py` bzw. `test_proxy.py`):
- Feld ist mit der gespeicherten Adresse vorbelegt, ohne Datei leer.
- Ungültige Adresse (`ftp://x`, `https://x/pfad`, `https://a@b`) bricht vor dem Anlegen eines Einsatzes ab und lässt
  `einstellungen.json` unverändert.
- Gültige Adresse wird gespeichert, andere Schlüssel bleiben stehen, und kommt als `MELDI_ADRESSE` beim Server an.
- Leeres Feld startet, zeigt `ADRESSE_FEHLT` gelb und `QR_FEHLT`.
- Neuer Eintrag in `docs/funktionen.md`, Abschnitt „Startfenster und Einsatzverwaltung“.

## 4. Schritte

Ein Branch, Schritte nacheinander (A und C dürfen parallel laufen, sie teilen keine Dateien). Jeder Schritt endet mit
`python tools/regression.py schnell` grün und einem Commit.

**A. Root-Zertifikat raus (Server und ELW-Ansicht).** Löschen: `api/zertifikat.py`, `services/ca.py`. Ändern:
`main.py` (Router), `api/zugang.py` (`/zugang/zertifikat`, `qr.svg`, `_zertifikat_link`), `schemas/zugang.py`
(`ZertifikatZugangOut`), `config.py` (`ca_root`), Kommentar in `services/zugang_service.py:130`; Frontend
`elw/Zugang.vue` (Kachel, Druck, CSS `.fingerabdruck`), `shared/api.ts` (`zertifikat`, `zertifikatQrUrl`),
`shared/types.ts`. Tests: siehe Anhang A. Danach `regression.py mutation` für `api.ts` und `zugang_service.py`.

**B. Startfenster ohne Caddy.** Neu `starter/einstellungen.py` mit `EINSTELLUNGEN_DATEI`, `lese_einstellungen`,
`schreibe_einstellung` (bisher `_schreibe_einstellung`), `QR_HINWEIS` ohne „und das Zertifikat“. Löschen:
`starter/zertifikat.py`, `starter/verbindung.py`. `prozesse.py`: `Dienste` nur noch mit Server, `dienste_fuer` immer
über `proxy.lade`, kein lego/CA/Caddy, `meldi_host` weg. `proxy.py` (Docstring, Texte ohne „Vorbau“, Import aus
`einstellungen`), `fenster.py` (Verbindung, „Ohne Zertifikat starten“, Zertifikat-Zeile und -Erneuerung,
`_GROESSE_BETRIEB_ZERTIFIKAT` weg; Adressfeld nach Abschnitt 3), `modelle.py` (Import, `DESEC_TOKEN`), Docstring
`job.py`. Fenstergröße neu prüfen (`test_betriebsansicht_mit_allen_hinweisen_passt_ins_fenster`). Tests: Anhang A.

**C. Paket, CI, deploy.** Löschen: `tools/caddy_bauen.py`, `deploy/Caddyfile`, `deploy/Caddyfile.zertifikat`,
`deploy/caddy/`. `tools/paket.py`: lego aus `WERKZEUGE`, `CADDY*`, Caddy-/lego-Einträge in `VERSIONIERT` und `PFLICHT`,
`caddy_pruefumgebung`, Zertifikat-Rauchtest. `deploy/start-dev.sh`/`.ps1`: ohne Caddy, Links auf
`http://localhost:8000` bzw. Hinweis auf `start-lan-test.sh`. `deploy/installieren.ps1`: `Biete-Firewall-An` weg (nur
ASCII). `.github/workflows/tests.yml`: Job `caddy-build` weg. `release.yml`: setup-go, „Caddy bauen“, Pfadfilter.
`dependabot.yml`: gomod-Block mit `caddy`, `caddy-sicherheit`. `.gitignore`: `deploy/bin/` bleibt (uv.exe).

**D. Doku.** `CLAUDE.md`: deSEC-Token-Regel, Befehle `caddy_bauen`, Stolperfallen zu Caddy, Go, Caddy-Build im
Ruleset, „Handys brauchen Caddy“, Zielplattform „Server und Caddy“; neu eine Zeile „Meldi spricht nur HTTP, HTTPS macht
der Proxy, nicht wieder einbauen ohne Rückfrage“. `docs/architecture.md` (Systemkontext, Verteilungssicht 9, E15/E16
als überholt, Risiken), `docs/betrieb.md` (Abschnitt „HTTPS-Zertifikat“ wird „Reverse Proxy“: Anforderungen und Verweis
auf `eigener-proxy.md`, Adresse im Startfenster), `docs/entwicklung.md`, `docs/teststrategy.md`, `ROADMAP.md`
(„Netz und HTTPS“ kürzen, deSEC-Handtests streichen), `README.md`, `site/doku/eigener-proxy.md` (Einleitung, „Wann
läuft Meldi ohne Vorbau?“ weg, Adresse im Startfenster), `site/doku/start.md`, `site/index.html`, `CHANGELOG.md`,
Vermerke in den alten Plänen. `docs/funktionen.md`: Einträge aus Anhang A streichen, Abschnitt „Verbindung und
Zertifikat“ wird „Hinter dem Reverse Proxy“, neuer Eintrag aus Abschnitt 3.

**E. Review und PR.** Opus-Review des ganzen Diffs gegen diesen Plan und `CLAUDE.md`, Fixes, `regression.py voll` und
`mutation`, `tools/testschutz.py` mit Zustimmung lokal per `MELDI_TESTS_ENTFERNEN_OK=1`. PR-Beschreibung nennt die
entfernten Tests, die Änderung an `conftest.py` und die geänderte Datenschutzregel.

## 5. Stolperfallen

- **Ruleset zuerst:** `Caddy-Build` ist Pflichtprüfung. Fällt der Job weg, wartet der PR ewig auf ihn. Der Nutzer
  nimmt ihn **vor dem Merge** aus dem Ruleset.
- **Label `tests-entfernt-ok`** setzt nur der Nutzer.
- **Mutationsschwellen** nur anheben. Sinkt der Wert von `api.ts` oder `zugang_service.py` unter die Schwelle, weil
  gut getesteter Code wegfällt, fehlende Tests ergänzen, nicht senken.
- **Startfenster nur Latin-1**, `installieren.ps1` nur ASCII.
- **Testverschiebungen** (z. B. `test_oeffnen_ziel_ist_immer_localhost` aus `test_verbindung.py` nach
  `test_starter.py`) zählen beim Test-Schutz als entfernt, gehören aber zur Zustimmung.
- **PR #49** (deSEC über Caddy) wird geschlossen, Worktree `vorbau-3` und Branch danach gelöscht.

## 6. Geänderte Regel in CLAUDE.md

Die Datenschutzregel „deSEC-Token nur als `DESEC_TOKEN` in die Umgebung von lego“ entfällt ersatzlos, weil Meldi kein
Token mehr kennt. Alle anderen Regeln bleiben, auch CSP, Secure-Cookie und `connect-src` mit eigenem Host.

---

## Anhang A: Tests, die entfallen (Zustimmung nötig)

Stand `origin/main` 62adcc0, aus der Erkundung. Die genaue Liste liefert `tools/testschutz.py` vor dem Push.

- `test_caddy_bauen.py`: ganze Datei (32 Tests).
- `test_verbindung.py`: ganze Datei; `test_oeffnen_ziel_ist_immer_localhost` wandert nach `test_starter.py`, die zwei
  `MELDI_HOST`-Warnungstests entfallen.
- `ui/test_verbindung.py::test_zertifikatsseite_im_browser`. `test_elw_ueber_localhost_mit_secure_cookie_und_websocket`
  bleibt.
- `test_api.py`: die 9 Zertifikat-Tests (`test_zertifikatsseite_*`, `test_zertifikatsdatei_*`, `test_zertifikat_*`,
  `test_elw_bekommt_zertifikat_link_und_qr_code`, `test_bei_desec_gibt_es_keinen_zertifikat_code`).
- `ui/test_zugang.py::test_elw_zeigt_und_druckt_den_zertifikat_code`; Prüfungen auf `zugang-zertifikat` in zwei
  weiteren Tests.
- `test_starter.py`: Block zu lego, `zertifikat.json`, Erneuerung, DNS, `caddy_kommando`, Caddyfiles; dazu 13 Tests zu
  Caddy, Verbindungswahl und Zertifikat-QR. Rund 10 weitere Tests werden angepasst (Caddy-Teile raus, Rest bleibt).
- `test_proxy.py`: `test_mit_vorbau_werden_die_einstellungen_ignoriert`,
  `test_eigener_proxy_ist_mit_vorbau_none_und_prueft_ohne_vorbau_frueh`,
  `test_ohne_vorbau_gibt_es_weder_lego_noch_lokale_ca`; die übrigen verlieren den Zusatz „ohne Vorbau“.
- `test_paket.py`: 5 Tests zu Caddy im Paket und `caddy_pruefumgebung`; 2 werden angepasst.
- `test_starter_modelle.py`: `test_ladeumgebung_ohne_offline_ohne_telemetrie_ohne_desec_token` wird ohne deSEC-Teil
  umbenannt, zwei Stellen angepasst.
- `conftest.py`: Fixtures `keine_fremde_ca`, `echte_standard_orte`, `ca_root`.
- `test_rechte.py` `MATRIX`: 4 Zeilen (`/zertifikat`, `/zertifikat/meldi-root.crt`, `/api/zugang/zertifikat`,
  `/api/zugang/zertifikat/qr.svg`). Stattdessen zeigt ein Test, dass `/zertifikat` und `/api/zugang/zertifikat` keine Zertifikatsseite mehr liefern.
- `frontend/src/elw/Zugang.test.ts`: Mock `api.zertifikat`.
