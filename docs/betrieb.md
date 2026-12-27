# Meldi – Betrieb und Installation

Architektur: [architecture.md](architecture.md)

> **Stand:** Startfenster und Windows-Skripte sind noch nicht auf einem Windows-Rechner
> getestet.

> **Achtung:** Wer den QR-Code eines Einsatzes hat, kommt bis zum Einsatzende hinein. Den Beobachter-Code
> nur gezielt zeigen, keinen Code per Messenger verschicken. Wer das ELW-Passwort kennt, kommt mit vollen Rechten an **alle**
> Einsätze (siehe [Zugang](#zugang)).

## Installation unter Windows

**Voraussetzungen:** Windows 10 oder 11 (64 Bit) und Internet während der Installation. Python, uv und Node.js
müssen nicht vorhanden sein.

1. Unter [Releases](https://github.com/Skyblade14/Meldi/releases) `meldi-<Version>-windows-x64.zip` laden und entpacken.
   Prüfsumme vergleichen: `Get-FileHash <Datei>` gegen `SHA256SUMS`.
2. `installieren.cmd` doppelklicken. Windows kann davor warnen, weil das Paket nicht signiert ist. Der Installer
   - legt `C:\Meldi` an (anderer Ort: `installieren.cmd -Ziel D:\Meldi`),
   - lädt Python 3.12 und die Bibliotheken, geprüft gegen die Hashes aus `uv.lock`,
   - installiert auch die Pakete für alle Sprachmodelle (das Modell selbst lädst du danach im Startfenster),
   - legt die Verknüpfung „Meldi“ auf dem Desktop an.

   Der Installer öffnet keinen Port: Meldi lauscht nur auf `127.0.0.1`.
3. HTTPS für die Handys einrichten: einen Reverse Proxy betreiben und seine Adresse im Startfenster eintragen (siehe
   [Reverse Proxy](#reverse-proxy)).
4. NAS einrichten (siehe [NAS](#nas)).

**Ablage auf dem Rechner:**

| Ordner | Inhalt |
|---|---|
| `C:\Meldi\versionen\<Version>\` | App mit eigenem `.venv`. Die letzten drei Versionen bleiben erhalten |
| `C:\Meldi\aktiv` | Verweis auf die laufende Version |
| `C:\Meldi\data\` | Datenbanken, Modelle, Logs, Sicherungen. `data\` meint unten immer diesen Ordner |
| `C:\Meldi\data\einstellungen.json` | `adresse` (HTTPS-Adresse des Reverse Proxys für die QR-Codes, ohne sie gibt es keine QR-Codes, auch nicht unter „Zugang“ im ELW; das Startfenster schreibt sie), `lauschadresse` (Vorgabe `127.0.0.1`), `port` (Vorgabe `8000`) und `proxy_adressen` (Liste, Vorgabe `["127.0.0.1"]`, nie `*`). Die letzten drei nur von Hand ändern, siehe Seite „Eigener Reverse Proxy“ in der Nutzerdoku |
| `C:\Meldi\data\elw-passwort.json` | Prüfwert des ELW-Passworts, nicht das Passwort selbst. Nicht weitergeben |
| `C:\Meldi\data\elw-sitzungen.json`, `server.json` | Nur mit `meldi server`: angemeldete ELW-Plätze (Name, Funktion, Prüfwert) und der laufende Einsatz. Nicht weitergeben |
| `C:\Meldi\python\`, `C:\Meldi\uv-cache\` | Python und Paket-Zwischenspeicher, lassen sich neu herunterladen |

**Sprachmodell wählen und herunterladen:** Der Installer lädt kein Sprachmodell. Im Startfenster steht unter der
Adresse für Handys der Abschnitt „Spracherkennung“ mit drei Modellen: Cohere Transcribe 2.0 Nano (Vorgabe, ~0,9 GB,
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

Braucht uv und Node.js: `npm ci; npm run build` in `frontend\`, `uv sync --extra cohere` und `uv run meldi modell laden cohere-2-nano` in `backend\`. Gestartet wird
über `backend\.venv\Scripts\meldi-start.exe`.

## Einsatz starten

`meldi-start` öffnet das Startfenster. Dort den Einsatzordner auf der NAS wählen (`\\nas\…` oder verbundenes
Laufwerk), den Einsatznamen und die **Adresse für Handys** eintragen: die HTTPS-Adresse deines Reverse Proxys (siehe
[Reverse Proxy](#reverse-proxy)). Sie bleibt für den nächsten Start gespeichert, ohne sie gibt es keine QR-Codes.

- **Neuer Ordner:** Es entsteht ein neuer Einsatz mit den Standard-Funktionen.
- **Ordner mit vorhandenem Einsatz:** Das Fenster zeigt Name, Beginn und Nachrichtenzahl und bietet „Einsatz
  fortsetzen“ an.
- **Das Fenster bleibt offen**, solange der Server laufen soll. Schließen geht nur nach Rückfrage und stoppt den
  Server. Der Einsatz bleibt dabei offen und lässt sich wieder öffnen.
- **NAS ausgefallen:** Das Absenden schlägt mit einer Fehlermeldung fehl. Die ELW-Ansicht zeigt es schon vorher rot an
  (siehe [Technik im Blick](#technik-im-blick)). Einen neuen Einsatz in einem lokalen Ordner öffnen und dort
  weiterarbeiten.
- **Einsatzordner gelöscht:** Das Fenster zeigt eine rote Warnung. Unter den bekannten Einsätzen „In neuem Ordner
  fortsetzen“ wählen. Nachrichten und Protokolle werden aus der Datenbank neu geschrieben und die Nummerierung läuft
  weiter. Audio und Fotos sind nur über Snapshots oder den Papierkorb der NAS zu retten.

**Aufrufen:** Am ELW-Rechner öffnet „Im Browser öffnen“ im Startfenster die ELW-Ansicht gleich mit dem ELW-Code, immer
über `http://localhost:8000`. Der ELW-Rechner braucht dafür weder Proxy noch Zertifikat: `localhost` gilt im Browser als sicher,
Mikrofon und Anmeldung funktionieren. Weitere ELW-Plätze öffnen die Adresse von Meldi, wählen „ELW“ und melden sich mit dem
ELW-Passwort an. Die Handys scannen einen QR-Code (siehe [Zugang](#zugang)) und tragen danach Name und Funktion ein. Die Namen sind nur
Angaben der Person, sie werden nicht geprüft. Wer gerade angemeldet ist, zeigt in der ELW-Ansicht die Schaltfläche
„Angemeldet“.

**Meldungen per Funk oder Telefon** erfasst das ELW über „Nachricht erfassen“. Der Link öffnet die
Melder-Ansicht im selben Browser, angemeldet mit der ELW-Funktion. Achtung: „Abmelden“ dort meldet auch die
ELW-Ansicht ab (gemeinsame Sitzung). Den Melder-Tab einfach schließen.

**Zum Testen ohne Dienste:** `deploy\start-dev.ps1` startet Meldi auf `http://localhost:8000`, nur für diesen
Rechner. Es gibt die Links mit den Codes aus, ebenso `uv run meldi zugang --adresse <URL>` im Ordner `backend`.

## Ohne Startfenster (Server)

Auf einem Rechner ohne Bildschirm, etwa einem Server im ELW, betreibt `meldi server` Meldi ohne Startfenster. Das ELW legt
Einsätze im Browser an, setzt sie fort, wechselt und beendet sie: Kachel „Einsätze“ auf der Startseite, Link „Einsätze“ in der
ELW-Ansicht, Adresse `/verwaltung/`. Beides zugleich geht nicht, `meldi server` startet nicht neben einem Startfenster.

**Einmal vorab**, im Ordner `backend`:

1. `uv run meldi passwort` setzt das ELW-Passwort. Ohne Passwort kommt niemand in die Verwaltung.
2. `uv run meldi modell laden cohere-2-nano` lädt das Sprachmodell. Ein anderes Modell wählt `modell` in `einstellungen.json`.
3. In `data/einstellungen.json` `adresse` (Reverse Proxy, siehe unten) und `hauptordner` eintragen:

```json
{ "adresse": "https://meldi.beispiel.org", "hauptordner": "/mnt/nas/meldi/einsaetze" }
```

`hauptordner` ist der vollständige Pfad, unter dem jeder Einsatz seinen Ordner bekommt. Meldi legt ihn nicht selbst an. **Einen
Unterordner der Freigabe nehmen, nicht den Einhängepunkt:** Unter Linux ist ein nicht eingehängtes Laufwerk ein leerer Ordner, und
Meldi schriebe sonst unbemerkt auf die lokale Platte. Ohne `hauptordner` liegen Einsätze nur auf dem Rechner, unter `data/akten/`.

Dann `uv run meldi server`. Ein Beispiel für den Start mit systemd liegt in `deploy/beispiele/meldi.service`.

- **Alle Plätze brauchen HTTPS**, auch das ELW. Die Ausnahme für `localhost` gilt nur im Browser auf dem Server selbst.
- **Wechseln:** Meldi startet dafür neu, das dauert einige Sekunden. ELW-Plätze mit Passwort bleiben angemeldet und zeigen von selbst
  den neuen Einsatz. Melder und Beobachter sind abgemeldet und scannen den neuen QR-Code, nicht übermittelte Nachrichten auf den
  Handys verfallen. Meldi fragt vorher nach.
- **Einsatz beenden:** Danach öffnen die QR-Codes nichts. Wird der Einsatz fortgesetzt, gelten sie wieder.
- **Nach dem Hochfahren** läuft der letzte Einsatz weiter. Ist sein Ordner noch nicht da, weil die NAS langsamer startet, wartet Meldi
  und setzt ihn dann von selbst fort. Die Handys bleiben angemeldet.
- **NAS ausgefallen:** Neue Einsätze gehen mit „Lokal anlegen“ auf dem Rechner weiter, ein alter mit „In neuem Ordner fortsetzen“.
- **„Der Einsatz ließ sich nicht starten“:** Die Ursache steht in `data/logs/server.log`. Ein anderer Einsatz lässt sich trotzdem starten.
- **Von außen sperren:** Ist Meldi auch außerhalb des ELW erreichbar, im Proxy `/api/verwaltung/` sperren (Beispiel in
  `deploy/beispiele/nginx.conf`).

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

**Anhänge haben Grenzen:** Unter 1 GB freiem Platz auf dem ELW-Rechner nimmt Meldi keine Fotos und Aufnahmen mehr an
(„Speicher im ELW voll“), Textnachrichten gehen weiter. Je Anmeldung sind höchstens 500 MB und 300 noch nicht abgesendete
Anhänge offen („Zu viele Anhänge offen“). Abgelehnte Fotos und Aufnahmen für den Inhalt bleiben auf dem Handy. Meldi
sendet nie von selbst: Der Melder sendet sie erneut, sobald wieder Platz ist. Den Empfänger kann er bis dahin nur wählen
oder tippen.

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

Melder und Beobachter scannen einen Zugangscode, je Einsatz und Rolle einen. Ein neuer Einsatz bekommt neue, die alten
verfallen. Der Code steckt im QR-Code. Die App entfernt ihn nach dem Scan aus der Adressleiste und speichert ihn nicht
auf dem Handy. Wer die Seite neu lädt, ohne angemeldet zu sein, scannt neu.

| Zugang | Erlaubt | Woher |
|---|---|---|
| Melder-Code | Melder-Ansicht | ELW-Ansicht unter „Zugang“, jedes angemeldete Melder-Handy unter „Zugang“ (oben rechts) |
| Beobachter-Code | Beobachter-Ansicht (liest alle Nachrichten) | nur ELW-Ansicht unter „Zugang“ |
| ELW-Passwort | alle drei Ansichten, in allen Einsätzen | am Server gesetzt. Am ELW-Rechner geht es ohne: „Im Browser öffnen“ im Startfenster |

Unter „Zugang“ druckt „Drucken“ einen einzelnen Code auf ein eigenes Blatt, mit Einsatz, Rolle und Erklärung, aber ohne
den Code als Text. Nach „Code ersetzen“ gilt ein Ausdruck nicht mehr.

- **ELW-Passwort setzen oder ändern:** im Startfenster mit „ELW-Passwort...“ oder am Server mit `meldi passwort` (installiert:
  in `C:\Meldi\aktiv\backend` `.venv\Scripts\python.exe -m app.cli passwort`). 12 bis 128 Zeichen, es gilt für alle Einsätze und
  übersteht Neustart und Update. Im Browser lässt es sich nicht setzen. Unter Windows das Passwort nicht per Pipe
  mit `--stdin` übergeben, die PowerShell verfälscht dabei Umlaute.
- **Wer es kennt**, kommt an alle Einsätze. Nur an ELW-Personal geben, nicht auf fremden Geräten im Browser speichern. Ein neues
  Passwort meldet sofort alle ab, die sich mit dem alten angemeldet haben. Melder, Beobachter und „Im Browser öffnen“ bleiben.
- **Falsches ELW-Passwort:** Nach fünf Versuchen in einer Minute ist das Gerät eine Minute gesperrt, auch für das richtige.
  Sind alle Geräte zugleich gesperrt, setzt der Reverse Proxy `X-Forwarded-For` nicht. Versuche stehen im Server-Log.
- **Nach dem Update** auf diese Version gelten ELW-QR-Codes nicht mehr. Alte Ausdrucke vernichten und ein ELW-Passwort setzen.
- **Zeigen statt verschicken:** Die Handys scannen den Code mit der eingebauten Kamera-App vom Bildschirm. Kein Foto
  des Codes und kein Versand per Messenger, beides gibt den Zugang an Dritte weiter. Scanner-Apps mit eigenem Verlauf
  oder Bilderkennung in der Cloud meiden.
- **Ausdrucke** des Codes nach dem Einsatz vernichten.
- **Code ersetzen:** In der ELW-Ansicht unter „Zugang“ je Rolle. Alle Geräte, die mit dem alten Code angemeldet sind,
  sind sofort abgemeldet und brauchen den neuen. Die eigene Anmeldung bleibt. Anlass: ein Code ist in falsche Hände
  geraten, oder unter „Angemeldet“ steht jemand, der nicht dazugehört.
- **Störendes Gerät füllt den Speicher** (Meldungen „Speicher im ELW voll“, unter „Technik“ Rot beim Rechner): Den
  Melder-Code ersetzen. Das meldet alle Melder ab und löscht sofort ihre nicht abgesendeten Uploads. Danach nur den neuen
  QR-Code zeigen.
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

## Reverse Proxy

Browser geben das Mikrofon nur über HTTPS frei, und der Service Worker der Melder-Seite braucht es auch. **Meldi
spricht nur HTTP.** HTTPS für die Handys macht ein Reverse Proxy, den du selbst wählst und einrichtest (Caddy, nginx,
Traefik, der Proxy einer NAS oder ein anderes Gerät im ELW-Netz). Meldi liefert weder Zertifikat noch Proxy noch
Zertifizierungsstelle mit. Wie das Zertifikat auf die Handys kommt, entscheidest du: ein öffentlich vertrautes
Zertifikat (etwa Let's Encrypt für einen Namen, den der Proxy bedient) braucht auf den Handys nichts, eine eigene
Zertifizierungsstelle musst du selbst auf den Handys einrichten.

| Wer | Weg |
|---|---|
| ELW-Rechner | `http://localhost:8000`, ohne Proxy. `localhost` gilt als sicherer Kontext |
| Handys | `https://<Adresse des Proxys>`, der Proxy leitet an Meldi (`127.0.0.1:8000`) weiter |

**Anforderungen an den Proxy** (Einzelheiten, `einstellungen.json` und Beispiele: `site/doku/eigener-proxy.md`, Seite
„Eigener Reverse Proxy“, und `deploy/beispiele/nginx.conf`):

- TLS übernehmen. Host-Header unverändert weitergeben (der Live-Kanal hängt daran, bei älteren Browsern auch Anmelden
  und Senden), `Sec-Fetch-Site` und `Origin` nicht ändern, `X-Forwarded-Proto` und `X-Forwarded-For` setzen.
- WebSocket-Upgrades für `/api/ws` durchlassen und Uploads bis 12 MB annehmen.
- Liegt der Proxy auf einem anderen Gerät, `lauschadresse` und `proxy_adressen` in `einstellungen.json` setzen und die
  Firewall auf diese Adresse beschränken. Die Strecke Proxy zu Meldi ist dann unverschlüsselt.

**Adresse eintragen:** Im Startfenster in das Feld „Adresse für Handys“ die HTTPS-Adresse des Proxys schreiben (z. B.
`https://meldi.beispiel.org`, ohne Pfad). Meldi prüft sie beim Klick auf „Einsatz starten“ und speichert sie in
`einstellungen.json`. Sie gilt ab diesem Start für die Links in den QR-Codes. Ändern geht nur beim nächsten Start. Ohne
Adresse läuft Meldi, gibt aber keine QR-Codes aus. Mit `http://` zeigt das Startfenster einen gelben Hinweis, denn Handys
bekommen darüber keine Sitzung.

**Meldet das Startfenster etwas** (gelb): „Die Adresse für Handys fehlt“ heißt, das Feld ist leer. Zeigt die Melder-Seite
„Mikrofon nur über HTTPS verfügbar“, kommt das Handy ohne HTTPS herein. Dann Proxy und Adresse prüfen.

**Aufruf per IP** ergibt je nach Zertifikat eine Warnung. Die QR-Codes enthalten immer die eingetragene Adresse.

**Ohne Internet** (ELW-WLAN ohne Internetzugang) funktioniert nur ein Name, den die Handys lokal auflösen können, zum
Beispiel über einen DNS-Eintrag im ELW-Router. Das ist Sache des Betreibers.

## Einsatzbetrieb

- Offline-Betrieb stellt das Startfenster selbst ein: `MELDI_STT_LOCAL_FILES_ONLY=true`, `HF_HUB_OFFLINE=1`,
  `HF_HUB_DISABLE_TELEMETRY=1`.
- Die Logs liegen unter `data\logs\`.
- Ob das Modell geladen ist, zeigt das Startfenster. Die laufende Technik zeigt die ELW-Ansicht (siehe [Technik im Blick](#technik-im-blick)).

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
