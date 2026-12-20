# Meldi – Betrieb und Installation

Architektur: [architecture.md](architecture.md)

> **Stand:** Startfenster, Windows-Skripte und Caddy-Konfiguration sind noch nicht auf einem Windows-Rechner
> getestet.

> **Achtung:** Wer den QR-Code eines Einsatzes hat, kommt bis zum Einsatzende hinein. Den Beobachter- und den ELW-Code
> nur gezielt zeigen, keinen Code per Messenger verschicken (siehe [Zugang](#zugang)).

## Installation unter Windows

**Voraussetzungen:** Windows 10 oder 11 (64 Bit) und Internet während der Installation. Python, uv, Caddy und Node.js
müssen nicht vorhanden sein.

1. Unter [Releases](https://github.com/Skyblade14/Meldi/releases) `meldi-<Version>-windows-x64.zip` laden und entpacken.
   Prüfsumme vergleichen: `Get-FileHash <Datei>` gegen `SHA256SUMS`.
2. `installieren.cmd` doppelklicken. Windows kann davor warnen, weil das Paket nicht signiert ist. Der Installer
   - legt `C:\Meldi` an (anderer Ort: `installieren.cmd -Ziel D:\Meldi`),
   - lädt Python 3.12 und die Bibliotheken, geprüft gegen die Hashes aus `uv.lock`,
   - installiert auch die Pakete für alle Sprachmodelle (das Modell selbst lädst du danach im Startfenster),
   - legt die Verknüpfung „Meldi“ auf dem Desktop an,
   - fragt nach der Firewall-Regel: eingehend TCP 443 und 80, **nur für das private Netz**.
3. Wird der Rechner unter einer anderen Adresse erreicht als seiner ersten IP, die Umgebungsvariable `MELDI_HOST` setzen.
   Mit einem Zertifikat über deSEC gilt stattdessen der erste Name aus `zertifikat.json` (siehe
   [HTTPS-Zertifikat](#https-zertifikat)).
4. NAS einrichten (siehe [NAS](#nas)).

**Ablage auf dem Rechner:**

| Ordner | Inhalt |
|---|---|
| `C:\Meldi\versionen\<Version>\` | App mit eigenem `.venv`. Die letzten drei Versionen bleiben erhalten |
| `C:\Meldi\aktiv` | Verweis auf die laufende Version |
| `C:\Meldi\data\` | Datenbanken, Modelle, Logs, Sicherungen. `data\` meint unten immer diesen Ordner |
| `C:\Meldi\data\zertifikat.json`, `data\zertifikat\` | Nur mit Zertifikat über deSEC: Einstellungen mit Token, Konto und Zertifikat von lego |
| `C:\Meldi\data\caddy\` | Lokale Zertifizierungsstelle von Caddy samt **privatem Schlüssel** (siehe [Variante A](#variante-a-lokale-zertifizierungsstelle)) |
| `C:\Meldi\data\einstellungen.json` | Zuletzt gewählte Verbindungsart im Startfenster. Nur ohne Caddy (eigener Reverse Proxy) zusätzlich `adresse` (öffentliche Adresse für die QR-Codes, ohne sie gibt es keine QR-Codes, auch nicht unter „Zugang“ im ELW), `lauschadresse` (Vorgabe `127.0.0.1`), `port` (Vorgabe `8000`) und `proxy_adressen` (Liste, Vorgabe `["127.0.0.1"]`, nie `*`). Mit Caddy werden diese vier ignoriert. Ohne Vorbau läuft Meldi nur, wenn weder `deploy\bin\caddy.exe` noch ein `caddy` im `PATH` liegt, siehe Seite „Eigener Reverse Proxy“ in der Nutzerdoku |
| `C:\Meldi\python\`, `C:\Meldi\uv-cache\` | Python und Paket-Zwischenspeicher, lassen sich neu herunterladen |

**Sprachmodell wählen und herunterladen:** Der Installer lädt kein Sprachmodell. Im Startfenster steht unter der
Verbindungsart der Abschnitt „Spracherkennung“ mit drei Modellen: Cohere Transcribe 2.0 Nano (Vorgabe, ~0,9 GB,
braucht etwa 2 GB Arbeitsspeicher), Cohere Transcribe 2.0 (~4,3 GB, etwa 8,6 GB Arbeitsspeicher) und Whisper
large-v3-turbo (~1,6 GB, etwa 2 GB). Whisper versteht Funktionsnamen und Feuerwehrkürzel (RTW, C-Rohr) am besten, die
Cohere-Modelle erkennen ganze Sätze und Ortsnamen genauer, kennen aber keine Kürzel. Darunter steht, ob das Modell
„vorhanden“, „nicht geladen“ oder „beschädigt“ ist. Fehlt es, erscheint **Herunterladen**. Der Fortschritt steht in
Prozent daneben, **Abbrechen** hält den Download an, und der nächste Versuch macht dort weiter. Die Wahl wird gemerkt
(`modell` in `einstellungen.json`). Ist der Arbeitsspeicher kleiner als der des Modells plus 4 GB Reserve, zeigt das
Fenster einen gelben Hinweis, sperrt die Wahl aber nicht. Wird mit fehlendem Modell gestartet, fragt das Fenster
„Ohne Spracherkennung starten?“ (tippen geht immer) und bietet ein vorhandenes Whisper an. Im Betrieb zeigt die Zeile
„Spracherkennung“ „bereit (Modellname)“. Gewechselt wird über „Server beenden“ und neu starten.

Der Download ist die einzige Verbindung nach außen, die Meldi von sich aus aufbaut, und nur auf deinen Klick: Er holt
das Modell von `huggingface.co` (ohne Telemetrie) und prüft die SHA-256-Prüfsumme der Gewichte, bei Abweichung werden sie
gelöscht. Es gibt keinen automatischen Download und keine Update-Prüfung, der Server bleibt offline. Die Einrichtung
braucht also immer Internet, der Einsatz nicht. Alternative ohne Fenster, im Ordner `C:\Meldi\aktiv\backend`:
`.venv\Scripts\python.exe -m app.cli modell laden <kennung>` (Kennungen: `whisper-turbo`, `cohere-2`, `cohere-2-nano`).

**Visual-C++-Runtime:** Die Cohere-Modelle brauchen die **Microsoft Visual C++ Redistributable (x64)**. Fehlt sie,
weist der Installer darauf hin und installiert trotzdem weiter. Fehlerbild: Spracherkennung rot, im Startfenster „Modell
konnte nicht geladen werden“, im Log `WinError 126` bei `import torch`. Abhilfe: die Redistributable von Microsoft
installieren und Meldi neu starten.

### Update

Startfenster schließen, das neue ZIP entpacken und dessen `installieren.cmd` starten. Das braucht wieder Internet, im
Einsatz wird keines gebraucht. Erst wenn die neue Version vollständig installiert ist, sichert der Installer die
Datenbanken nach `data\sicherung\<alte Version>\` und stellt um. Bricht der Download ab, bleibt die alte Version aktiv.
Datenbank-Migrationen laufen beim ersten Öffnen eines Einsatzes.

### Zurück zur vorigen Version

`C:\Meldi\versionen\<Version>\installieren.cmd -Zurueck` braucht kein Internet. Hat das Update das Datenbankschema
geändert, gehen die Datenbanken auf den Stand vor dem Update zurück, denn alte Software versteht neuere nicht. Der neuere
Stand bleibt unter `data\sicherung\vor-rueckweg-<Zeit>\` liegen.

### Aus dem Quellcode (Entwicklung)

Braucht uv und Node.js: `npm ci; npm run build` in `frontend\`, `uv sync --extra cohere` und `uv run meldi modell laden cohere-2-nano` in `backend\`,
Meldis Caddy mit `python tools\caddy_bauen.py` bauen (braucht Go, Version in `deploy\caddy\go.mod`, landet in
`deploy\bin\caddy.exe`), für das Zertifikat über deSEC auch `lego.exe` (oder lego im `PATH`). Gestartet wird
über `backend\.venv\Scripts\meldi-start.exe`.

## Einsatz starten

`meldi-start` öffnet das Startfenster. Dort den Einsatzordner auf der NAS wählen (`\\nas\…` oder verbundenes
Laufwerk), den Einsatznamen eintragen und die **Verbindung** wählen: „Lokal“ oder „deSEC“ (siehe
[HTTPS-Zertifikat](#https-zertifikat)). Die Wahl bleibt für den nächsten Start gespeichert.

- **Neuer Ordner:** Es entsteht ein neuer Einsatz mit den Standard-Funktionen.
- **Ordner mit vorhandenem Einsatz:** Das Fenster zeigt Name, Beginn und Nachrichtenzahl und bietet „Einsatz
  fortsetzen“ an.
- **Das Fenster bleibt offen**, solange der Server laufen soll. Schließen geht nur nach Rückfrage und stoppt Server
  und HTTPS. Der Einsatz bleibt dabei offen und lässt sich wieder öffnen.
- **NAS ausgefallen:** Das Absenden schlägt mit einer Fehlermeldung fehl. Die ELW-Ansicht zeigt es schon vorher rot an
  (siehe [Technik im Blick](#technik-im-blick)). Einen neuen Einsatz in einem lokalen Ordner öffnen und dort
  weiterarbeiten.
- **Einsatzordner gelöscht:** Das Fenster zeigt eine rote Warnung. Unter den bekannten Einsätzen „In neuem Ordner
  fortsetzen“ wählen. Nachrichten und Protokolle werden aus der Datenbank neu geschrieben und die Nummerierung läuft
  weiter. Audio und Fotos sind nur über Snapshots oder den Papierkorb der NAS zu retten.

**Aufrufen:** Am ELW-Rechner öffnet „Im Browser öffnen“ im Startfenster die ELW-Ansicht gleich mit dem ELW-Code, immer
über `http://localhost:8000`. Der ELW-Rechner braucht dafür kein Zertifikat: `localhost` gilt im Browser als sicher,
Mikrofon und Anmeldung funktionieren. Die Handys scannen einen QR-Code (siehe [Zugang](#zugang)) und tragen danach Name und Funktion ein. Die Namen sind nur
Angaben der Person, sie werden nicht geprüft. Wer gerade angemeldet ist, zeigt in der ELW-Ansicht die Schaltfläche
„Angemeldet“.

**Meldungen per Funk oder Telefon** erfasst das ELW über „Nachricht erfassen“. Der Link öffnet die
Melder-Ansicht im selben Browser, angemeldet mit der ELW-Funktion. Achtung: „Abmelden“ dort meldet auch die
ELW-Ansicht ab (gemeinsame Sitzung). Den Melder-Tab einfach schließen.

**Zum Testen ohne Dienste:** `deploy\start-dev.ps1 -HostName <IP>`. Es gibt die Links mit den Codes aus, ebenso
`uv run meldi zugang --adresse <URL>` im Ordner `backend`.

## Technik im Blick

In der ELW-Ansicht zeigt der Knopf „Technik“ in der Kopfzeile, ob die Technik trägt. Der Punkt am Knopf hat die Farbe der
schlechtesten Stufe, bei Rot erscheint zusätzlich eine Leiste unter der Kopfzeile. Das Panel zeigt je Bereich Wert und
Hinweis. Es fragt alle 15 s ab, „Jetzt prüfen“ fragt sofort und prüft die Einsatzablage neu. Ein Ausfall der NAS
(z. B. gezogenes Kabel) zeigt sich deshalb erst nach 15 bis 30 s als Rot. Sehen kann es nur das ELW. Die Schwellen sind Startwerte und werden nach dem Praxistest angepasst.

| Bereich | Gelb | Rot |
|---|---|---|
| Spracherkennung | Modell lädt noch, 3 oder mehr Aufnahmen in der Warteschlange, mittlere Antwortzeit über 10 s | Modell konnte nicht geladen werden, Spracherkennung abgeschaltet (`MELDI_STT_ENABLED=false`) |
| Einsatzablage (NAS) | weniger als 5 GB frei | nicht beschreibbar, antwortet seit mehr als 5 s nicht, weniger als 1 GB frei, letztes Absenden nicht geschrieben |
| Rechner (lokal) | weniger als 5 GB frei | weniger als 1 GB frei |

Grau bedeutet: Der Server antwortet nicht, das Panel zeigt die letzten Werte.

- **Spracherkennung gelb („lädt“):** Nach dem Start dauert das Laden des Modells etwas. Bis dahin tippen die Melder.
  Bleibt es gelb, im Startfenster nachsehen.
- **Spracherkennung rot:** Die Melder müssen tippen, Absenden und Anzeigen laufen weiter. Beim Ladefehler steht im
  Startfenster „Modell konnte nicht geladen werden“ mit dem Pfad zum Log. Meist fehlt das Modell: Im Startfenster
  „Herunterladen“ klicken (oder `meldi modell laden <kennung>`), das braucht Internet. Steht `WinError 126` im Log, fehlt die Visual-C++-Runtime
  (siehe Installation). Danach Meldi neu starten.
- **Spracherkennung gelb (Warteschlange, Antwortzeit):** Es sprechen viele gleichzeitig, oder der Rechner ist
  ausgelastet. Andere Programme schließen.
- **Einsatzablage rot:** NAS prüfen: Kabel, Strom, Laufwerk verbunden? Nach dem Beheben „Jetzt prüfen“. Ist das letzte
  Absenden fehlgeschlagen, kann eine Nachricht fehlen: Die Melder senden erneut, nicht übermittelte Nachrichten stehen
  in der Liste auf dem Handy. Bleibt die NAS aus, einen neuen Einsatz in einem lokalen Ordner öffnen (siehe
  [Einsatz starten](#einsatz-starten)). Die Meldung „letztes Absenden“ verschwindet mit dem nächsten erfolgreichen
  Absenden oder Statuswechsel.
- **Platz knapp (NAS oder Rechner):** Platz schaffen. Auf der NAS alte Einsätze verschieben, auf dem Rechner alte
  Einsätze unter `data\einsaetze` zuerst sichern (siehe [Datensicherung](#datensicherung)), erst dann entfernen.

## Zugang

Jeder Einsatz hat drei Zugangscodes, je einen für Melder, Beobachter und ELW. Ein neuer Einsatz bekommt neue, die alten
verfallen. Der Code steckt im QR-Code. Die App entfernt ihn nach dem Scan aus der Adressleiste und speichert ihn nicht
auf dem Handy. Wer die Seite neu lädt, ohne angemeldet zu sein, scannt neu.

| Code | Erlaubt | Wo zu sehen |
|---|---|---|
| Melder | Melder-Ansicht | ELW-Ansicht unter „Zugang“, jedes angemeldete Melder-Handy unter „Zugang“ (oben rechts) |
| Beobachter | Beobachter-Ansicht (liest alle Nachrichten) | nur ELW-Ansicht unter „Zugang“ |
| ELW | alle drei Ansichten | nur ELW-Ansicht unter „Zugang“ und über „Im Browser öffnen“ im Startfenster |

Unter „Zugang“ druckt „Drucken“ einen einzelnen Code auf ein eigenes Blatt, mit Einsatz, Rolle und Erklärung, aber ohne
den Code als Text. Ausdrucke nach dem Einsatz vernichten. Nach „Code ersetzen“ gilt ein Ausdruck nicht mehr.

- **Zeigen statt verschicken:** Die Handys scannen den Code mit der eingebauten Kamera-App vom Bildschirm. Kein Foto
  des Codes und kein Versand per Messenger, beides gibt den Zugang an Dritte weiter. Scanner-Apps mit eigenem Verlauf
  oder Bilderkennung in der Cloud meiden.
- **Ausdrucke** des Codes nach dem Einsatz vernichten.
- **Code ersetzen:** In der ELW-Ansicht unter „Zugang“ je Rolle. Alle Geräte, die mit dem alten Code angemeldet sind,
  sind sofort abgemeldet und brauchen den neuen. Die eigene Anmeldung bleibt. Anlass: ein Code ist in falsche Hände
  geraten, oder unter „Angemeldet“ steht jemand, der nicht dazugehört.
- **Falsche Codes** stehen im Server-Log (`data\logs\server.log`), ohne den Code selbst. Nach mehr als 20 in einer Minute
  weist der Server weitere falsche Codes eine Minute lang ab und vermerkt das als Warnung.

## NAS

Die NAS steht neben dem ELW-Rechner und ist per Kabel verbunden. Auf ihr liegt die Einsatzablage, die Datenbank
bleibt lokal.

- Schreiben und Löschen im Freigabeordner nur für das Windows-Konto des ELW-Rechners, alle anderen höchstens lesen.
- Snapshots oder Papierkorb für den Freigabeordner aktivieren. Nur das rettet gelöschte Aufnahmen und Fotos.
- **Datensicherung ist Sache des Betreibers.** Meldi sichert nicht selbst. Die Einsatzablage enthält jede abgesendete
  Nachricht vollständig (`nachricht.json`, `protokoll.jsonl`, Aufnahmen, Fotos). Wer die NAS sichert, hat damit alle
  Nachrichten. Die Datenbank auf dem ELW-Rechner lässt sich daraus nicht wiederherstellen, ist für die Nachrichten
  aber nicht nötig.
- Das Laufwerk unter demselben Konto verbinden, unter dem `meldi-start` läuft.

## Netzwerk

| Variante | Bewertung |
|---|---|
| **ELW-WLAN** (Router oder Access Point am Fahrzeug) | Einfach, kein Internet nötig, aber begrenzte Reichweite. **Empfohlen für den PoC.** |
| **WireGuard-VPN** über Mobilfunk | Für Melder außerhalb der WLAN-Reichweite. Braucht einen erreichbaren VPN-Endpunkt: am Feuerwehrhaus (Festnetz + DynDNS) oder ein LTE-Tarif mit fester öffentlicher IP (Business/M2M-APN). Auf den Handys: WireGuard-App + QR-Code. |
| Port öffnen, Zugriff über IP | **Nicht empfohlen.** Mobilfunk-Router haben meist keine feste und oft keine öffentliche IP (Carrier-NAT), dann funktioniert es gar nicht. Wenn doch, stünde die App mit sensiblen Daten offen im Internet. |

## HTTPS-Zertifikat

Browser geben das Mikrofon nur über HTTPS frei, und der Service Worker der Melder-Seite braucht es auch. Die Handys
kommen deshalb immer über HTTPS herein. Wie sie dem Zertifikat vertrauen, bestimmt die **Verbindung** im Startfenster:

| Wer | „Lokal“ (Variante A) | „deSEC“ (Variante B) |
|---|---|---|
| ELW-Rechner | `http://localhost:8000` | `http://localhost:8000` |
| Handys | HTTPS mit lokaler Zertifizierungsstelle, Root-Zertifikat einmal je Gerät installieren | HTTPS mit Let's Encrypt, keine Installation |
| Voraussetzung | keine | `zertifikat.json`, Internet oder lokaler DNS-Eintrag im ELW-Router |

„deSEC“ lässt sich nur wählen, wenn `zertifikat.json` eingerichtet ist. Gewechselt wird auf der Startseite des
Startfensters, also mit Server beenden und neu starten.

### Variante A: lokale Zertifizierungsstelle

Caddy erzeugt eine eigene Zertifizierungsstelle (`tls internal`) und legt sie in `data\caddy\` ab. Sie bleibt über
Updates, Windows-Benutzer und Neustarts gleich. Ältere Versionen von Meldi hatten sie im Benutzerprofil
(`%AppData%\Caddy`). Das Startfenster übernimmt sie von dort beim ersten Start einmalig, bereits eingerichtete Handys
funktionieren weiter. Dass die Übernahme erledigt ist, merkt es sich in `data\einstellungen.json`
(`ca_uebernahme_geprueft`, entfernen erzwingt eine neue Übernahme). Caddy trägt das Root-Zertifikat nicht ins System
ein, der ELW-Rechner braucht es nicht.

**Root-Zertifikat aufs Handy (einmal je Gerät):**

1. In der ELW-Ansicht unter „Zugang“ den ersten QR-Code „Zertifikat (einmal je Handy)“ mit dem Handy scannen (er
   lässt sich wie die anderen ausdrucken). Er öffnet per HTTP die Seite `http://<Adresse>/zertifikat` mit Anleitung
   und Fingerabdruck. Der Fingerabdruck muss mit dem unter „Zugang“ bzw. auf dem Ausdruck übereinstimmen.
2. „Zertifikat laden“ und installieren:
   - **Android:** *Einstellungen → Sicherheit → Verschlüsselung & Anmeldedaten → Zertifikat installieren →
     CA-Zertifikat*, dann die geladene Datei wählen.
   - **iPhone:** Das Profil installieren (*Einstellungen → Profil geladen*), danach unter *Einstellungen → Allgemein →
     Info → Zertifikatsvertrauenseinstellungen* das Vertrauen aktivieren.
   - **Firefox unter Android** nutzt die Zertifikate des Systems nur mit *Einstellungen → Über Firefox* (fünfmal auf
     das Logo tippen) → *Secret Settings → Use third party CA certificates*. Einfacher: Chrome verwenden.
3. Den Melder-Code scannen. Die Seite öffnet ohne Warnung.

Per HTTP sind nur diese Seite und die Datei erreichbar, alles andere leitet Caddy auf HTTPS um.

**`data\caddy\` enthält den privaten Schlüssel der Zertifizierungsstelle.** Wer ihn hat, kann sich gegenüber allen
Handys mit installiertem Root als beliebige Website ausgeben. Den Ordner nie weitergeben und nicht auf die NAS legen.
Bei einem Rechnertausch mitnehmen, dann bleibt das Root auf den Handys gültig. Bei Verdacht auf Missbrauch
`data\caddy\` löschen, Meldi neu starten und das Root auf allen Geräten ersetzen, das alte dort entfernen. Caddy
erzeugt dann eine neue Zertifizierungsstelle, eine alte aus `%AppData%\Caddy` übernimmt das Startfenster nicht noch
einmal. Liegt dort noch eine, den Ordner `%AppData%\Caddy\pki` ebenfalls löschen.

Für Privathandys im Dauerbetrieb ist die Installation lästig, dafür gibt es Variante B.

### Variante B: Let's Encrypt über deSEC (empfohlen für Privathandys)

**Prinzip:**
- Die Handys öffnen `https://meldi.<name>.dedyn.io/`. Der Name zeigt auf die **private** Adresse des ELW-Rechners im
  ELW-WLAN. deSEC e.V. betreibt `dedyn.io` kostenlos.
- Das Startfenster holt das Zertifikat mit `lego` (`deploy\bin\lego.exe`, im Paket enthalten) per DNS-Challenge: lego
  legt bei deSEC kurz einen TXT-Eintrag unter `_acme-challenge.meldi.<name>` an, Let's Encrypt prüft ihn. Dafür muss
  **kein Port geöffnet** werden.
- Caddy liefert das Zertifikat als Datei aus (`deploy/Caddyfile.zertifikat`). Der ELW-Rechner selbst geht über
  `http://localhost:8000` und braucht weder den Namen noch einen `hosts`-Eintrag.
- Internet braucht nur lego, und nur, wenn das Zertifikat fällig ist. Dabei gehen keine Einsatzdaten hinaus, nur die
  Namen und der Challenge-Eintrag. Im Betrieb ist das die einzige Verbindung nach außen, das Sprachmodell lädt das Startfenster nur
  auf deinen Klick bei der Einrichtung. Auf Updates prüft Meldi nie.

#### Einrichtung (einmalig)

1. **deSEC-Konto** auf desec.io für die Feuerwehr anlegen, mit einem **Funktionspostfach, das gelesen wird**: Dort
   kommt die Warnung vor dem Verfall an (siehe unten). Je Konto gibt es einen Namen direkt unter `dedyn.io`. Einen
   neutralen Namen ohne Bezug zu Feuerwehr oder Ort wählen, denn Zertifikate stehen in öffentlichen
   Certificate-Transparency-Logs.
2. **Subdomain** `meldi.<name>.dedyn.io` verwenden, nicht den Namen selbst. Daneben bekommt der spätere
   Mobilfunk-Betrieb `mobil.<name>` ([Konzept Fernzugriff](konzept-fernzugriff.md)). Subdomains zählen bei deSEC nicht
   als weiterer Name.
3. **Feste Adresse:** Im ELW-Router eine DHCP-Reservierung für den ELW-Rechner einrichten. Im deSEC-Webinterface einen
   A-Record für `meldi.<name>` auf diese WLAN-Adresse anlegen, von Hand und ohne DynDNS.
4. **Token** bei deSEC anlegen, ohne Recht zur Token-Verwaltung. Mit Token-Richtlinien beschränken: eine
   Standard-Richtlinie ohne Schreibrecht und eine mit Schreibrecht nur für Domain `<name>.dedyn.io`, Subname
   `_acme-challenge.meldi`, Typ `TXT`. So kann der Token weder den A-Record noch andere Namen ändern.
5. **`zertifikat.json`** in `data\` anlegen (UTF-8, der Windows-Editor reicht):

   ```json
   {
     "namen": ["meldi.<name>.dedyn.io"],
     "desec_token": "<Token aus Schritt 4>",
     "email": "<Funktionspostfach>"
   }
   ```

   | Feld | Pflicht | Bedeutung |
   |---|---|---|
   | `namen` | ja | Liste mit mindestens einem DNS-Namen. Der erste ist der WLAN-Name: Mit ihm beginnen die Links in den QR-Codes, auch wenn `MELDI_HOST` gesetzt ist. Ein Zertifikat gilt für alle Namen der Liste |
   | `desec_token` | ja | Token aus Schritt 4 |
   | `email` | nein | Kontaktadresse des Kontos bei Let's Encrypt. Wenn, dann ein Funktionspostfach, nie eine private Adresse |
   | `server` | nein | ACME-Server als Kurzname oder `https://`-Adresse, z.B. `letsencrypt-staging` zum Ausprobieren. Ohne Angabe Let's Encrypt |

   Die Datei liegt im Datenordner und bleibt bei Updates erhalten. Ist sie fehlerhaft, nennt das Startfenster den Grund,
   nie den Token.
6. **Router:** Im ELW-Router eine Ausnahme vom DNS-Rebind-Schutz für `meldi.<name>.dedyn.io` eintragen (FRITZ!Box:
   *Heimnetz → Netzwerk → Netzwerkeinstellungen*). Sonst verwirft der Router die Antwort mit der privaten Adresse, und
   die Handys finden den Rechner nicht.
7. **Erster Start mit Internet:** Im Startfenster „deSEC“ wählen und einen Übungseinsatz starten. Das Startfenster zeigt „Zertifikat wird geholt…“, danach
   „Zertifikat: gültig bis …“ und die Adresse `https://meldi.<name>.dedyn.io/`. Ein Handy im ELW-WLAN öffnet die Seite
   ohne Warnung.
8. **CAA-Eintrag erst jetzt:** Er erlaubt nur Let's Encrypt, nur das eigene Konto und nur die DNS-Challenge. Dann
   bekommt niemand sonst ein Zertifikat für den Namen, auch nicht, wer später das Relay betreibt. Die Konto-URI entsteht
   beim ersten Lauf von lego, deshalb diese Reihenfolge. Sie steht im Feld `accountURL` (unter `registration`) in
   `data\zertifikat\accounts\acme-v02.api.letsencrypt.org\<email>\account.json`. Ohne `email` heißt der Ordner
   `noemail@example.com`. Im deSEC-Webinterface am Namen selbst (Subname leer, gilt so auch für `meldi.<name>` und
   später `mobil.<name>`) eintragen:

   ```
   0 issue "letsencrypt.org; accounturi=<accountURL>; validationmethods=dns-01"
   ```

   Ein neues Konto bei Let's Encrypt braucht danach einen neuen CAA-Eintrag. Das passiert, wenn `email` oder `server`
   in `zertifikat.json` geändert wird oder `data\zertifikat\accounts\` verloren geht.

#### Was das Startfenster beim Start tut

Bei jedem Einsatzstart mit „deSEC“ liest das Startfenster `zertifikat.json` und das vorhandene Zertifikat
(`data\zertifikat\certificates\meldi.crt` und `.key`). Brauchbar ist es, wenn es noch gilt und den ersten Namen enthält.
Ein Test-Zertifikat (Staging) ist nur brauchbar, solange `server` in `zertifikat.json` Staging ist.

| Lage | Was passiert | Zeile „Zertifikat“ |
|---|---|---|
| Verbindung „Lokal“ | Variante A, lego läuft nie, auch mit `zertifikat.json` | nicht angezeigt |
| keine `zertifikat.json` | „deSEC“ ist nicht wählbar, Variante A | nicht angezeigt |
| `zertifikat.json` fehlerhaft | „deSEC“ ist nicht wählbar, das Startfenster nennt den Grund grau unter „Verbindung“. Variante A, lego läuft nicht | nicht angezeigt |
| brauchbar, mehr als 30 Tage Rest, Namen unverändert | Caddy startet mit dem Zertifikat. lego startet nicht, kein Internet nötig | „gültig bis …“ |
| brauchbar, höchstens 30 Tage Rest oder Namensliste geändert | Caddy startet sofort mit dem vorhandenen Zertifikat. lego erneuert danach im Hintergrund. Bei Erfolg startet Caddy kurz neu, die Handys verlieren kurz die Verbindung und bauen sie selbst wieder auf | „gültig bis …, wird erneuert…“, bei Misserfolg „…, Erneuerung fehlgeschlagen: …“ |
| kein brauchbares Zertifikat | lego läuft vor dem Start, höchstens 180 s („Zertifikat wird geholt…“). „Ohne Zertifikat starten“ oder Schließen des Fensters bricht ab. Ein vorhandenes, unbrauchbares Zertifikat stellt lego neu aus. Bei Misserfolg Variante A, rote Meldung | „gültig bis …“ bzw. „keins, lokale Zertifizierungsstelle“ |

lego schreibt nach `data\logs\lego.log`, die Erneuerung im Hintergrund gibt nach 600 s auf. Beim Schließen des
Startfensters bricht ein laufendes lego ab. Meldet lego Erfolg, passt das Zertifikat aber nicht (z.B. fehlt ein Name),
zeigt das Fenster das als fehlgeschlagene Erneuerung. Im laufenden Einsatz erneuert Meldi nur, wenn das Zertifikat in
höchstens 7 Tagen abläuft, höchstens einmal am Tag und mit kurzem Neustart von Caddy. Der Rechner sollte also in den
letzten 30 Tagen vor Ablauf einmal mit Internet starten. Let's Encrypt verkürzt die Laufzeit bis 2028 schrittweise auf 45 Tage, die 30 Tage sind
dafür schon ausgelegt.

#### Meldungen im Startfenster

| Meldung | Bedeutung | Was tun |
|---|---|---|
| grau unter „Verbindung“: „zertifikat.json fehlerhaft: …“, „deSEC“ nicht wählbar | Die Datei ist kein gültiges JSON, nicht UTF-8 oder ein Feld fehlt bzw. ist ungültig. Es läuft Variante A | Datei nach dem genannten Grund korrigieren, Startfenster schließen und neu öffnen |
| rot: „Kein Zertifikat: Handys ohne installiertes Zertifikat kommen nicht hinein (…)“ | lego hat kein Zertifikat bekommen, in Klammern die Ursache. Es läuft Variante A | Internet prüfen, `data\logs\lego.log` lesen, Token und Namen prüfen, dann neu starten. Bis dahin kommen nur Handys mit installiertem Root-Zertifikat hinein |
| rot: „Zertifikat abgelaufen: …“ | Das Zertifikat ist im laufenden Betrieb abgelaufen, die Handys zeigen eine Warnung | Internet herstellen, Meldi erneuert dann innerhalb eines Tages selbst, oder neu starten |
| gelb: „Erneuerung fehlgeschlagen, Internet prüfen.“ | Das Zertifikat gilt noch weniger als 14 Tage, die Erneuerung hat nicht geklappt | Bald mit Internet neu starten, die Ursache steht in der Zeile „Zertifikat“ und in `lego.log` |
| gelb: „Zertifikat läuft am … ab.“ | Weniger als 14 Tage Rest, noch kein Versuch fehlgeschlagen | Mit Internet starten |
| gelb: „Test-Zertifikat (Staging): Handys vertrauen ihm nicht.“ | `server` ist Staging | Nach dem Ausprobieren `server` entfernen |
| gelb: „DNS-Eintrag zeigt nicht auf diesen Rechner (…)“ | Der Name löst am ELW-Rechner weder auf eine eigene Adresse noch auf `127.0.0.1` auf | A-Record bei deSEC und WLAN-Adresse (DHCP-Reservierung) vergleichen |
| gelb: „Das Zertifikat wurde seit über vier Monaten nicht erneuert. …“ | Das Zertifikat ist älter als 120 Tage, deSEC droht den Namen zu löschen | Mit Internet starten oder auf die Warnmail von deSEC reagieren |

Die DNS-Prüfung nutzt den Namensdienst des ELW-Rechners und wartet höchstens 3 s. Ob die Handys
den Namen auflösen, zeigt nur ein Test mit einem Handy.

#### Verfall bei deSEC

Namen, die sechs Monate lang nicht geändert werden, löscht deSEC nach einer Warnmail mit vier Wochen Frist. Jede
Erneuerung des Zertifikats ändert den `_acme-challenge`-Eintrag und hält den Namen aktiv. Wird der ELW-Rechner länger
nicht mit Internet gestartet, muss jemand auf die Warnmail reagieren, sonst sind Name und A-Record weg.

#### Ausprobieren ohne Rate-Limits

Let's Encrypt stellt für dieselben Namen nur wenige Zertifikate pro Woche aus. Zum Ausprobieren von Token, Router und
Ablauf deshalb erst `"server": "letsencrypt-staging"` in `zertifikat.json` setzen. Die Testzertifikate kennen die
Handys nicht, die Warnung im Browser ist dann richtig. Das vor dem CAA-Eintrag tun: Das Testkonto hat eine andere
Konto-URI, mit CAA-Eintrag scheitert es. Danach `server` entfernen: Meldi erkennt das Testzertifikat und holt beim
nächsten Start ein echtes.

Die Grenzen von deSEC für Änderungen (u.a. 15 je Minute, 100 je Stunde) spielen für Meldi keine Rolle.

#### Grenzen

- **Ohne Internet** lösen die Handys den Namen nicht auf, denn der A-Record liegt bei deSEC. Das geht dann nur mit
  einem lokalen DNS-Eintrag im ELW-Router, falls er das kann. Noch nicht gelöst, siehe [Roadmap](../ROADMAP.md).
- **Aufruf per IP** ergibt eine Zertifikatswarnung, das Zertifikat gilt nur für die Namen. Die QR-Codes enthalten
  immer den Namen.

## Einsatzbetrieb

- Offline-Betrieb stellt das Startfenster selbst ein: `MELDI_STT_LOCAL_FILES_ONLY=true`, `HF_HUB_OFFLINE=1`,
  `HF_HUB_DISABLE_TELEMETRY=1`.
- Die Logs liegen unter `data\logs\`.
- Ob das Modell geladen ist, zeigt das Startfenster. Die laufende Technik zeigt die ELW-Ansicht (siehe [Technik im Blick](#technik-im-blick)).
- Mit Zertifikat über deSEC verbindet sich lego mit Let's Encrypt und deSEC, aber nur, wenn das Zertifikat fällig ist.
  Ohne Internet gibt es vor dem Start nach höchstens 180 s auf (oder sofort mit „Ohne Zertifikat starten“), der
  Einsatz läuft trotzdem (siehe
  [HTTPS-Zertifikat](#was-das-startfenster-beim-start-tut)).

## Hinweise für die Melder (Kurzanleitung)

- Die Melder-Seite einmal im ELW-WLAN öffnen und einmal neu laden, **nicht im privaten Tab**: Der Browser räumt dort die
  gesammelten Nachrichten weg und merkt sich die Seite nicht. Danach öffnet sie sich auch ohne Verbindung zum ELW.
- Ohne Verbindung zum ELW speichert das Handy die Nachrichten (Leiste „Keine Verbindung zum ELW“). Es schickt sie nie
  von selbst: Sobald das ELW wieder erreichbar ist, unter „Nicht übermittelt“ **öffnen, den Text prüfen und
  „Absenden“ tippen**. Aufnahmen werden beim Öffnen erkannt, der Text steht dann im Feld. Als Zeit der Meldung gilt, wann
  sie aufgenommen wurde. Die Seite lässt sich ohne Verbindung neu laden, oben steht dann „Offline“ vor der
  Funktion. Läuft die Anmeldung ab, den QR-Code neu scannen: Die
  gespeicherten Nachrichten bleiben erhalten und stehen nach der Anmeldung als dieselbe Person wieder in der Liste.
- Nach einem Update von Meldi lädt das Handy die neue Version, sobald der ELW-Rechner erreichbar ist (beim nächsten
  Öffnen oder Neuladen der Seite).
- Vor dem Abmelden die Nachrichten senden. Wer sich mit offenen Einträgen abmeldet, löscht sie (die App fragt vorher).

## Datenschutz im Betrieb

- **BitLocker** auf dem ELW-Rechner aktivieren: `data\einsaetze\` enthält die Datenbanken mit allen Einsatztexten.
- **NAS verschlüsseln.** BitLocker schützt sie nicht, und die Einsatzablage enthält Sprachaufnahmen und Fotos (ggf.
  mit GPS).
- Eigenes WLAN-Passwort, regelmäßig gewechselt. Kein Gastzugang.
- **Offline-Puffer auf den Handys:** Nicht übermittelte Nachrichten (auch Aufnahmen und Fotos) liegen unverschlüsselt im Browser
  des Handys (IndexedDB), dazu der Name und die Funktion der Anmeldung (nie der Zugangscode). Der Browser hält außerdem die
  gebauten Dateien der Melder-Seite vor (Service Worker), nie Antworten des ELW. Die Daten bleiben, bis der ELW sie bestätigt hat, der Melder sich abmeldet, der Einsatz wechselt oder 48 Stunden vergangen sind.
  Schutz bietet die Bildschirmsperre. Das in der Datenschutz-Dokumentation festhalten.
- **Aufbewahrung:** Die Nachrichten werden in EDP Web übernommen. `data\einsaetze\`, `data\sicherung\` und die
  Einsatzablage bleiben auf dem ELW-Rechner und der NAS liegen, Meldi löscht nichts selbst. Das in der
  Datenschutz-Dokumentation festhalten.
- `data\sicherung\` enthält nach jedem Update Kopien aller Einsatz-Datenbanken. Wer einen Einsatz löscht, muss ihn auch dort
  löschen.
- `data\zertifikat.json` enthält den deSEC-Token, `data\zertifikat\` die privaten Schlüssel von Zertifikat und
  Let's-Encrypt-Konto. Nicht kopieren, verschicken oder in einen Fehlerbericht hängen. Server und Caddy sehen den Token
  nie, er steht in keinem Log.
- `MELDI_STT_KEEP_AUDIO` im Einsatz **niemals** aktivieren. Testaufnahmen in `data\audio\` nach der
  Auswertung löschen.

## Einsatzablage

Den Ablageort legt das Startfenster fest. Ist er nicht beschreibbar, startet der Server nicht (Ursache in
`data\logs\`). Dateien der Ablage während des Einsatzes nicht in Word oder Excel öffnen, solange die Nachricht
noch bearbeitet wird: Das sperrt sie, und die Statusänderung schlägt dann fehl. Der Editor sperrt nicht.

## Datensicherung

Die Einsatzablage (ein Ordner pro Einsatz, siehe [architecture.md, 8.6](architecture.md)) ist die lesbare
Dokumentation und lässt sich einfach kopieren, z.B. nach dem Einsatz auf einen verschlüsselten Datenträger.

Die Datenbank eines Einsatzes ist `data\einsaetze\<kennung>\meldi.db`. Zusammen mit `-wal` und `-shm` sichern, oder
bei geschlossenem Startfenster kopieren. Die Modelle in `data\models\` lassen sich jederzeit neu herunterladen.

`data\zertifikat.json` und `data\zertifikat\` verschlüsselt mitsichern. Ein Zertifikat holt lego jederzeit neu, ein
verlorenes Let's-Encrypt-Konto aber bedeutet einen neuen CAA-Eintrag (Schritt 9 unter
[Einrichtung](#einrichtung-einmalig)).
