# Roadmap

Stand: 18.12.2026 · Architektur: [docs/architecture.md](docs/architecture.md) · Betrieb: [docs/betrieb.md](docs/betrieb.md)

Hier stehen nur offene Themen. Was fertig ist, steht im Code, in der Doku und in der Git-Historie.

---

## Bedingungen für den ersten echten Einsatz

Für Tests und Übungen ohne echte Daten gelten sie noch nicht. Testserver trotzdem nur im VPN oder ELW-WLAN betreiben.

- **Zugang per QR-Code abstimmen:** Codes je Einsatz und Rolle sind umgesetzt
  ([docs/betrieb.md](docs/betrieb.md#zugang)). Mit der/dem Datenschutzbeauftragten klären, ob das reicht, und die
  Regeln (zeigen statt verschicken, Ausdrucke vernichten) in die Kurzanleitung aufnehmen.
- **Datenschutz-Dokumentation** mit der/dem Datenschutzbeauftragten abstimmen: Verzeichnis von Verarbeitungstätigkeiten,
  TOMs, ggf. DSFA. Die Speicherung von Audio und Fotos auf der NAS sowie das Mitlesen auf Privathandys (Beobachter)
  ausdrücklich aufnehmen, ebenso den Offline-Puffer auf den Handys (Klartext im Browser, Löschregeln in
  [docs/betrieb.md](docs/betrieb.md#datenschutz-im-betrieb)) und die Aufbewahrung: Die Nachrichten werden in EDP Web übernommen, Datenbanken und
  Einsatzablage bleiben auf dem ELW-Rechner und der NAS liegen. Meldi löscht nichts selbst.

---

## Test auf echter Hardware

Die Funktionen sind gebaut und automatisch getestet, aber noch nicht auf den Zielgeräten erprobt.

**Windows-Rechner** (Startfenster, Server und Caddy):

- CustomTkinter im uv-Python: Aussehen, Skalierung, Hell/Dunkel
- Kindprozesse und Job-Objekt, Absturz, Herunterfahren, Standby, doppeltes Öffnen, Schließen mit Bestätigung
- Adresse bei zwei Netzwerkkarten
- NAS-Pfade (UNC und verbundenes Laufwerk), Ablage mit Wiederholung bei Dateisperren und Prüfung beim Serverstart
- NAS-Ausfall: Absenden schlägt fehl, neuer Einsatz auf dem Rechner lässt sich öffnen
- Gelöschter Einsatzordner: rote Warnung im laufenden Betrieb, „In neuem Ordner fortsetzen“ mit Neuaufbau
- Technik in der ELW-Ansicht: Freier Platz der NAS über UNC-Pfad und über verbundenes Laufwerk stimmt mit dem Explorer
  überein
- Technik in der ELW-Ansicht: NAS-Kabel ziehen. Rot nach 15 bis 30 s, ELW-Ansicht bleibt bedienbar, nach dem
  Einstecken wieder grün
- Technik in der ELW-Ansicht: Modell fehlt (Ordner `data\models` umbenennen, ohne Internet starten): Rot in der
  ELW-Ansicht und Meldung im Startfenster
- Oberflächen im Browser anklicken
- „Im Browser öffnen“: Behält `webbrowser.open` unter Windows das Fragment `#z=…`? Sonst landet man ohne ELW-Code
  auf dem Hinweis „Bitte den QR-Code im ELW scannen“
- QR-Codes unter „Zugang“ in der ELW-Ansicht: Lesbarkeit vom Bildschirm und vom Ausdruck mit verschiedenen Handys
- Markieren und Kopieren nach EDP Web mit Edge, vor allem Fotos per Rechtsklick → „Bild kopieren“

**Handys** (Android bestanden: HTTPS mit lokaler CA über `deploy/start-lan-test.sh`):

- iPhone/Safari: HTTPS mit lokaler CA, Live-Kanal unter der CSP (Fund F4 in
  [docs/review-findings.md](docs/review-findings.md))
- Fotos auf Android und iPhone: Landen Kamerafotos wirklich nicht in der Galerie? Liefern die Handys GPS mit? Falls
  nicht: Standort optional über den Browser abfragen
- Beobachter-Ansicht: Ist die Liste nach Bildschirm-aus oder App-Wechsel wieder aktuell?
- Offline-Puffer: Funkloch nachstellen (WLAN am Handy aus bzw. Reichweite verlassen): Bleibt Android im WLAN ohne
  Internet, oder wechselt es auf Mobilfunk und meldet „keine Verbindung“? Kann der Melder die Einträge nach der Rückkehr öffnen, prüfen und absenden?
- Offline-Puffer: Android beendet den Tab im Hintergrund. Sind Entwurf und Einträge unter „Nicht übermittelt“ danach vollständig?
- Offline-Puffer: iPhone, Blobs in IndexedDB (Aufnahmen, Fotos) nach Neustart von Safari vorhanden?
- Offline-Puffer: Speicherbedarf mit 10 Einträgen zu je 5 Fotos
- Offline-Puffer, Service Worker: Registriert er sich auf Android (Chrome) und iPhone (Safari) mit der lokalen CA?
  Öffnet sich die Melder-Seite nach einmaligem Laden im ELW-WLAN auch ohne Verbindung (Flugmodus, WLAN aus)?
- Offline-Puffer, Service Worker: Nach einem Update von Meldi lädt das Handy die neue Version, sobald der ELW-Rechner
  erreichbar ist (Seite zweimal öffnen). Bleiben Einträge im Puffer dabei erhalten?
- QR-Code scannen mit der eingebauten Kamera-App (Android, iPhone): Öffnet sich der Link im Standardbrowser? Bleibt
  bei offener Seite der eingegebene Text erhalten, wenn ein neuer Code gescannt wird?

---

## Praxistest Spracherkennung

Ziel: Die Messwerte synthetischer Stimmen durch echte ersetzen und das Vokabular final festlegen. Sollte vor dem
weiteren Ausbau passieren, weil die Ergebnisse die Bedienung beeinflussen.

- `stt_bench` auf dem echten ELW-Rechner laufen lassen
- Echte Aufnahmen von 5–10 Kameraden sammeln: drinnen, draußen, neben laufender Pumpe, mit Handschuhen und Helm
- Gegenprobe zur Audio-Verarbeitung des Browsers neben laufender Pumpe (`?audio=verarbeitet`). In ruhiger Umgebung
  schadet sie deutlich und ist deshalb aus
- Vokabular-Prompt anhand echter Meldungen erweitern und gegenmessen
- Schwelle für die automatische Empfänger-Übernahme (derzeit 80 %) anhand der Daten prüfen
- Übungseinsatz mit Meldi parallel zur Meldung auf Papier und Rückmeldung der Melder einholen

---

## Netz und HTTPS

Im Startfenster wird die **Verbindung** gewählt: „Lokal“ (lokale Zertifizierungsstelle in `data/caddy/`, Root per
QR-Code aufs Handy) oder „deSEC“ (Let's Encrypt, keine Installation auf den Handys). Der ELW-Rechner geht in beiden
Fällen über `http://localhost:8000` ([Plan](docs/plan-verbindung.md),
[Betrieb, HTTPS-Zertifikat](docs/betrieb.md#https-zertifikat)).

- Welcher Router ist im ELW verbaut? Kann er lokale DNS-Einträge (für deSEC ohne Internet)?
- Im Fahrzeug einrichten (eigenes WLAN-Passwort, kein Gastzugang) und mit Android und iPhone prüfen

**Handtests Verbindungsart** (Plan, Abschnitt 7):

- Linux, „Lokal“: `data/caddy/` entsteht, die alte CA ist übernommen (Fingerabdruck gleich), „Im Browser öffnen“ geht
  ohne Warnung auf `http://localhost:8000/elw/`
- Firefox und Edge bzw. Chrome am ELW-Rechner: Anmelden über `localhost`, neu laden (Cookie bleibt), Sprachaufnahme
- Android und iPhone: Zertifikat-QR scannen, Root installieren, Melder-QR scannen, Seite ohne Warnung, Aufnahme und
  Foto. Firefox unter Android einmal mit, dabei den Weg zu „Use third party CA certificates“ prüfen (Seite
  `/zertifikat` und `betrieb.md`)
- `data/caddy/` löschen und neu starten: neue CA (anderer Fingerabdruck), die alte wird nicht noch einmal übernommen
- Neustart, Update und nach einer Woche (neues Zwischenzertifikat): Fingerabdruck gleich, Handys ohne Warnung
- Per HTTP nur `/zertifikat`: `http://<ip>/` und `/api/health` leiten auf HTTPS um, `/zertifikat/root.key` ergibt `404`
- Windows: CA aus `%AppData%\Caddy` übernommen, Handy mit altem Root ohne Warnung, keine Rückfrage zum Installieren
  eines Zertifikats

**Erprobung deSEC:**

- Zertifikat mit einem echten deSEC-Konto holen, erst mit `letsencrypt-staging`, dann echt, danach den CAA-Eintrag
  setzen und erneut holen
- Zertifikat von Caddy (eigener Build mit deSEC-Modul): erst mit `letsencrypt-staging` (gelb „Test-Zertifikat“,
  Datei unter `data/caddy/certificates/…staging…`), dann ohne `server` ein echtes. Ein altes Staging-Zertifikat stört
  den echten Betrieb nicht (anderer Ordner)
- Erneuerung ohne Verbindungsabbruch: Zertifikat im Speicher löschen oder mit Staging kurze Laufzeit abwarten. Caddy
  startet nicht neu, der Live-Kanal der Handys bleibt
- Start ohne Internet: mit Zertifikat bedient Caddy sofort. Ohne Zertifikat Rückfall auf die lokale CA nach 180 s,
  „Ohne Zertifikat starten“ bricht das Warten ab
- CAA-Eintrag mit der neuen Konto-URI aus `data/caddy/acme/…` setzen und neu starten, das Zertifikat kommt weiter
- Rebind-Schutz des ELW-Routers: Ausnahme für den Namen, die Handys lösen ihn auf
- Android und iPhone öffnen die Seite ohne Warnung

**Einrichtung im ELW:** deSEC-Konto mit Funktionspostfach, Name, A-Record auf die reservierte WLAN-Adresse, Token mit
Richtlinie, `zertifikat.json`, Ausnahme vom Rebind-Schutz und CAA-Eintrag
([docs/betrieb.md](docs/betrieb.md#einrichtung-einmalig)). Wer liest die Warnmails von deSEC? Namen ohne Änderung
löscht deSEC nach sechs Monaten.

**Betrieb ohne Internet** (heutiger Stand in [docs/betrieb.md](docs/betrieb.md#grenzen)):

- Namensauflösung: Ohne Internet erreichen die Handys den A-Record bei deSEC nicht. Entweder trägt der ELW-Router den
  Namen lokal ein (hängt vom Router ab), oder der ELW-Rechner bietet einen eigenen kleinen DNS-Dienst an, den der
  Router per DHCP verteilt.
- Laufzeit: Let's Encrypt verkürzt die Laufzeit der Zertifikate schrittweise auf etwa 45 Tage (bis 2028). Der
  ELW-Rechner muss also regelmäßig mit Internet starten. Klären, wie das ohne Zutun klappt (z.B. im Gerätehaus) und
  was passiert, wenn das Zertifikat im Einsatz abgelaufen ist.
- Verhalten der Handys in einem WLAN ohne Internet: Wechselt Android auf Mobilfunk, und kommt die Seite dann noch an?

---

## Funktionen

- **Funktionen des Einsatzes bearbeiten** (zurückgestellt): hinzufügen, umbenennen, Aliase pflegen, die die Erkennung
  verbessern. Kein Löschen, alte Nachrichten behalten den alten Namen
- **Repo bereinigen** (zurückgestellt): Frontend auf Überflüssiges prüfen. Im Backend und bei den Skripten ist nur noch
  `backend/alembic/README` entbehrlich

---

## Installation im ELW

Ziel: Meldi läuft auf dem echten ELW-Rechner mit NAS, Netz und Handys und ist einsatzbereit. Die Schritte stehen in
[docs/betrieb.md](docs/betrieb.md). Baut auf dem Test auf echter Hardware und den Festlegungen zu Netz und HTTPS auf.

- **Rechner auswählen und prüfen:** Welcher Rechner genau? Mindestens 8 CPU-Threads für `large-v3-turbo` (sonst
  Modellwahl neu bewerten), genug Speicherplatz, Standby im Einsatz ausgeschlossen
- **Update einmal auf dem echten Rechner durchspielen:** Update und Rückweg mit echten Einsatz-Datenbanken, Migrationen
  beim Öffnen eines Einsatzes prüfen
- **Meldi installieren:** Release-Paket laden und `installieren.cmd` ausführen (Internet nötig)
- **Datenordner prüfen:** Der Installer legt die Datenbanken nach `<Zielordner>\data`. Zielordner auf einem lokalen, von
  BitLocker erfassten Laufwerk wählen, nie die NAS. Das Startfenster zeigt den Pfad nicht an. Entscheiden, ob es das
  soll
- **Rechner absichern:** BitLocker, Windows-Firewall eingehend TCP 443 und 80 nur für das private Netz
- **NAS einrichten:** Freigabe mit Schreiben und Löschen nur für das Konto des ELW-Rechners, Snapshots oder Papierkorb,
  Sicherung der NAS, Verschlüsselung, Laufwerk unter demselben Konto wie `meldi-start` verbinden
- **Offline-Probe:** Rechner ohne Internet starten, Modell lädt, Sprachaufnahme, Foto und Absenden funktionieren
- **Kurzanleitung für das ELW-Personal:** Starten, Beenden, Vorgehen bei NAS-Ausfall und gelöschtem Einsatzordner
- **Generalprobe** in einer Übung mit dem kompletten Aufbau. Testaufnahmen löschen, `MELDI_STT_KEEP_AUDIO` ist aus

---

## Zurückgestellt: Eigene Domain und Fernzugriff

**Eigene Domain statt `dedyn.io`:** Hat der DNS-Anbieter keine API, `_acme-challenge` per CNAME an deSEC delegieren.
Caddy (DNS-Challenge über das deSEC-Modul) folgt dem CNAME, das Token bleibt auf einen Eintrag bei deSEC beschränkt.

**Fernzugriff über Mobilfunk ohne VPN-App:** Je Einsatz entweder ELW-WLAN oder Mobilfunk. Ein Relay am Heimanschluss
eines Mitglieds (Raspberry Pi mit WireGuard und nginx, Name per deSEC-DynDNS) leitet TLS nur durch und sieht keine
Inhalte. Kostenlos, Anschluss mit öffentlicher IPv4 geprüft. Es fehlen der zweite Name `mobil.<name>` und die Wahl der
Betriebsart im Startfenster ([Konzept](docs/konzept-fernzugriff.md)). Welcher Mobilfunktarif ist im ELW?

---

## Ideen und spätere Optionen

| Idee | Anmerkung |
|---|---|
| Gesamtdiktat, aus dem die Felder automatisch erkannt werden | Mit kleinem lokalem LLM. Auf der CPU langsam, Nutzen erst nach dem Praxistest bewerten |
| Fine-Tuning von Whisper auf eigene Aufnahmen | Lohnt sich, wenn Fachbegriffe bzw. Dialekt im Praxistest schwach bleiben |
| Live-Transkription während des Sprechens (Streaming) | Komfort. Erhöht Komplexität und CPU-Last |
| Installierbare PWA (Homescreen-Icon) | Ohne Offline-Cache für Daten |
| Anbindung an EDP Web oder andere Einsatzleitsoftware | Nachrichten direkt übertragen statt kopieren, ggf. über eine REST-API. Planen, wenn die Schnittstelle bekannt ist |
| Rückmeldung an den Melder | „im ELW gelesen“ bzw. „erledigt“. Alternative: Der Melder schickt seine Telefonnummer mit, damit das ELW ihn erreicht |
| Akustische und optische Signale | Bei neuen Nachrichten, konfigurierbar (z.B. nur für bestimmte Empfänger) |
| `zertifikat.json` im Startfenster anlegen | Statt von Hand im Editor. Lohnt sich erst, wenn mehr als ein ELW eingerichtet wird |

**Nicht geplant:** Stabsarbeit und der Vierfachvordruck in voller Ausbaustufe, also Sichtung und Verteilung an
Sachgebiete, Einsatztagebuch, Lagekarte, Abgleich mehrerer ELW und das Bearbeiten von Nachrichten im ELW. Das übernimmt
die Einsatzleitsoftware ([Abgrenzung](docs/architecture.md#1-ziel-und-rahmenbedingungen)).
