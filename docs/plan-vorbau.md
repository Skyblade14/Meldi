# Umsetzungsplan: HTTPS-Vorbau herauslösen, Caddy mit deSEC-Modul statt lego

> **Überholt durch [`plan-nur-http.md`](plan-nur-http.md).** Meldi spricht nur HTTP, HTTPS macht ein Reverse Proxy des Betreibers. Caddy, deSEC, lego und die lokale CA sind entfallen. Der Plan bleibt als Verlauf.

Stand: 18.12.2026 · Für die Umsetzung in einer neuen Session. Vorher `CLAUDE.md` lesen. Es gelten alle Regeln, nur die
zum deSEC-Token ändert sich (Abschnitt 6).

Mehrere Pull Requests in der Reihenfolge unter „Aufteilung“. Vor jedem Merge `python tools/regression.py voll`.

---

## Ziel und Abgrenzung

1. **Meldi spricht nur HTTP.** HTTPS übernimmt ein Vorbau nach der üblichen Reverse-Proxy-Konvention. Wer einen eigenen
   Proxy hat (Caddy, nginx, Traefik, NAS), betreibt Meldi ohne unseren Vorbau. Ein Beispiel ist der Betrieb zu Hause mit
   eigenem Caddy und deSEC.
2. **lego fällt weg.** Das Zertifikat über deSEC holt Caddy selbst, mit dem Modul `caddy-dns/desec`. Dazu bauen wir
   Caddy selbst, mit Versionen in `go.mod`/`go.sum`, die Dependabot pflegt. Das revidiert E15 in `docs/architecture.md`.
3. **Der Schalter „Lokal“/„deSEC“ im Startfenster bleibt.** Im Notfall, ohne Internet, muss man im ELW auf die lokale CA
   wechseln können, ohne etwas nachzuinstallieren.

Für Nutzer im ELW ändert sich kaum etwas. Die sichtbaren Unterschiede:
- Nach einer Erneuerung startet Caddy nicht mehr neu. Die Handys verlieren die Verbindung dabei nicht.
- Das Zertifikat liegt jetzt in `data/caddy/` statt in `data/zertifikat/`.

## Entscheidungen

| Frage | Entscheidung | Grund |
|---|---|---|
| Wer holt das Zertifikat? | Caddy mit `caddy-dns/desec` (eigener Build), nicht lego | Spart den Großteil von `starter/zertifikat.py`. Caddy erneuert ohne Neustart und bedient ohne Internet mit dem vorhandenen Zertifikat weiter. |
| Wie bleibt der Build nachprüfbar? | Go-Modul in `deploy/caddy/` (`main.go`, `go.mod`, `go.sum`), Build in CI mit `go build`, ohne `xcaddy` | `go.sum` pinnt alles mit Prüfsummen (geprüft gegen sum.golang.org). Dependabot (`gomod`) schlägt Updates vor. |
| Wo liegt der Token? | Nur in der Umgebung von Caddy (`DESEC_TOKEN`). Im Caddyfile als Platzhalter `{env.DESEC_TOKEN}`, nie als `{$DESEC_TOKEN}` | `{$…}` würde den Token beim Einlesen in die Konfiguration schreiben. Das Modul ersetzt `{env.…}` erst in `Provision` (`module.go`, Zeile 27). Der Server und das Log sehen den Token weiter nie. |
| Admin-Schnittstelle von Caddy | `admin off` in beiden Caddyfiles | Meldi nutzt sie nicht (Caddy wird als Kindprozess beendet). Ohne sie kann kein lokaler Prozess die Konfiguration über `localhost:2019` lesen oder ändern. |
| Aussteller | Nur Let's Encrypt (`issuer acme` mit `dir`), kein ZeroSSL, kein Rückfall-Aussteller `internal` | Der CAA-Eintrag erlaubt nur Let's Encrypt. Einen Rückfall auf `internal` unter dem deSEC-Namen haben wir verworfen: Ohne Internet lösen die Handys den Namen ohnehin nicht auf, und Warnungen ohne erkennbaren Grund verwirren. Den Rückfall übernimmt weiter das Startfenster (Abschnitt 3.4). |
| Grenze im Code | Paket `app/vorbau/` mit Importregel in `test_regeln.py`, kein eigenes uv-Workspace-Paket | Es wird ohnehin zusammen ausgeliefert. Die Importregel erzwingt dieselbe Trennung ohne zweite `pyproject.toml`. Das bisherige Vorbild ist `app/stt/`. |
| Pakete | Zwei Pakete aus demselben Tag: mit Vorbau (beide Verbindungsarten) und ohne Vorbau | Notfallwechsel ohne Nachinstallieren. Keine Add-ons, damit nie Versionen gemischt werden. Namen siehe „Offene Fragen“. |

## Vorprüfung (18.12.2026)

- **`caddy-dns/desec`** ([GitHub](https://github.com/caddy-dns/desec)): gepflegt, v1.1.1 auf `libdns/desec` v1.1.1,
  braucht Caddy ≥ 2.10.2. Letzter Commit am 16.12.2026, Tests in GitHub Actions. Aktuelles Caddy-Release ist v2.11.9,
  bei uns heute v2.11.7.
  - Offenes Issue #14: Zeitüberschreitung bei der DNS-Ausbreitung. Bei uns deshalb `propagation_timeout` ausdrücklich
    setzen (bisher 90 s für lego, Wert beim Handtest prüfen).
  - Offenes Issue #15 (abschließender Punkt) betrifft uns nicht.
- **Mehrere Aussteller** ([Caddy-Doku `tls`](https://caddyserver.com/docs/caddyfile/directives/tls)): `issuer` darf
  mehrfach stehen, bei einem Fehler kommt der nächste dran. Wir nutzen das bewusst nicht (siehe Entscheidungen).
- **Start ohne Internet:** Caddy lädt vorhandene Zertifikate aus dem Speicher und versucht Erneuerungen im Hintergrund
  erneut. Fehlt das Zertifikat ganz, startet Caddy trotzdem, aber TLS für den Namen scheitert, bis eines da ist. Genau
  dafür ist der Rückfall in Abschnitt 3.4 da.
- **Go ist lokal nicht installiert.** Für die Unit-Tests ist es nicht nötig. Nur der Build und der echte deSEC-Test
  brauchen es (Abschnitt 2.3).

---

## 1. Schnittstelle App ↔ Vorbau

Meldi lauscht per HTTP auf `127.0.0.1:8000`. Der Vorbau muss Folgendes leisten:

- TLS übernehmen
- `Host` unverändert durchreichen (die CSP in `main.py` baut darauf)
- `X-Forwarded-Proto` und `X-Forwarded-For` setzen
- WebSocket-Upgrades durchlassen (`/api/ws`)
- Uploads bis 12 MB annehmen (wie heute `request_body`)

Was die App selbst dafür tun muss:

- **Proxy-Header:** uvicorn wertet `X-Forwarded-*` heute schon aus, weil das die Voreinstellung ist (vertraut nur
  `127.0.0.1`). Das wird ausdrücklich gemacht: `--forwarded-allow-ips 127.0.0.1` im Kommando in `prozesse.py`. Ein Test
  zeigt, dass `X-Forwarded-Proto: https` von `127.0.0.1` die Links auf `https://` setzt (`adresse()` in `api/deps.py`)
  und dass derselbe Header von einer fremden Adresse nichts bewirkt.
- **Öffentliche Adresse:** `MELDI_ADRESSE` gibt es schon. Ohne Vorbau setzt das Startfenster sie aus
  `data/einstellungen.json` (Schlüssel `adresse`, z.B. `https://meldi.example.org`). Fehlt sie, zeigt das Startfenster
  einen gelben Hinweis, und die QR-Codes werden nicht angeboten.
- **Root verteilen:** `ca_root` und `/zertifikat` bleiben als allgemeine Funktion. Jeder Vorbau mit eigener CA kann
  sie nutzen. Die App kennt dafür weiter nur einen Dateipfad, nicht Caddy.
- **Lauschadresse:** Mit unserem Vorbau bleibt sie fest `127.0.0.1:8000`. Nur in der Verbindungsart „Eigener Proxy“
  (Paket `nur-http`) gilt aus `data/einstellungen.json`:
  - `lauschadresse` (Vorgabe `127.0.0.1`) und `port` (Vorgabe `8000`)
  - `proxy_adressen`: Liste der Proxy-IPs, geht als `--forwarded-allow-ips` an uvicorn. Vorgabe `127.0.0.1`, nie `*`.
    Ein Test prüft, dass `*` abgelehnt wird.

  Ist die Lauschadresse nicht Loopback, zeigt das Startfenster dauerhaft einen gelben Hinweis. Zwischen Proxy und Meldi
  läuft dann alles unverschlüsselt, auch Zugangscodes und Aufnahmen. Darum nur in einem vertrauenswürdigen Netz, und die
  Firewall lässt Port 8000 nur vom Proxy zu. Der Installer öffnet den Port nicht. Die Doku-Seite zeigt die
  Windows-Firewall-Regel mit `-RemoteAddress <Proxy-IP>`.

  Wer Meldi direkt per HTTP im LAN aufruft, bekommt keine Sitzung (Cookie `Secure`). Die Codes gingen aber trotzdem
  im Klartext übers Netz. Deshalb steht dieser Hinweis auch auf der Doku-Seite.

Doku: In der Nutzerdoku kommt eine neue Seite „Eigener Reverse Proxy“ dazu (MkDocs unter `/doku/`, Ort wie die übrigen
Betriebsseiten). Sie enthält die Schnittstelle von oben und geprüfte Beispiele in `deploy/beispiele/`:
- `Caddyfile.desec-eigen` (Caddy mit deSEC-Modul)
- `nginx.conf`

Traefik nur als Hinweis, ohne Beispiel. Ein Test prüft, dass das Caddy-Beispiel mit dem eigenen Build validiert
(Abschnitt 7).

## 2. Eigener Caddy-Build

### 2.1 Go-Modul `deploy/caddy/`

- `main.go`: das übliche Muster für eigene Builds, `caddycmd.Main()` plus die Imports `_ "github.com/caddyserver/caddy/v2/modules/standard"` und `_ "github.com/caddy-dns/desec"`.
- `go.mod` mit `caddyserver/caddy/v2` (zuerst v2.11.7 wie heute, später Dependabot) und `caddy-dns/desec` v1.1.1.
  `go`- bzw. `toolchain`-Zeile fest.
- `go.sum` wird committet.
- Lizenzen: Caddy (Apache-2.0) wie bisher, dazu `caddy-dns/desec` und `libdns/desec` unter `lizenzen/`. Die Lizenzen
  weiterer Go-Abhängigkeiten zieht der Build mit `go-licenses` o. ä. zusammen, oder wir begründen, warum das nicht
  nötig ist. Das klärt die Umsetzung, Ergebnis im PR nennen.

### 2.2 Bauen

`tools/caddy_bauen.py [--ziel windows|linux] [--ausgabe <pfad>]`:
- ruft `go build -trimpath -ldflags "-s -w"` mit `CGO_ENABLED=0` in `deploy/caddy/` auf, mit `GOOS`/`GOARCH` je Ziel
- prüft danach mit `caddy list-modules`, dass `dns.providers.desec` enthalten ist
- Ausgabe: Windows `deploy/bin/caddy.exe`, Linux `deploy/bin/caddy` (beide gitignored, Leak-Schutz lehnt Binärdateien
  ohnehin ab)

Dazu:
- `GOFLAGS=-mod=readonly`, damit der Build nie still `go.sum` ändert.
- `GOTOOLCHAIN` ist zu klären (Abschnitt 2.3).

### 2.3 CI, Dependabot, lokal

- **`tests.yml`**: neuer Job **`Caddy-Build`** auf `ubuntu-latest`, `setup-go` (auf Commit gepinnt, Version aus
  `go.mod`). Er baut für Linux und Windows und prüft dann ohne `skip`:
  - `caddy list-modules` enthält das deSEC-Modul
  - `caddy validate` für `Caddyfile`, `Caddyfile.desec` und das Beispiel aus Abschnitt 1, mit der Umgebung des
    Startfensters (`caddy_pruefumgebung` in `paket.py` erweitern)
  - `go mod verify`
  - Dependabot-PRs für `deploy/caddy` laufen damit immer durch einen echten Build.
  - **Ohne `paths`-Filter**, der Job läuft bei jedem PR und Push auf `main`. Als Pflichtprüfung würde er sonst PRs
    blockieren, die ihn nicht auslösen. Mit Go-Cache (`setup-go` cachet `go.sum`-abhängig) bleibt er kurz.
- **`release.yml`**: baut `caddy.exe` mit `tools/caddy_bauen.py` vor `paket.py bauen`. Der Rauchtest validiert wie heute,
  jetzt auch `Caddyfile.desec`.
- **`paket.py`**: Caddy verschwindet aus `WERKZEUGE` und lego ganz. Das Paket nimmt `deploy/bin/caddy.exe` aus dem Build.
  Fehlt er, bricht `bauen` mit klarer Meldung ab. Die Prüfung der Prüfsumme entfällt für Caddy, dafür stehen `go.sum`
  und `go mod verify`. In `docs/funktionen.md` die Zeile zu den Werkzeugen anpassen.
- **`.github/dependabot.yml`**: neuer Eintrag `package-ecosystem: gomod`, `directory: /deploy/caddy`, monatlich,
  `cooldown` 7 Tage, Gruppe `caddy`. Kommentar: vor dem Merge den Handtest deSEC, mindestens Staging (Abschnitt 8).
  Den Absatz zu Dependabot in `CLAUDE.md` ergänzen. Der Satz zur Caddy-Version in `WERKZEUGE` entfällt dort.
- **Lokal (Linux):** Go installieren oder `GOTOOLCHAIN=auto` lädt die passende Toolchain. In `docs/entwicklung.md`
  beschreiben: `python tools/caddy_bauen.py --ziel linux`. Danach findet das Startfenster `deploy/bin/caddy` vor dem
  `caddy` im `PATH` (wie heute `lego.exe`). Die Unit-Tests brauchen weder Go noch Caddy.

## 3. deSEC über Caddy

### 3.1 `Caddyfile.desec` (ersetzt `Caddyfile.zertifikat`)

```caddyfile
{
	storage file_system "{$MELDI_CADDY_DIR}"
	skip_install_trust
	persist_config off
	admin off
	default_sni {$MELDI_HOST}
}

(meldi) { … gleich wie heute … }

https://{$MELDI_HOST} {
	tls {
		issuer acme {
			dir {$MELDI_ACME_CA}
			dns desec {
				token {env.DESEC_TOKEN}
			}
			propagation_timeout 90s
		}
	}
	import meldi
}
```

- `MELDI_ACME_CA`: Let's Encrypt, mit `"server": "letsencrypt-staging"` in `zertifikat.json` die Staging-URL.
  Das Startfenster setzt die Variable, ein Test prüft beide Werte.
- Weitere Namen aus `namen` als zusätzliche Adressen im selben Block. Wenn das mit `{$…}` nicht sauber geht, nur der erste
  Name, dann in `betrieb.md` vermerken.
- `admin off` auch in `Caddyfile` (lokal). Vorher prüfen, dass nichts `caddy stop`/`reload` aufruft.
- `test_caddyfiles_teilen_den_gemeinsamen_teil` gilt weiter für beide Dateien.

### 3.2 `zertifikat.json`

Format bleibt (`namen`, `desec_token`, optional `server`), ebenso das tolerante Lesen und die Fehlermeldungen. Die
Datei bleibt die einzige Stelle mit dem Token. Das optionale Feld `email` geht als `email` in die
globalen Optionen.

### 3.3 Status im Startfenster

Das Startfenster liest das Zertifikat aus dem Speicher von Caddy:
`data/caddy/certificates/<ca-verzeichnis>/<name>/<name>.crt`. Das Verzeichnis der CA leitet sich aus der ACME-URL ab,
die genaue Ableitung von certmagic in der Umsetzung prüfen. Die vorhandene Logik (`lies_zertifikat`, Name, Ablauf,
Staging) wird wiederverwendet. Angezeigt wird wie heute:

| Lage | Anzeige |
|---|---|
| Zertifikat brauchbar | normal, mit Ablaufdatum |
| Test-Zertifikat (Staging) | gelb |
| Läuft in ≤ 14 Tagen ab | gelb |
| Noch keines | „Zertifikat wird geholt …“ |
| deSEC-Konto älter als vier Monate | Hinweis bleibt |
| DNS-Prüfung (Name zeigt hierher, Rebind-Schutz) | Hinweis bleibt |

Fehler stehen im Log von Caddy (`data/logs/caddy.log`). Das Startfenster zeigt bei „noch keines“ nach der Zeitgrenze
einen Verweis darauf.

### 3.4 Start und Rückfall

Das Verhalten für Nutzer bleibt wie heute:

1. **Brauchbares Zertifikat im Speicher:** Caddy startet mit `Caddyfile.desec`. Die Erneuerung macht Caddy selbst im
   Hintergrund. Es gibt keinen Neustart und keine Notfall-Erneuerung mehr.
2. **Keines oder unbrauchbar (fehlt, abgelaufen, Staging ohne Staging-Einstellung, falscher Name):** Caddy startet mit
   `Caddyfile.desec`. Das Startfenster wartet höchstens `ZEITGRENZE_START` (heute 180 s, abbrechbar mit „Ohne
   Zertifikat starten“), bis ein brauchbares Zertifikat im Speicher liegt.
3. **Wird die Zeitgrenze erreicht oder abgebrochen:** Caddy wird mit `Caddyfile` (lokale CA) neu gestartet, gelber
   Hinweis, der Zertifikat-QR erscheint. Das ist derselbe Rückfall wie heute.
4. **Altes Staging-Zertifikat im Speicher bei echtem Server:** Caddy holt ohnehin ein neues, weil die CA eine andere ist
   (anderer Ordner). Das muss der Handtest bestätigen.

Entfällt mit lego:
- `besorgen`, `nach_lego`, `lego_kommando`, `lego_umgebung`, `lego_programm`
- das Job-Objekt für lego, `ZEITGRENZE_HINTERGRUND`, `NOTFALL_TAGE`, `ERNEUERN_TAGE`
- die Erneuerung im Betrieb samt Caddy-Neustart

`test_caddy_wechsel_zaehlt_nicht_als_absturz` bleibt sinngemäß, weil der Rückfall Caddy neu startet.

### 3.5 Bestehende Installationen

- `data/zertifikat/` (Konto und Zertifikat von lego) wird nicht mehr gelesen. Das Startfenster löscht den Ordner
  nicht. `betrieb.md` sagt, dass man ihn löschen darf.
- Caddy legt ein neues ACME-Konto an. Ein schon gesetzter CAA-Eintrag mit `accounturi` muss dann angepasst werden.
  Der Ort der neuen Konto-URI (unter `data/caddy/acme/…`) kommt in `betrieb.md`. Bisher hat niemand CAA gesetzt
  (Handtest stand aus).

## 4. Vorbau-Modul im Code

- Neues Paket `backend/app/vorbau/` (ohne Oberfläche). Darin landet, was heute über `starter/verbindung.py`,
  `starter/zertifikat.py` und den Caddy-Teil von `starter/prozesse.py` verteilt ist:
  - Verbindungsart
  - Umgebung und Kommando für Caddy je Art
  - Lesen von `zertifikat.json`
  - Status des Zertifikats
  - Übernahme der alten CA
  - DNS-Prüfung

  `starter/` behält Fenster, Prozesse und Ordner und ruft den Vorbau über wenige Funktionen auf, z.B.
  `vorbau.befehl(art, data_dir, host) -> Befehl | None`, `vorbau.stand(art, data_dir) -> Stand`, `vorbau.verfuegbar() -> set[Art]`.
- **Importregeln** in `test_regeln.py`, wie für `stt`:
  - `app.vorbau` importiert nichts aus `api`, `services`, `models`, `starter`, `fastapi`, `sqlalchemy`.
  - `api`, `services` und `models` importieren nichts aus `app.vorbau`.
  - `starter` darf `vorbau` importieren.
- **Ohne Vorbau:** `vorbau.verfuegbar()` ist leer, wenn `deploy/bin/caddy[.exe]` fehlt und kein Caddy im `PATH` liegt.
  Dann startet das Startfenster nur den Server, der Schalter fällt weg, und es zeigt „Eigener Proxy“ mit der Adresse aus
  `einstellungen.json` (Abschnitt 1). `test_dienste_ohne_caddy_laufen_mit_hinweis` wird zu diesem Fall (ohne Fehlerhinweis).
- `fingerabdruck`/`fingerabdruck_kurz` in `verbindung.py` sind seit PR #33 toter Code. Mit dem Umzug entfernen, die
  Tests dazu entfallen (siehe Abschnitt 7).
- Abschnitt „Struktur“ in `CLAUDE.md` und die Modultabelle in `architecture.md` anpassen.

## 5. Pakete

- `paket.py bauen --art mit-https|nur-http` ergibt `meldi-mit-https-<version>.zip` bzw. `meldi-nur-http-<version>.zip`.
  Beide Arten nehmen dieselbe Positivliste `VERSIONIERT`. `nur-http` lässt `deploy/bin/caddy.exe`, die Caddyfiles und
  `lizenzen/caddy-*` weg.
- Installer (`installieren.ps1`, nur ASCII, PowerShell 5.1): Firewall-Regeln für 80/443 nur, wenn `caddy.exe` im Paket
  liegt. Ein Wechsel zwischen den Arten per Update behält den Datenordner.
- `release.yml`: beide Pakete bauen und je einen Rauchtest fahren. Der Rauchtest ohne Vorbau prüft, dass nur
  `127.0.0.1:8000` lauscht und nichts auf 80/443.
- Projektseite und Nutzerdoku: welches Paket für wen.

## 6. Regeln und Doku

- **`CLAUDE.md`, Regel deSEC-Token**, neu: „**deSEC-Token** (`zertifikat.json` im Datenordner) nur als `DESEC_TOKEN`
  in die Umgebung von Caddy und im Caddyfile nur als `{env.DESEC_TOKEN}`, nie in die Umgebung des Servers, nie auf die
  Kommandozeile oder ins Log. Caddy läuft mit `admin off`.“ Die Änderung in der PR-Beschreibung ausdrücklich nennen.
- `CLAUDE.md`, Stolperfallen: Release-Paket (Caddy nicht mehr in `WERKZEUGE`), Dependabot (`gomod`, Handtest
  vor dem Merge), Befehle (`tools/caddy_bauen.py`).
- `architecture.md`:
  - E15 als „ersetzt durch E17“ markieren, nicht löschen.
  - Neu E17 „Caddy mit deSEC-Modul, eigener Build“ mit Begründung und verworfenen Alternativen (lego, Download von
    caddyserver.com, Rückfall-Aussteller `internal`).
  - Neu E18 „Schnittstelle zum Vorbau“.
  - Tabellen zu Dateien und Abläufen anpassen.
- `betrieb.md`: deSEC-Einrichtung (Token-Richtlinie bleibt), Logs, CAA mit neuer Konto-URI, `data/zertifikat/` darf weg.
- `ROADMAP.md`: „Erprobung deSEC“ auf Caddy umschreiben. Der Punkt Neustart nach Erneuerung entfällt, dafür kommt
  hinein: Erneuerung ohne Verbindungsabbruch.
- `docs/funktionen.md`: Einträge in den Zeilen 187 bis 202 (Stand heute) an die neuen Tests anpassen, nichts kürzen,
  ohne dass ein Ersatz dasteht.

## 7. Tests

**Neu:**
- Proxy-Header: `https` von `127.0.0.1` wirkt, von einer fremden Adresse nicht (`test_api.py`).
- `forwarded-allow-ips` steht im Server-Kommando.
- Caddy-Umgebung bei deSEC: `DESEC_TOKEN`, `MELDI_ACME_CA` (echt/Staging), `MELDI_HOST`, `MELDI_CADDY_DIR`. Die
  Server-Umgebung hat keinen Token, und im Caddyfile steht der Token nur als `{env.DESEC_TOKEN}`.
- Beide Caddyfiles enthalten `admin off`.
- Status aus dem Speicher von Caddy: brauchbar, Staging, falscher Name, abgelaufen, fehlt. Mit selbst erzeugten
  Zertifikaten wie heute.
- Start: brauchbares Zertifikat → Caddy direkt mit `Caddyfile.desec`. Keines → warten, Rückfall nach Zeitgrenze bzw.
  Abbruch auf `Caddyfile`, gelb. Zertifikat erscheint während des Wartens → kein Rückfall. Mit Fake-Caddy, der eine
  Datei in den Speicher schreibt.
- Ohne Vorbau: nur der Server startet, „Eigener Proxy“, Hinweis ohne `adresse`.
- Eigener Proxy: `lauschadresse`, `port` und `proxy_adressen` gehen ins Server-Kommando. `*` wird abgelehnt. Ist die Adresse
  nicht Loopback, gibt es einen gelben Hinweis. Mit unserem Vorbau werden die Werte ignoriert (immer `127.0.0.1:8000`).
- Importregeln `app.vorbau`.
- `paket.py`: beide Arten, `ohne` enthält kein Caddy, `bauen` ohne gebauten Caddy bricht ab.
- CI-Job `Caddy-Build` (ohne `skip`): Modul enthalten, `validate` beider Caddyfiles und des Beispiels, `go mod verify`.

**Entfallen oder werden umgeschrieben.** Das braucht die Zustimmung des Nutzers und im PR das Label
`tests-entfernt-ok`. Der Nutzer hat zugestimmt, siehe „Geklärt“. Grob sind es:
- alles zu lego: `test_lego_kommando`, `test_besorgen_*`, `test_lego_*`, `test_ohne_brauchbares_zertifikat_holt_lego_es_vor_dem_start`, `test_unbrauchbares_vorhandenes_zertifikat_wird_erzwungen`, `test_frisches_zertifikat_startet_lego_nicht`, `test_ohne_zertifikat_starten_bricht_lego_ab`, `test_staging_zum_ausprobieren`
- alles zur Erneuerung im Betrieb: `test_erneuerung_nach_dem_start_startet_caddy_neu`, `test_fehlgeschlagene_erneuerung_blockiert_nichts`, `test_erneuerung_liefert_falschen_namen`, `test_stoppen_beendet_laufende_erneuerung`, `test_zertifikat_laeuft_im_betrieb_ab`, `test_erneuerung_im_einsatz_nur_im_notfall`, `test_notfall_erneuerung_im_betrieb`, `test_zeitgrenzen_passen_zusammen`
- umbenannt bzw. umgeschrieben: `test_token_nur_in_der_umgebung_von_lego` → Caddy, `test_caddy_umgebung_im_zertifikat_betrieb`, `test_caddyfile_zertifikat_ist_mit_der_startfenster_umgebung_gueltig` (wandert in den CI-Job), `test_entscheidung`, `test_dienste_im_zertifikat_betrieb`, `test_verbindung.py::test_gespeichert_desec_ohne_zertifikat_json_startet_lokal_ohne_lego`, `test_verbindung.py::test_lokal_ruft_lego_nie_auf`
- toter Code: `test_fingerabdruck_ist_sha256_ueber_die_der_form`, `test_fingerabdruck_fehlende_und_kaputte_datei`, `test_fingerabdruck_kurz` (`services/ca.py` hat einen eigenen Fingerabdruck)

Die genaue Liste liefert `python tools/testschutz.py`. Sie kommt in die PR-Beschreibung, jeweils mit dem Ersatztest.
Was nur umzieht (z.B. Lesen von `zertifikat.json`, DNS-Prüfung, deSEC-Hinweis), behält Namen und Prüfungen.
Mutationstests, falls `starter/` oder `vorbau/` in `tools/mutation_schwellen.json` stehen.

## 8. Handtests

Linux, Datenordner `data/` im Projektordner, Caddy aus `tools/caddy_bauen.py --ziel linux`, `zertifikat.json` legt der Nutzer selbst an:

1. `zertifikat.json` mit Staging → gelb „Test-Zertifikat“, Zertifikat liegt in `data/caddy/certificates/…staging…`.
2. `server` entfernen, neu starten → echtes Zertifikat. Ein Android-Handy öffnet die Seite ohne Warnung, Aufnahme und
   Foto gehen.
3. CAA mit der neuen Konto-URI setzen, neu starten → klappt weiter.
4. Ohne Internet starten (mit Zertifikat) → bedient sofort. Ohne Internet und ohne Zertifikat → Rückfall nach der
   Zeitgrenze, „Ohne Zertifikat starten“ bricht ab.
5. Erneuerung im Betrieb erzwingen (z.B. Zertifikat im Speicher löschen und warten, oder kurze Laufzeit mit Staging):
   kein Neustart von Caddy, der Live-Kanal bleibt.
6. Paket ohne Vorbau unter Windows: eigener Caddy davor (Beispiel aus `deploy/beispiele/`), QR-Codes zeigen auf die
   eingestellte Adresse.
7. Windows-Rauchtest in `release.yml` für beide Pakete grün.

## Fertig, wenn

- lego kommt in Code, Paket und Doku nicht mehr vor (außer in E15 und im Changelog).
- `python tools/regression.py voll` ist grün, der CI-Job `Caddy-Build` ist grün, und Dependabot hat einen Eintrag für
  `deploy/caddy`.
- Beide Pakete bauen, und beide Rauchtests sind grün.
- Handtests 1 bis 5 sind erledigt (6 und 7 vor dem nächsten Release).

## Aufteilung

Jeder Schritt ist ein eigener PR mit Auto-Merge nur auf Wunsch des Nutzers.

1. **Schnittstelle:** Proxy-Header, `adresse`, `lauschadresse`, `port` und `proxy_adressen` aus `einstellungen.json`, Doku-Seite „Eigener Reverse Proxy“ mit
   nginx-Beispiel. Damit ist der Betrieb mit eigenem Proxy sofort möglich. Klein, unabhängig.
2. **Caddy-Build:** `deploy/caddy/`, `tools/caddy_bauen.py`, CI-Job, Dependabot, `paket.py` nimmt den eigenen Build.
   lego bleibt in diesem Schritt noch.
3. **deSEC über Caddy:** `Caddyfile.desec`, Start/Rückfall/Status, lego raus, Regeln, Doku, Tests, Handtests 1 bis 5.
   Das ist der PR mit dem Label `tests-entfernt-ok`.
4. **Vorbau-Modul:** Umzug nach `app/vorbau/`, Importregeln, toter Code raus. Reiner Umbau ohne Verhaltensänderung.
   Kann mit 3 zusammengelegt werden, wenn es kleiner wird.
5. **Zwei Pakete:** `paket.py --art`, Installer, `release.yml`, Projektseite.

## Geklärt mit dem Nutzer (18.12.2026)

1. **Tests:** Der Nutzer stimmt zu, die Tests aus Abschnitt 7 zu entfernen bzw. umzuschreiben, jeweils mit Ersatztest,
   wo das Verhalten bleibt. Die Umsetzung zeigt ihm die endgültige Liste aus `tools/testschutz.py`, bevor sie lokal
   `MELDI_TESTS_ENTFERNEN_OK=1` nutzt. Das Label `tests-entfernt-ok` setzt nur der Nutzer selbst.
2. **Paketnamen:** `meldi-mit-https-<version>.zip` (Caddy, Schalter lokal/deSEC) und `meldi-nur-http-<version>.zip`
   (für einen eigenen Proxy). `paket.py bauen --art mit-https|nur-http`.
3. **Eigener Proxy auf einem anderen Gerät:** Meldi braucht eine einstellbare Lauschadresse (Abschnitt 1, „Lauschadresse“).
4. **`Caddy-Build` wird Pflichtprüfung.** Der Nutzer trägt den Job ins Ruleset von `main` ein, sobald der PR mit dem
   Job gemergt ist. Die Umsetzung erinnert im PR daran und ergänzt die Liste der Pflichtprüfungen in `CLAUDE.md`
   (Stolperfalle „`main` ist per Ruleset geschützt“).

## Nicht Teil dieses Plans

- Betrieb ohne Internet mit deSEC (lokale DNS-Einträge, eigener DNS-Dienst), Router im ELW: bleiben in `ROADMAP.md`.
- Fernzugriff/Relay.
- Weitere DNS-Anbieter als deSEC.
