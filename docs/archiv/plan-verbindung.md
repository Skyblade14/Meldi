# Umsetzungsplan: Verbindungsart im Startfenster (lokal oder deSEC)

> **Überholt durch [`plan-nur-http.md`](plan-nur-http.md).** Meldi spricht nur HTTP, HTTPS macht ein Reverse Proxy des Betreibers. Caddy, deSEC, lego und die lokale CA sind entfallen. Der Plan bleibt als Verlauf.

Stand: 17.12.2026 · Für die Umsetzung in einer neuen Session. Vorher `CLAUDE.md` lesen. Alle Regeln gelten unverändert.

Ein Branch, ein Pull Request. Vor dem Merge `python tools/regression.py voll`.

---

## Ziel und Abgrenzung

Im ELW-WLAN ohne Internet ist die lokale Zertifizierungsstelle (CA) von Caddy heute lästig:

- **Die CA wechselt.** Caddy legt sie im Benutzerprofil ab (`%AppData%\Caddy`, unter Linux `$XDG_DATA_HOME/caddy` bzw.
  `~/.local/share/caddy`). Anderer Windows-Benutzer, neuer Rechner, aufgeräumtes Profil, unter Linux ein Start aus dem
  VS-Code-Snap: Es entsteht eine neue CA mit **gleichem Namen** („Caddy Local Authority - 2026 ECC Root“). Jedes Gerät
  braucht das Root-Zertifikat neu, und Firefox meldet `SEC_ERROR_BAD_SIGNATURE` ohne Ausnahme, solange es der alten CA
  vertraut.
- **Auch der ELW-Rechner selbst braucht das Root-Zertifikat**, weil „Im Browser öffnen“ über HTTPS geht.
- **Das Root-Zertifikat aufs Handy zu bringen ist mühsam:** Die Datei liegt versteckt im Profil, eine Anleitung gibt
  es nur in `docs/betrieb.md`.

Ziel: Im Startfenster wird die **Verbindungsart** gewählt, „Lokal“ oder „deSEC“. Der ELW-Rechner geht in beiden Fällen
über `http://localhost:8000` und braucht kein Zertifikat. Im lokalen Modus bleibt die CA dauerhaft gleich, und die
Handys holen sich das Root-Zertifikat über einen QR-Code im Startfenster.

| Wer | „Lokal“ | „deSEC“ |
|---|---|---|
| ELW-Rechner | `http://localhost:8000` | `http://localhost:8000` |
| Handys | HTTPS mit lokaler CA, Root einmal je Gerät installieren | HTTPS mit Let's Encrypt, keine Installation |
| Voraussetzung | keine | `zertifikat.json`, Internet oder lokaler DNS-Eintrag im Router |

## Entscheidungen

- **Kein reines HTTP für die Handys.** Browser geben das Mikrofon nur auf HTTPS oder `localhost` frei
  (`useRecorder.ts`: „Mikrofon nur über HTTPS verfügbar“), der Service Worker der Melder-Seite braucht HTTPS, und
  Zugangscodes, Cookies und Nachrichten gingen sonst im Klartext durchs WLAN.
- **ELW-Rechner über `http://localhost:8000`.** `localhost` gilt im Browser als sicherer Kontext: Mikrofon und
  `Secure`-Cookies funktionieren ohne HTTPS. Der Server lauscht weiter nur auf `127.0.0.1`. `cookie_secure` bleibt
  `True`. Die Links in den QR-Codes (auch unter „Zugang“ in der ELW-Ansicht) kommen weiter aus `MELDI_ADRESSE`, zeigen
  also auf die Handy-Adresse.
- **CA im Datenordner:** `data/caddy/` über `storage file_system` im Caddyfile. Bleibt über Updates, Benutzer und
  Startarten gleich und liegt mit allen anderen Daten von Meldi zusammen. `skip_install_trust`: Caddy versucht nicht
  mehr, das Root ins System einzutragen (heute unter Linux ein fehlschlagender `sudo`-Aufruf, unter Windows eine
  Rückfrage), denn der ELW-Rechner braucht es nicht mehr.
- **Vorhandene CA übernehmen:** Gibt es `data/caddy/` noch nicht, aber eine CA am alten Ort, kopiert das Startfenster
  sie einmalig. Handys mit installiertem Root funktionieren weiter.
- **Root-Zertifikat per HTTP ausliefern**, sonst sähe das Handy vor der Installation eine Zertifikatswarnung. Nur
  `/zertifikat` und `/zertifikat/meldi-root.crt` gehen per HTTP an den Server, alles andere leitet Caddy auf HTTPS um.
  Ein Root-Zertifikat ist öffentlich. Der Schlüssel `root.key` wird nie ausgeliefert.
- **Verbindungsart nur auf der Startseite** des Startfensters wählbar. Wechsel: Server beenden, neu starten. Die Wahl
  wird gemerkt.
- **deSEC bleibt, wie es ist**, einschließlich Rückfall auf die lokale CA, wenn kein brauchbares Zertifikat da ist,
  und des Knopfs „Ohne Zertifikat starten“. Die Namensauflösung ohne Internet löst dieser Plan nicht (siehe „Nicht
  Teil dieses Plans“).

---

## 1. Verbindungsart im Startfenster

**Modul:** `starter/verbindung.py` (neu), kennt weder FastAPI noch die Datenbank.

```python
class Verbindung(StrEnum):
    LOKAL = "lokal"
    DESEC = "desec"
```

- Gespeichert in `data/einstellungen.json` (`{"verbindung": "lokal"}`), atomar geschrieben wie `starter.json`.
  `starter.json` gibt es schon je Einsatz unter `einsaetze/<kennung>/`, deshalb ein eigener Name.
- **Vorgabe ohne gespeicherte Wahl:** `desec`, wenn `zertifikat.json` existiert (wie heute), sonst `lokal`.
- `deSEC` ist nur wählbar, wenn `zertifikat.lade_einstellungen()` Einstellungen liefert. Fehlt `zertifikat.json`, ist
  der Eintrag gesperrt mit dem Hinweis „deSEC nicht eingerichtet, siehe Betriebsanleitung“. Ist sie fehlerhaft, steht
  der Fehlertext da. Eine gespeicherte Wahl `desec` ohne brauchbare `zertifikat.json` wird beim Start zu `lokal`.

**Startseite (`fenster.py`, `zeige_start`):** Neue Zeile „Verbindung“ über „Einsatz starten“ mit
`ctk.CTkSegmentedButton` („Lokal“ | „deSEC“) und einer Zeile Erklärung darunter:

- Lokal: „Handys brauchen einmalig das Meldi-Zertifikat (QR-Code nach dem Start).“
- deSEC: „Handys ohne Installation. Braucht Internet oder einen DNS-Eintrag im ELW-Router.“

**Start (`prozesse.dienste_fuer`):** bekommt `verbindung` als Parameter.

- `lokal`: `zertifikat.beim_start` wird **nicht** aufgerufen. Kein lego, keine DNS-Prüfung. Caddy mit `Caddyfile`.
- `desec`: wie heute.

**Betriebsansicht:** Die Zeile „HTTPS (Caddy)“ nennt die Verbindungsart, z.B. „läuft, lokal“ bzw. „läuft, deSEC“.
Fällt deSEC auf die lokale CA zurück, steht das da („läuft, lokale CA statt deSEC“, gelb), die Zertifikatszeile wie
heute.

**Warnung bei unbrauchbarer Adresse:** Ist der Host `localhost` oder beginnt mit `127.` (z.B. unter Ubuntu, wo der
Rechnername auf `127.0.1.1` zeigt), zeigt die Betriebsansicht rot: „Handys erreichen diese Adresse nicht. MELDI_HOST
setzen.“ Heute steht dann stillschweigend `localhost` in den QR-Codes.

## 2. ELW-Rechner über `http://localhost:8000`

- `fenster._browser_oeffnen` öffnet immer `prozesse.LOKALE_ADRESSE` mit Pfad und Fragment aus dem ELW-Link, auch wenn
  Caddy läuft.
- (Nach dem Handtest entfernt: Die Adresszeile gibt es nicht mehr, der Knopf „Im Browser öffnen“ steht neben dem Titel.)
  Das Feld „Adresse“ heißt „Adresse (Handys)“ und zeigt weiter `dienste.adresse`. Läuft Caddy nicht: „nicht erreichbar,
  Caddy läuft nicht“ statt `http://localhost:8000/`, denn die Handys können diese Adresse nie öffnen.
- `deploy/Caddyfile` und `deploy/Caddyfile.zertifikat`: Die Blöcke für `https://localhost` entfallen. Wo nötig,
  bleibt `default_sni` auf `MELDI_HOST`.
- Nichts am Server: `content_security_policy()` nimmt den Host der Anfrage (`localhost:8000` passt zu
  `GUELTIGER_HOST`), `adresse()` nimmt `MELDI_ADRESSE`.

## 3. CA im Datenordner

**Caddyfile (lokal), global:**

```
{
	storage file_system {$MELDI_CADDY_DIR}
	skip_install_trust
	default_sni {$MELDI_HOST}
}
```

Mit Caddy v2.11.7 per `caddy adapt` geprüft: ergibt `"storage": {"module": "file_system", "root": …}` und
`"pki": {"certificate_authorities": {"local": {"install_trust": false}}}`.

`Caddyfile.zertifikat` bekommt dasselbe `storage` (Caddy legt dort sonst trotzdem Daten im Profil ab).

**`prozesse.caddy_umgebung`:** setzt `MELDI_CADDY_DIR = (data_dir / "caddy").as_posix()` (Schrägstriche wie bei
`MELDI_TLS_CERT`). Dafür bekommt die Funktion `data_dir`.

**Übernahme (`starter/verbindung.py`, `uebernimm_alte_ca(data_dir, alte_orte=None) -> Path | None`):**

- Ziel: `data/caddy/pki/authorities/local/`. Existiert dort `root.crt`, passiert nichts.
- Alte Orte in dieser Reihenfolge: Windows `%AppData%\Caddy`, sonst `$XDG_DATA_HOME/caddy`, dann
  `~/.local/share/caddy`. Der erste mit `pki/authorities/local/root.crt` und `root.key` gewinnt.
- Kopiert werden nur die vier Dateien `root.crt`, `root.key`, `intermediate.crt`, `intermediate.key`. Unter Linux die
  Schlüssel mit Modus `0o600`. Zwischenzertifikat und Serverzertifikate erneuert Caddy selbst.
- Aufgerufen in `dienste_fuer` vor dem Start von Caddy, in beiden Verbindungsarten. Fehler (z.B. keine Rechte) werden
  geloggt, der Start geht weiter, dann erzeugt Caddy eine neue CA.
- Log: nur der Pfad, von dem übernommen wurde, nie Inhalte.

**Fingerabdruck (`verbindung.fingerabdruck(root_crt: Path) -> str | None`):** SHA-256 über DER, als
`07:D8:B8:…` in Großbuchstaben. Mit `cryptography.x509` wie in `zertifikat.py`. `None`, wenn die Datei fehlt oder
kaputt ist.

## 4. Root-Zertifikat aufs Handy

### 4.1 Server

`api/zertifikat.py` (neu), ohne Anmeldung, Fachlogik in `services/ca.py` (neu):

- `GET /zertifikat`: kleine HTML-Seite auf Deutsch, ohne externe Ressourcen, CSS inline (die CSP erlaubt
  `'unsafe-inline'` nur für Styles, kein Skript nötig). Inhalt: Überschrift „Meldi-Zertifikat installieren“,
  Fingerabdruck, Knopf „Zertifikat laden“ (Link auf die Datei), Schritte für Android, iPhone und Firefox unter Android
  (dort zusätzlich „Zertifikate von Drittanbietern verwenden“). Danach: „Zurück zum QR-Code des Melders“.
- `GET /zertifikat/meldi-root.crt`: die Datei, `Content-Type: application/x-x509-ca-cert`,
  `Content-Disposition: attachment; filename="meldi-root.crt"`.
- Pfad aus `MELDI_CA_ROOT` (neu in `config.py`, Vorgabe leer). Leer oder Datei fehlt: beide Endpunkte `404` mit
  „Kein lokales Zertifikat. Meldi läuft mit deSEC.“ bzw. „Zertifikat noch nicht erzeugt.“
- Liefert ausschließlich die konfigurierte Datei. Kein Pfad aus der Anfrage geht in einen Dateizugriff.
- Gilt auch über HTTPS, das schadet nicht.

`prozesse.server_umgebung`: setzt `MELDI_CA_ROOT` nur bei `lokal` und beim Rückfall auf die lokale CA, auf
`data/caddy/pki/authorities/local/root.crt`. Caddy legt die Datei erst beim ersten Start an. Der Server liest sie
deshalb bei jeder Anfrage neu.

### 4.2 Caddy

`deploy/Caddyfile` bekommt einen HTTP-Block. Eine eigene `http://`-Seite schaltet Caddys automatische Umleitung für
diesen Host ab, darum leitet der Block selbst um:

```
http://{$MELDI_HOST} {
	handle /zertifikat* {
		reverse_proxy 127.0.0.1:8000
	}
	handle {
		redir https://{host}{uri} 308
	}
}
```

Syntax mit `caddy adapt` geprüft. `Caddyfile.zertifikat` bekommt diesen Block nicht.

### 4.3 Startfenster

- (Nach dem Handtest geändert: Beide QR-Codes stehen nebeneinander, links „1. Zertifikat“, rechts „2. Melder“, ohne Umschalter.)
  In der Betriebsansicht im lokalen Modus ein Knopf **„QR: Zertifikat“** unter dem QR-Code. Er wechselt zwischen dem
  Melder-QR und dem Zertifikat-QR (`http://<host>/zertifikat`), Beschriftung dann „QR: Melder“.
- Text neben dem Zertifikat-QR: „Einmal je Handy: Code scannen, Zertifikat laden und installieren. Danach den
  Melder-Code scannen.“ und der Fingerabdruck in Kurzform (erste und letzte vier Bytes) zum Vergleich mit der Seite.
- Fehlt `root.crt` noch (Caddy startet gerade), steht „Zertifikat wird erzeugt…“. Das Startfenster prüft im
  bestehenden Takt erneut.
- Bei deSEC kein Knopf.

## 5. Doku

- `docs/betrieb.md`, „HTTPS-Zertifikat“: Verbindungsart im Startfenster, Tabelle aus dem Ziel. Variante A: neuer Ort
  `data\caddy\`, Zertifikat-QR statt Datei suchen, Schritte für Android, iOS, Firefox unter Android. **`data\caddy\`
  enthält den privaten Schlüssel der CA:** Wer ihn hat, kann sich gegenüber allen Handys mit installiertem Root als
  beliebige Website ausgeben. Nur auf dem ELW-Rechner, nie weitergeben, bei Verdacht `data\caddy\` löschen und das Root
  auf allen Geräten ersetzen. Bei einem Rechnertausch `data\caddy\` mitnehmen, dann bleibt das Root gültig.
- Variante B: Der `hosts`-Eintrag (Schritt 7) entfällt, ebenso der Satz zu `https://localhost`. Hinweis auf die
  Namensauflösung ohne Internet.
- Tabelle der Dateien im Datenordner: `data\caddy\` ergänzen.
- `docs/architecture.md`: Verbindungsart, `localhost` am ELW-Rechner, `/zertifikat`.
- `ROADMAP.md`: deSEC aus „Zurückgestellt“ in die Technik holen. Handtest `hosts`-Eintrag streichen. Die Handtests aus
  Abschnitt 7 aufnehmen.
- `deploy/start-dev.sh`: `MELDI_CADDY_DIR` setzen (sonst landet die CA wieder im Profil).

## 6. Tests

Keine Zertifikatsdateien ins Repository (`leak_check.py` lehnt sie ab). Testzertifikate zur Laufzeit mit
`cryptography` erzeugen, wie in den vorhandenen Tests zu `zertifikat.py`.

**`tests/test_starter.py` bzw. `tests/test_verbindung.py` (neu):**

- Vorgabe ohne `einstellungen.json`: mit `zertifikat.json` → `desec`, ohne → `lokal`. Speichern und Laden.
  Kaputte Datei → Vorgabe.
- Gespeichert `desec`, `zertifikat.json` fehlt → Start mit `lokal`.
- `lokal`: lego wird nie aufgerufen, auch wenn `zertifikat.json` existiert (Fake-Programm, das bei Aufruf fehlschlägt).
- `caddy_umgebung`: `MELDI_CADDY_DIR` in Schrägstrich-Form. Kein Token, kein Geheimnis (bestehender Test erweitern).
- `server_umgebung`: `MELDI_CA_ROOT` bei `lokal` gesetzt, bei aktivem deSEC nicht.
- `uebernimm_alte_ca`: alter Ort mit vier Dateien → kopiert, Inhalt gleich. Ziel hat schon `root.crt` → nichts
  überschrieben. Kein alter Ort → `None`. Nur `root.crt` ohne `root.key` → nicht übernommen. Unter Linux Modus
  `0o600` der Schlüssel (unter Windows überspringen).
- `fingerabdruck`: gegen `hashlib.sha256` über die DER-Form, fehlende und kaputte Datei → `None`.
- Ziel von „Im Browser öffnen“: `http://localhost:8000/elw/#z=…`, auch wenn Caddy läuft (Funktion herauslösen, die das
  Ziel berechnet, und diese testen).
- Warnung bei Host `localhost` und `127.0.1.1`.
- Caddyfiles: mit `caddy adapt` (überspringen, wenn `caddy` fehlt, die CI hat es nicht): `storage` und
  `install_trust: false` in beiden, `/zertifikat*` als einzige Weiterleitung per HTTP, kein `localhost`-Block mehr.

**`tests/test_api.py`:**

- `/zertifikat` ohne Anmeldung: `200`, HTML, enthält den Fingerabdruck, keine externe URL.
- `/zertifikat/meldi-root.crt`: Bytes gleich der Datei, Content-Type, Content-Disposition.
- Ohne `MELDI_CA_ROOT` bzw. ohne Datei: `404`.
- Pfadanhänge wie `/zertifikat/../root.key` oder `/zertifikat/root.key`: `404`.

**`tests/test_rechte.py`:** Beide Routen mit `ALLE` in `MATRIX`, falls die Matrix Routen außerhalb von `/api` prüft.

**UI-Test (`tests/ui/test_verbindung.py`, neu):** ELW-Ansicht über `http://localhost:<port>` mit
`cookie_secure=True` in Chromium: anmelden, eine Nachricht kommt live an. Zeigt, dass `Secure`-Cookie und WebSocket auf
`localhost` ohne HTTPS funktionieren. Falls der UI-Server auf `127.0.0.1` läuft, für diesen Test `localhost` nehmen.

## 7. Handtests

1. **Linux, lokal:** Start mit „Lokal“. `data/caddy/` entsteht, die CA vom Snap-Pfad ist übernommen (Fingerabdruck
   gleich `07:D8:B8:…`). „Im Browser öffnen“ geht ohne Warnung auf `http://localhost:8000/elw/`, Live-Ansicht läuft.
2. **Firefox und Edge bzw. Chrome am ELW-Rechner:** Anmelden über `http://localhost:8000`, Seite neu laden (Cookie
   bleibt), Sprachaufnahme in der ELW-Ansicht. Firefox ist nicht im UI-Test, darum hier.
3. **Android:** Zertifikat-QR scannen, Seite erscheint per HTTP, Zertifikat laden und installieren, Melder-QR scannen,
   Seite ohne Warnung, Sprachaufnahme und Foto. Firefox unter Android einmal mit.
4. **iPhone:** wie 3, mit „Profil installieren“ und Vertrauenseinstellungen.
5. **Neustart und Update:** Fingerabdruck bleibt gleich, die Handys öffnen ohne Warnung. Nach einer Woche (neues
   Zwischenzertifikat) ebenso.
6. **Nichts sonst per HTTP:** `curl -i http://<ip>/` → `308` auf HTTPS. `curl -i http://<ip>/api/health` → `308`.
   `curl http://<ip>/zertifikat/root.key` → `404`.
7. **Windows:** vorhandene CA unter `%AppData%\Caddy` wird übernommen, ein Handy mit dem alten Root öffnet ohne
   Warnung. Keine Rückfrage zum Installieren eines Zertifikats beim Start von Caddy.
8. **deSEC:** die Schritte aus der bisherigen Erprobung, ohne `hosts`-Eintrag. „Im Browser öffnen“ geht auf
   `localhost`.

## 8. Fertig, wenn

- Verbindungsart wählbar und gemerkt, „Lokal“ startet nie lego.
- ELW-Rechner über `http://localhost:8000` in beiden Arten, kein Zertifikat am ELW-Rechner nötig.
- CA unter `data/caddy/`, alte CA übernommen, `skip_install_trust`.
- Zertifikat-QR im Startfenster, Seite und Datei per HTTP, alles andere per HTTP umgeleitet.
- Tests aus Abschnitt 6 grün, `python tools/regression.py voll` grün, Doku angepasst.

## Aufteilung für die Umsetzung

Zwei Agenten parallel, strikt getrennte Dateien, keiner committet:

- **Agent Startfenster:** `starter/verbindung.py`, `starter/prozesse.py`, `starter/fenster.py`, `deploy/Caddyfile`,
  `deploy/Caddyfile.zertifikat`, `deploy/start-dev.sh`, `tests/test_starter.py`, `tests/test_verbindung.py`.
  Abschnitte 1, 2, 3, 4.2 und 4.3.
- **Agent Server:** `api/zertifikat.py`, `services/ca.py`, `config.py` (`ca_root`), Router in `main.py`,
  `tests/test_api.py`, `tests/test_rechte.py`, `tests/ui/test_verbindung.py`. Abschnitt 4.1 und der UI-Test.
  Den Fingerabdruck rechnet `services/ca.py` selbst (eine Zeile mit `cryptography`), `starter` und `services` sollen
  sich nicht importieren.

Danach Doku (Abschnitt 5), `regression.py voll`, Review.

## Nicht Teil dieses Plans

- **Namensauflösung ohne Internet für deSEC** (DNS-Dienst am ELW-Rechner oder Eintrag im Router), siehe ROADMAP.md
  „Betrieb ohne Internet“.
- **Eigene CA mit Name Constraints:** Das Root von Caddy darf Zertifikate für beliebige Namen ausstellen. Eine eigene,
  auf die WLAN-Adresse und den Meldi-Namen beschränkte CA (Caddy kann sie über `pki { ca local { root … } }` nutzen)
  würde das Risiko auf Privathandys senken. Eigener Plan, falls gewünscht.
- Zertifikat-QR auch in der ELW-Ansicht unter „Zugang“.
- Auswahl der WLAN-Adresse im Startfenster, wenn der Rechner mehrere hat. Bis dahin `MELDI_HOST`.
- Verbindungsart im laufenden Betrieb umschalten.
