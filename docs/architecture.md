# Meldi – Architektur

Gliederung angelehnt an arc42. Verwandte Dokumente:
[Betrieb & Installation](betrieb.md) · [Messergebnisse Spracherkennung](spracherkennung-messung.md) · [Roadmap](../ROADMAP.md)

---

## 1. Ziel und Rahmenbedingungen

Meldi bringt Nachrichten von der Einsatzstelle in den Einsatzleitwagen (ELW). Melder erfassen sie auf dem
Smartphone – vorrangig **per Sprache** –, das ELW-Personal sieht sie sofort und überträgt sie in die
Einsatzleitsoftware (EDP Web).

**Abgrenzung:** Meldi ersetzt nur den Weg „Melder schreibt auf Papier und läuft zum ELW“. Stabsarbeit und der
Vierfachvordruck in voller Ausbaustufe (Sichtung, Verteilung an Sachgebiete, Einsatztagebuch, Lage) sind kein Ziel.
Das leistet die Einsatzleitsoftware. Neue Funktionen in diese Richtung werden nicht geplant.

| Anforderung | Umsetzung |
|---|---|
| Nachvollziehbar: *wer → an wen → was → wann* | `Nachricht` mit Von/An/Inhalt, laufender Nummer pro Einsatz, Server-Zeitstempel, append-only Audit-Protokoll |
| Eingabe per Smartphone, vor allem per Sprache | Web-App (kein App-Store), Mikrofon-Taste pro Feld, Erkennung auf dem ELW-Rechner |
| Selbstgehostet auf Standard-Office-PC mit Windows | Python + SQLite, kein Docker, keine GPU nötig, Betrieb als Windows-Dienst |
| **Sensible Daten dürfen nur im ELW ankommen** | Keine Cloud-Dienste, keine CDNs, keine Browser-Spracherkennung, Offline-Betrieb |
| Melder nutzen **private Handys** | Nichts installieren außer ggf. Zertifikat/VPN; Daten auf dem Gerät nur im Offline-Puffer der Melder-Seite (4.4), sonst nichts |

**Qualitätsziele (Priorität absteigend):**
1. **Datenschutz** – kein Datenabfluss außerhalb des ELW.
2. **Verlässlichkeit/Nachvollziehbarkeit** – keine Nachricht geht verloren, nichts wird spurlos verändert.
3. **Bedienbarkeit unter Einsatzbedingungen** – große Bedienelemente, Sprache statt Tippen, wenige Schritte.
4. **Einfacher Betrieb** – ein Rechner, wenige Komponenten, von Feuerwehr-IT wartbar.

---

## 2. Systemkontext

```
                 ┌────────────────────────── Einsatzstelle ──────────────────────────┐
                 │                                                                   │
  Melder ──▶ Smartphone (Browser) ──HTTPS──┐                                         │
  (privat)       │                         │   ELW-WLAN oder VPN                     │
                 │                         ▼                                         │
                 │          ┌──────────────────────────────┐                         │
  ELW-Personal ──┼─Browser─▶│  ELW-Rechner (Windows)       │                         │
  Beobachter ────┼─Handy───▶│                              │                         │
                 │          │  Meldi + Spracherkennung     │   ✗ kein Internet nötig │
                 │          └──────────────────────────────┘   ✗ keine Cloud         │
                 └───────────────────────────────────────────────────────────────────┘
```

Externe Verbindungen gibt es **nur zur Einrichtung und für das Zertifikat**:

- Whisper-Modelle herunterladen (`meldi download-model`, bei der Installation).
- **Zertifikatserneuerung**, nur mit `zertifikat.json` im Datenordner: Caddy (mit dem Modul `caddy-dns/desec`) spricht mit
  Let's Encrypt (ACME) und mit der DNS-API von deSEC e.V., um den Challenge-Eintrag `_acme-challenge` zu setzen. Das
  passiert, solange Caddy läuft, und nur, wenn das Zertifikat fehlt oder fällig ist (Caddy erneuert ab einem Drittel
  Restlaufzeit selbst, ohne Neustart). Übertragen werden die Namen, der Challenge-Eintrag, der
  deSEC-Token (nur an deSEC) und ggf. die E-Mail-Adresse (nur an Let's Encrypt), keine Einsatzdaten. Schlägt es fehl,
  läuft Meldi mit dem vorhandenen Zertifikat oder der lokalen CA weiter (Abschnitt 9,
  [betrieb.md](betrieb.md#https-zertifikat)).

Meldi prüft nie selbst auf Updates. Im Einsatzbetrieb ist das System vollständig offline-fähig. Ohne Internet lösen die
Handys einen Namen bei deSEC allerdings nur über einen lokalen DNS-Eintrag im Router auf (Roadmap).

---

## 3. Bausteinsicht

### 3.1 Gesamtsystem

```
┌────────────────────────── ELW-Rechner ──────────────────────────┐
│                                                                 │
│  Caddy  :443  ── TLS, Reverse Proxy, HTTP→HTTPS                 │
│    │                                                            │
│    ▼                                                            │
│  uvicorn 127.0.0.1:8000                                         │
│  ┌───────────────────────── FastAPI (backend/app) ───────────┐  │
│  │  api/        HTTP + WebSocket, Rechteprüfung              │  │
│  │    │                                                      │  │
│  │    ▼                                                      │  │
│  │  services/   Fachlogik ───────────┐                       │  │
│  │    │                              │                       │  │
│  │    ▼                              ▼                       │  │
│  │  models/ ── SQLAlchemy ──▶ SQLite  stt/  faster-whisper   │  │
│  │              data/einsaetze/<kennung>/   (Worker-Thread)  │  │
│  │                                                           │  │
│  │  StaticFiles ─▶ frontend/dist (Vue-Build)                 │  │
│  └───────────────────────────────────────────────────────────┘  │
└─────────────────────────────────────────────────────────────────┘
```

### 3.2 Backend (`backend/app/`)

| Modul | Verantwortung | Wichtige Dateien |
|---|---|---|
| `api/` | Ein-/Ausgabe: Request-Validierung, Rechteprüfung, Umwandlung in Schemas. **Keine Fachlogik.** | `deps.py` (Session aus Cookie, Rollen: `ElwAnmeldung`, `LeseAnmeldung`, `MeldeAnmeldung`, Prüfung des Zugangscodes), `auth.py`, `messages.py`, `speech.py`, `technik.py`, `uploads.py`, `ws.py`, `zugang.py` (Links und QR-Codes), `zertifikat.py` (Root-Zertifikat der lokalen CA für die Handys, außerhalb von `/api`) |
| `services/` | Fachlogik und Transaktionen | `auth_service.py` (Login, Sessions), `zugang_service.py` (Zugangscodes, Ersetzen, Fehlversuche), `message_service.py` (lfd. Nr., Audit, Anhänge), `ablage.py` (Einsatzablage im Dateisystem), `foto.py` (Fotos prüfen, neu kodieren, GPS in EXIF), `notifier.py` (WebSocket-Verteilung), `technik.py` (Zustand der Technik und Ampelstufen, Prüfung der Einsatzablage im Thread), `ca.py` (Root-Zertifikat und Fingerabdruck der lokalen CA), `seed.py` (Standard-Funktionen) |
| `stt/` | Spracherkennung hinter einer Schnittstelle, unabhängig von Web und Datenbank | `base.py` (`SpeechToText`-Protokoll, `Transcript`), `whisper.py` (Engine, Audio-Dekodierung), `vocabulary.py` (Prompts), `postprocess.py` (Filter, Empfänger-Zuordnung) |
| `models/` | Datenbankmodelle | `einsatz.py`, `user.py`, `zugang.py`, `message.py`, `anhang.py`, `audit.py` |
| `schemas/` | Pydantic-Modelle der API (Ein-/Ausgabe) | `auth.py`, `zugang.py`, `message.py`, `speech.py`, `technik.py` |
| `starter/` | Startfenster (CustomTkinter): Einsatzordner wählen, Server und Caddy als Kindprozesse, Verbindungsart (lokal oder deSEC), Zertifikat aus dem Speicher von Caddy, Bestätigung beim Schließen. Kennt weder FastAPI noch die Datenbankmodelle | `ordner.py`, `prozesse.py`, `verbindung.py`, `zertifikat.py` (ohne Oberfläche), `fenster.py`, `farben.py` |
| Querschnitt | Konfiguration, DB-Setup, App-Fabrik, CLI | `config.py`, `db.py`, `main.py` (`create_app`), `migrations.py`, `cli.py` |

**Abhängigkeitsregel:** `api → services → models`; `api → stt`. `stt/` kennt weder FastAPI noch die Datenbank,
`services/` kennt kein HTTP. Dadurch ist `stt/` auch vom Benchmark-Werkzeug (`tools/stt_bench`) direkt nutzbar
und in Tests durch eine Fake-Implementierung ersetzbar.

**App-Fabrik:** `create_app(settings, stt)` erlaubt, Konfiguration und Spracherkennung zu injizieren
(Tests nutzen `FakeSTT`). Start: `uvicorn --factory app.main:create_app`.

### 3.3 Frontend (`frontend/src/`)

Vue 3 + TypeScript, mit Vite gebaut. Getrennte Einstiegspunkte (`/` mit drei Kacheln, `/melder/`, `/elw/`, `/beobachter/`), damit das Melder-Bundle auf dem Handy klein bleibt.

| Ordner | Inhalt |
|---|---|
| `start/` | `App.vue` (Startseite mit den Kacheln Melder, ELW, Beobachter) |
| `melder/` | `App.vue` (Anmeldung/Abmeldung, Leiste „Keine Verbindung“, Aufräumen des Puffers), `MessageForm.vue` (Formular, Entwurf, Empfänger-Vorschläge, gesendete Nachrichten), `puffer.ts` (Offline-Puffer, einzige Stelle mit IndexedDB), `useWarteschlange.ts` (Verbindungszustand, `sendeNachricht`, Erkennung im Formular), `NichtUebermittelt.vue` (Liste der Einträge im Puffer), `Rueckfrage.vue` (Rückfragen), `WeitererMelder.vue` (Melder-QR im Vollbild), `sw.ts` und `sw-logik.ts` (Service Worker, Start ohne Verbindung; die Dateiliste kommt aus `frontend/build/swPlugin.ts`) |
| `elw/` | Desktop. `App.vue` (Anmeldung), `Eingang.vue` (Tabelle mit Filter, Detail rechts, Status setzen, Link „Nachricht erfassen“ → `/melder/`), `Anmeldungen.vue` (wer gerade angemeldet ist), `Zugang.vue` (drei QR-Codes, Code ersetzen) |
| `beobachter/` | Handy, nur lesen. `App.vue` (Anmeldung für Beobachter und ELW), `Lage.vue` (Kartenliste mit Filter, Detail im Vollbild, Zurück-Taste) |
| `shared/` | `useEingang.ts` (Nachrichtenliste live, Filter und Suche im Browser), `useLiveFeed.ts` (WebSocket mit Reconnect), `NachrichtDetail.vue` (Detail, Fotos, Aufnahmen, Protokoll, Status-Buttons), `FilterLeiste.vue`, `api.ts` (fetch-Client), `types.ts`, `useRecorder.ts` (MediaRecorder, Pegel, Stille-Stopp), `RecordButton.vue` (ohne Verbindung nur aufnehmen, nicht erkennen), `LoginForm.vue` (ohne Code nur der Hinweis auf den QR-Code), `zugang.ts` (Code aus dem Fragment, nur im Arbeitsspeicher), `format.ts`, `style.css` (Farbvariablen, Dark Mode) |

Kein Router, kein State-Management-Framework – bewusst klein gehalten.

### 3.4 Werkzeuge

| Pfad | Zweck |
|---|---|
| `tools/stt_bench/` | Benchmark der Spracherkennung: synthetische Testaufnahmen (`synth.py`, lokale Piper-TTS) und Auswertung (`run.py`: Fehlerrate, Fachbegriffe, Empfänger-Zuordnung, Tempo) |
| `deploy/` | `Caddyfile` (lokale CA in `data/caddy/`, per HTTP nur `/zertifikat`), `Caddyfile.desec` (Zertifikat von Caddy über deSEC), `beispiele/` (Caddyfile.desec-eigen, nginx.conf für einen eigenen Proxy), Startskripte für die Entwicklung (`start-dev.ps1`, `start-dev.sh`), `caddy/` (Go-Modul für Meldis Caddy-Build) |

---

## 4. Laufzeitsicht

### 4.1 Anmeldung

```
Handy                         Backend                                   DB
  │ QR-Code: /melder/#z=<code>  │  (Fragment bleibt im Browser)          │
  │ Code merken, Fragment weg   │                                        │
  │ GET /api/auth/funktionen    │                                        │
  │ X-Meldi-Zugang: <code>      │ Code gültig? → Funktionen              │
  │────────────────────────────▶│                                        │
  │◀──── [Einsatzleitung, …] ───│                                        │
  │ POST /api/auth/login        │                                        │
  │ {name, rolle, funktion,     │ Code erlaubt die Rolle?                │
  │  zugang}                    │ Person zum Namen suchen oder anlegen   │
  │────────────────────────────▶│ Anmeldung(user, einsatz, rolle,        │
  │                             │   funktion, zugang, sha256(token)) ───▶│
  │◀── Set-Cookie meldi_session (HttpOnly, Secure, SameSite=Strict) ─────│
```

**Zugang per QR-Code:** Jeder Einsatz hat je Rolle einen Code (128 Bit Zufall). Der Melder-Code erlaubt nur die
Melder-Anmeldung, der Beobachter-Code nur die Beobachter-Anmeldung, der ELW-Code alle drei. Das Startfenster zeigt den
Melder-Code, die ELW-Ansicht unter „Zugang“ alle drei, angemeldete Melder geben den Melder-Code weiter. Der Code steht
im Fragment der Adresse, das der Browser nie an den Server schickt, und landet so in keinem Zugriffslog. Die App entfernt
ihn sofort aus der Adressleiste und hält ihn nur im Arbeitsspeicher der Seite: Nach Ablauf der Sitzung gelingt die
Neuanmeldung ohne neuen Scan, Neuladen heißt neu scannen. Ersetzt das ELW einen Code, enden alle Anmeldungen, die mit
ihm entstanden sind (`anmeldung.zugang_id`), außer der eigenen. Ihre Live-Kanäle werden sofort getrennt.

Name und Funktion sind Angaben der Person und dokumentieren, wer was geschrieben hat. Eine neue Anmeldung im selben
Browser beendet die bisherige.

Die **Funktion** („EA Brand“) und die **Rolle** gehören zur Anmeldung, nicht zum Benutzer – dieselbe Person kann im nächsten
Einsatz eine andere Funktion haben. Sie wird später automatisch zum „Von“ jeder Nachricht.

### 4.2 Spracheingabe für ein Feld

```
Handy                                   Backend                        STT-Worker (1 Thread)
  │ Tipp auf 🎤                            │                                    │
  │ getUserMedia + MediaRecorder           │                                    │
  │ … spricht … (Stopp: Tipp / 2,5 s       │                                    │
  │   Stille / 10 s bei „An“, 60 s Inhalt) │                                    │
  │ POST /api/speech/transcribe            │                                    │
  │ multipart: audio (webm|mp4), field ───▶│ Größe prüfen (≤ 10 MB)             │
  │                                        │ Prompt für Feld bauen:             │
  │                                        │  an: Funktionen + Aliase           │
  │                                        │  inhalt: Fachvokabular             │
  │                                        │ ── Audio + Prompt ────────────────▶│ PyAV → 16 kHz mono
  │                                        │                                    │ Whisper (de, VAD)
  │                                        │                                    │ Halluzinationen filtern
  │                                        │◀── Transcript (Text, Zeiten) ──────│ Abkürzungen korrigieren
  │                                        │ field=an: Fuzzy-Match auf Funktionen│
  │◀── {text, rohtext, vorschlaege,        │ Audio vorläufig ablegen            │
  │     aufnahme_id, …} ───────────────────│ (nur wenn Text erkannt)            │
  │ Feld befüllen (editierbar)             │                                    │
  │  an: Score ≥ 80 → übernehmen, sonst Vorschläge anzeigen                     │
  │  inhalt: an vorhandenen Text anhängen                                       │
```

Erkennungen laufen **nacheinander** in einem Worker-Thread: Auf der CPU bremsen sich parallele Läufe nur
gegenseitig aus. Wartende Anfragen liegen in der Queue des Thread-Pools. Die Antwort enthält Rechen- und
Wartezeit, das UI zeigt sie an.

### 4.3 Nachricht senden und Live-Verteilung

```
Handy (Melder)              Backend                                     ELW-Browser
  │ POST /api/messages        │                                            │ WS /api/ws/elw
  │ {an, inhalt, erfasst_at,  │ Sende-ID schon bekannt? → 200, fertig      │ (offen, Ping 20 s)
  │  eingabe, anhaenge,       │ Uploads in Bereitstellungsordner kopieren  │
  │  sende_id} ──────────────▶│ BEGIN                    (im Thread-Pool)  │
  │                           │  UPDATE einsatz SET naechste_lfd_nr+=1     │
  │                           │    RETURNING …          (atomar)           │
  │                           │  INSERT nachricht (eingang_at = jetzt)     │
  │                           │  INSERT anhang …, audit_event „erstellt“   │
  │                           │  Ordner → Einsatzablage, nachricht.txt/json│
  │                           │ COMMIT                                     │
  │                           │ übrige vorläufige Uploads löschen          │
  │                           │ notifier.broadcast(einsatz_id, …) ────────▶│ Zeile oben einfügen,
  │◀── 201 {lfd_nr, eingang_at}                                            │ als „neu“ markieren,
  │ „Nachricht Nr. 7 übermittelt“                                          │ Zähler im Tab-Titel
```

Bricht die WebSocket-Verbindung ab, verbindet sich das ELW mit exponentiellem Backoff neu und lädt die Liste
vollständig nach – verpasste Nachrichten gehen dadurch nicht verloren.

Setzt ein ELW-Platz den Status (`PUT /api/messages/{id}/status`), entsteht ein Audit-Eintrag
(`aktion = "status"`, alt/neu), die Einsatzablage wird aktualisiert, und alle ELW- und Beobachter-Bildschirme
bekommen `{"type": "nachricht.geaendert", "nachricht": …}`.

Filter und Suche laufen im Browser über die geladene Liste (ein Einsatz hat wenige hundert Nachrichten). So
fallen live eintreffende Nachrichten sofort in den Filter. Der Filterzustand liegt nur im Speicher.

### 4.4 Erfassen ohne Verbindung

„Ohne Verbindung“ heißt: Eine Anfrage an den ELW scheitert ohne Antwort (`ApiError` mit Status 0, auch bei
Zeitüberschreitung: 20 s für JSON, 60 s für Uploads und Erkennung). `navigator.onLine` ist nur ein Anlass, es neu zu
versuchen, denn das Handy ist im WLAN, nur der ELW-Rechner antwortet nicht. Die Melder-Seite sammelt dann im Browser,
nur in IndexedDB (`melder/puffer.ts`, Datenbank `meldi-melder`, Klartext):

- **Entwurf:** Das offene Formular wird 500 ms nach jeder Änderung und bei `pagehide` als Eintrag gespeichert, auch
  Fotos und Aufnahmen. Nach der Bestätigung durch den ELW wird er gelöscht.
- **Absenden ohne Verbindung:** Der Eintrag wird als Entwurf mit `abgesendet_at` gespeichert (in der Liste „Nicht
  gesendet“), das Formular ist frei. Oben steht „Keine Verbindung zum
  ELW, Nachrichten werden auf dem Handy gespeichert“. Aufnahmen für „Inhalt“ liegen als Audio im Eintrag, im Text steht
  der Platzhalter `[Aufnahme 1]`. „An“ lässt sich ohne Verbindung nicht sprechen, dafür gibt es Knöpfe mit den
  Funktionen des Einsatzes (aus dem Puffer) und das Tippen. Ein Entwurf mit `abgesendet_at` heißt: „Absenden“ getippt,
  aber nicht angekommen. Bewusst kein Zustand „wartet“: Eine ältere Version der Seite, die noch in einem Tab offen ist,
  sendet „wartet“ von selbst, einen Entwurf nie. „wartet“ aus der Vorversion wird weiter als „Nicht gesendet“ angezeigt.
- **Nie automatisch senden:** Eine Nachricht verlässt das Handy nur, wenn der Melder im Formular „Absenden“ tippt und
  alle Texte erkannt im Formular stehen, damit er sie gesehen hat. `useWarteschlange.ts` prüft nur die Verbindung (bei
  `online`, `offline`, Sichtbarwerden der Seite, beim Start und alle 15 s über `GET /api/health`) und steuert damit die
  Leiste „Keine Verbindung“. Einträge aus der Liste „Nicht übermittelt“ (`NichtUebermittelt.vue`, Öffnen und Löschen,
  kein „Jetzt senden“) werden geöffnet: Sie ersetzen das Formular (das vorherige wird als Entwurf gesichert), mit
  Verbindung werden Aufnahmen erkannt (`erkenneAufnahmenImEntwurf`, Texte an die Stelle der Platzhalter, ohne
  `geprueft: false`) und Fotos hochgeladen. Kommt die Verbindung zurück, während ein Formular unerkannte Aufnahmen
  enthält, werden sie dort ebenfalls erkannt, nicht gesendet. Währenddessen sind Felder, Aufnahmeknöpfe und
  Empfängerknöpfe gesperrt, damit nichts überschrieben wird. „Absenden“ mit Verbindung (`MessageForm.vue`):

  ```
  Platzhalter gelöscht        → Aufnahme ohne Text, deren `[Aufnahme n]` nicht mehr im Feld steht: verwerfen (der Melder hat getippt)
  Verbindung unterbrochen?    → einmal `GET /api/health`, erst danach speichern oder senden (die Prüfung kann 15 s hinterherhinken)
  Aufnahmen ohne Text im Feld → erkennen, Hinweis „Text erkannt, bitte prüfen und erneut absenden“, nichts senden
  leere Aufnahmen             → Platzhalter beim Absenden entfernen; sind An oder Inhalt leer: Fehler, nichts senden
  sendeNachricht():           Fotos ohne foto_id → POST /uploads/foto
                              POST /messages  {…, erfasst_at, abgesendet_at, uhr_handy, sende_id, anhaenge_streng}
    201 oder 200 → Bestätigung, Eintrag löschen. 200 mit anderem Text: Hinweis „Bereits als Nr. X übermittelt“
    409          → fehlende Uploads (IDs in `fehlende`): Foto neu hochladen, Aufnahme neu hochladen (nur die ID
                   übernehmen, der Text bleibt), erneut senden, im selben Tipp. Nach zwei Runden ohne `anhaenge_streng`
    Status 0     → als nicht gesendet speichern (Entwurf mit `abgesendet_at`), mit allem, was schon erkannt oder hochgeladen ist
    401          → Login, der Text bleibt
    sonst 4xx/5xx → Fehler am Formular, Text bleibt
  ```

  Die Sende-ID bleibt über alle Versuche gleich. Der Server erkennt Doppelte je Einsatz und Person, auch über eine
  neue Anmeldung hinweg. Uploads tragen dieselbe Sende-ID (Formularfeld `sende_id`), damit das Absenden eines
  Formulars nicht die Uploads eines anderen löscht. Abmelden ohne Verbindung hinterlässt die Marke `abgemeldet` im Store
  `sitzung` (ohne Person): Sobald das ELW erreichbar ist, beendet das Handy die Serversitzung.
- **Zeitstempel:** `erfasst_at` ist die Handy-Zeit der ersten Aufnahme oder Eingabe (bei Sprache beim Druck auf das
  Mikrofon) und bleibt über Speichern, Öffnen und erneutes Absenden gleich. Ein Mikrofondruck ohne Ergebnis oder ein
  wieder geleertes Formular beginnt keine Meldung: `erfasst_at` und `abgesendet_at` werden verworfen. `abgesendet_at` ist der erste Tipp auf
  „Absenden“, der zu einem Versuch führte. Die Liste „Nicht übermittelt“ und „Gesendet“ zeigen die Aufnahmezeit, bei
  „Gesendet“ nachgereichter Nachrichten dahinter den Eingang. ELW und Beobachter zeigen weiter den Eingang
  (`eingang_at`, Serverzeit).
- **Löschen:** nach Bestätigung durch den Server, durch den Melder, beim Abmelden (mit Rückfrage, dann ist auch die
  gespeicherte Anmeldung weg), bei einem anderen Einsatz (`einsatz_uid`, mit Hinweis) und nach 48 h ohne Änderung.
  Einträge einer anderen Person im selben Einsatz werden nie unter fremdem Namen gesendet: Die App fragt, ob sie
  neu anmelden oder löschen soll.
- **Start ohne Verbindung:** Der Service Worker (`melder/sw.ts`, Entscheidungen in `sw-logik.ts`) hält die gebauten
  Dateien der Melder-Seite im Cache `meldi-melder-<Build>` vor. Die Dateiliste schreibt `frontend/build/swPlugin.ts`
  beim Build in `dist/melder/sw.js` (fester Name ohne Hash, `Cache-Control: no-cache`). Registriert wird nur in
  `melder/main.ts`, Gültigkeitsbereich `/melder/`. Navigation auf `/melder/`: erst das Netz mit 3 s Zeitlimit, sonst der
  Cache, ein Update kommt also an, sobald der Rechner erreichbar ist. Dateien der Liste: Cache zuerst. **Alles andere
  beantwortet der Worker nicht**, insbesondere `/api` und den WebSocket. Es gibt kein `skipWaiting`, eine offene Seite
  läuft mit ihrer Version weiter. Der Worker übernimmt die Seite deshalb erst beim zweiten Laden, die erste
  Offline-Fähigkeit gilt nach einmaligem Neuladen. Er braucht ein vertrauenswürdiges HTTPS (lokale CA auf dem Handy),
  sonst registriert der Browser ihn nicht und die Seite läuft wie bisher nur mit Verbindung.
- **Anmeldung ohne Verbindung** (`App.vue`, `shared/useSitzung.ts`): Scheitert `GET /api/auth/me` beim Start ohne Antwort
  (Status 0, nach 5 s) und liegt im Puffer eine Anmeldung (jünger als 48 h), gilt sie als Offline-Anmeldung. Die
  Kopfzeile zeigt „Offline · EA Brand · Max Muster“, Formular und Liste „Nicht übermittelt“ gehen, Absenden wird
  als nicht gesendet gespeichert. Rückfragen zu Einträgen anderer Personen folgen erst später. Kommt der ELW
  wieder (`verbunden`), fragt die App `GET /api/auth/me` erneut: Gültig, dann geht es normal weiter. 401, dann
  erscheint der Login wie bei jeder abgelaufenen Sitzung, der Puffer bleibt, und nach der Neuanmeldung derselben Person
  stehen die Einträge wieder in der Liste. Da der Zugangscode nie gespeichert wird und ein Neuladen ihn
  aus dem Speicher der Seite nimmt, muss dafür der QR-Code neu gescannt werden. Ohne Anmeldung im Puffer (nie
  angemeldet, schon abgemeldet, älter als 48 h) zeigt die Seite „Keine Verbindung zum ELW. Seite neu laden, sobald das
  ELW-WLAN erreichbar ist.“
- **Abmelden ohne Verbindung** (auch nach einem Start ohne Verbindung): Rückfrage und Löschen des Puffers wie sonst,
  dann die Marke `abgemeldet`. Die Seite wartet nicht auf den ELW. Der Server-Logout folgt bei `online` und alle 15 s,
  beim Start der Seite noch vor der Prüfung der Anmeldung. Solange die Marke liegt, gibt es keine Offline-Anmeldung
  (Meldung „Keine Verbindung“). Kommt der ELW zurück, wird erst die Serversitzung beendet und die Marke gelöscht, dann
  erscheint der Login.
- Der Zugangscode kommt nie in den Puffer. Der Worker hält keine Daten außer den gebauten Dateien, nie eine
  API-Antwort.

---

## 5. Schnittstellen (HTTP-API)

Alle Endpunkte unter `/api`. OpenAPI-Dokumentation: `/api/docs`. Authentifizierung über das Session-Cookie. Einzige Ausnahme
sind `GET /zertifikat` und `GET /zertifikat/meldi-root.crt` ohne Anmeldung (Root-Zertifikat der lokalen CA, siehe Abschnitt 9).

| Methode & Pfad | Rolle | Zweck |
|---|---|---|
| `GET /auth/funktionen` | alle, oder Code im Header `X-Meldi-Zugang` | Funktionsnamen des aktiven Einsatzes (für Login, ohne Einsatzdetails) |
| `GET /health` | – | Für das Startfenster: `{ok, stt_bereit, stt_fehler}` (Modell konnte nicht geladen werden), nichts über den Einsatz |
| `POST /auth/login` | – | Anmeldung `{name, rolle, funktion, zugang}` → Cookie. Der Code muss die Rolle erlauben. Beobachter ohne Funktion |
| `GET /auth/anmeldungen` | elw | Aktive Anmeldungen des Einsatzes: Name, Rolle, Funktion, seit wann |
| `GET /auth/me` | alle | eigene Anmeldung (Name, Rolle, Funktion, Einsatz, `einsatz_uid`) |
| `POST /auth/logout` | alle | Session serverseitig beenden |
| `POST /speech/transcribe` | melder, elw | Audio + `field` (`an`/`inhalt`) → Text, Rohtext, Zeiten, Empfänger-Vorschläge |
| `POST /uploads/foto` | melder, elw | Foto (+ optional `gps_lat`, `gps_lon`, `aufgenommen_at`, `sende_id`) vorläufig ablegen → `foto_id` |
| `POST /messages` | melder, elw | Nachricht anlegen (`201`), `anhaenge` = IDs vorläufig abgelegter Aufnahmen/Fotos. Bekannte `sende_id` (je Einsatz und Person) → `200` mit der vorhandenen Nachricht. Mit `anhaenge_streng` und einem fehlenden Anhang wird nichts angelegt: `409` mit `detail` und `fehlende` (IDs). Zusätzlich `abgesendet_at` (Handy-Uhr beim Absenden), `uhr_handy` (Handy-Uhr beim Versand) und je Feld `eingabe.<feld>.geprueft = false` für Text, den der Melder nicht gesehen hat (die Melder-Seite setzt es nicht mehr, sie sendet erst nach der Prüfung durch den Melder). Die Antwort nennt `abgesendet_at`, `uhr_abweichung_s` und `nachgereicht` |
| `GET /messages` | alle | ELW und Beobachter: alle des Einsatzes · Melder: nur eigene der aktuellen Anmeldung. `?nur_eigene=true`: für alle nur die eigenen (Melder-Ansicht) |
| `GET /messages/{id}` | elw, beobachter | Einzelne Nachricht |
| `GET /messages/{id}/audit` | elw, beobachter | Änderungsprotokoll, mit Name |
| `GET /messages/{id}/anhaenge/{anhang_id}` | elw, beobachter | Datei eines Anhangs aus der Einsatzablage |
| `PUT /messages/{id}/status` | elw | `{status}` = `neu` / `erledigt`. Mit Audit, gleicher Status ändert nichts |
| `WS /ws/elw` | elw, beobachter | Ereignisse `nachricht.neu` und `nachricht.geaendert`, jeweils `{"type": …, "nachricht": …}` |
| `GET /technik` | elw | Technik im Blick (Spracherkennung, Einsatzablage, Rechner, Live-Verbindungen, Version) mit Ampelstufe und Meldungen. Die Stufen bewertet der Server (`services/technik.py`), die ELW-Ansicht fragt alle 15 s ab. `?frisch=1` erzwingt eine neue Prüfung der Einsatzablage, sonst gilt ein Ergebnis 10 s. Die Prüfung läuft in einem Thread, eine hängende NAS blockiert den Server nicht |
| `GET /zugang` | elw, melder | Links, die die Rolle weitergeben darf (ELW alle drei, Melder nur `melder`): `{rolle, link, erstellt_at}` |
| `GET /zugang/{rolle}/qr.svg` | elw, melder (nur `melder`) | QR-Code des Links als SVG, lokal mit `segno` erzeugt |
| `POST /zugang/{rolle}/ersetzen` | elw | Neuer Code. Anmeldungen mit dem alten enden sofort, außer der eigenen |
| `GET /zugang/starter` | nur Startfenster | Melder- und ELW-Link. Nur mit Header `X-Meldi-Starter` = `MELDI_STARTER_TOKEN`, sonst `404` |

Rollen: **melder** erfasst und sieht nur eigene Nachrichten. **elw** sieht alles, setzt den Status und erfasst
selbst über die Melder-Ansicht (Funk, Telefon). **beobachter** sieht alles (z.B. Einsatzleiter am Handy),
erfasst und ändert nichts.

Fehlercodes: `401` nicht angemeldet, `403` falsche Rolle bzw. Zugangscode ungültig, ersetzt oder für eine andere
Ansicht (bewusst nicht `401`, das das Frontend als abgelaufene Sitzung behandelt), `429` mehr als 20 falsche Codes je
Minute (für alle Absender zusammen, gültige Codes kommen weiter durch), `400` kein lesbares Foto, mehr als 5 Fotos, `413` Aufnahme bzw. Foto zu groß,
`422` Validierung, `503` Spracherkennung nicht verfügbar (UI: „bitte tippen“).

---

## 6. Datenmodell

```
einsatz 1───* funktion
   │ 1
   ├───* zugang 1───* anmeldung (zugang_id)
   ├───* anmeldung *───1 user
   │        │ 1
   └───* nachricht *───────┘ (von_user)
            │ 1      └──0..1 funktion (an_funktion)
            ├───* anhang
            └───* audit_event
```

| Tabelle | Wesentliche Felder | Hinweise |
|---|---|---|
| `einsatz` | `uid`, `bezeichnung`, `beginn`, `ende`, `naechste_lfd_nr`, `ablage_ordner` | Im Betrieb eine Datenbank pro Einsatz. Genau ein Einsatz mit `ende = NULL` ist aktiv. `ablage_ordner` wird bei der ersten Nachricht festgelegt. |
| `funktion` | `einsatz_id`, `name`, `aliase`, `sortierung` | Je Einsatz. `aliase` = gesprochene Varianten („Einsatzleitwagen“ für „ELW“). Dient als Schnellauswahl, Empfänger-Zuordnung und STT-Vokabular. |
| `user` | `name` | Nur der selbst angegebene Name. Wird bei der ersten Anmeldung angelegt. |
| `zugang` | `einsatz_id`, `rolle`, `code`, `erstellt_at`, `ersetzt_at`, `ersetzt_von_anmeldung_id` | Höchstens ein gültiger Code je Einsatz und Rolle (`ersetzt_at = NULL`, partieller Index). Klartext, weil das ELW den QR-Code jederzeit wieder zeigen muss. Ersetzte Codes bleiben als Nachweis stehen. |
| `anmeldung` | `user_id`, `einsatz_id`, `rolle` (`melder`/`elw`/`beobachter`), `funktion`, `zugang_id`, `token_hash`, `gueltig_bis`, `abgemeldet_at` | = Session. Token nur im Cookie, in der DB nur SHA-256. `zugang_id`: mit welchem Code die Anmeldung entstand. |
| `nachricht` | `lfd_nr`, `von_funktion`, `von_user_id`, `anmeldung_id`, `an`, `an_funktion_id`, `inhalt`, `status`, `erfasst_at`, `abgesendet_at`, `eingang_at`, `uhr_abweichung_s`, `eingabe` (JSON), `sende_id`, `ablage_ordner` | `(einsatz_id, lfd_nr)` und `(einsatz_id, von_user_id, sende_id)` eindeutig. `abgesendet_at` und `erfasst_at` sind Handy-Uhren, `uhr_abweichung_s` = `eingang_at` − Handy-Uhr beim Versand. `ablage_ordner` relativ zu `MELDI_ABLAGE_DIR`, gespeichert statt berechnet. `eingabe` hält je Feld Art (Sprache/Text), STT-Rohtext und Modell – Grundlage für die Auswertung der Erkennung im Echtbetrieb. |
| `anhang` | `nachricht_id`, `art` (`audio`/`foto`), `feld`, `dateiname`, `mime`, `groesse`, `sha256`, `hochgeladen_at`, `meta` (JSON) | Die Datei liegt in der Einsatzablage (Abschnitt 8.6). `meta`: bei Audio Rohtext, Modell, Dauer; bei Fotos Abmessungen, ggf. GPS und Aufnahmezeit. |
| `audit_event` | `nachricht_id`, `user_id`, `funktion`, `aktion`, `zeitpunkt`, `aenderungen` (JSON alt/neu) | **Append-only**, wird nie geändert oder gelöscht. |

Enums: `status` = `neu` · `erledigt`. Das ELW setzt ihn per Klick, jeder Wechsel steht mit
Name im `audit_event`. Er ordnet nur den Eingang im ELW, eine Sichtung im Sinne der Stabsarbeit ist er nicht. Einen
Zwischenstatus „gesichtet“ gab es bis Migration 0008, sie setzt solche Nachrichten mit Audit-Eintrag (Funktion
`Meldi-Update`) zurück auf `neu`.

Schema-Änderungen nur per **Alembic-Migration** (`backend/alembic/versions/`); sie laufen beim App-Start
automatisch (`upgrade_database()`).

---

## 7. Spracherkennung

### 7.1 Konzept

- **Push-to-Talk pro Feld** statt freiem Gesamtdiktat: Die Zuordnung zu Von/An/Inhalt ist eindeutig, der Prompt
  kann je Feld passen, Fehler bleiben lokal. „Von“ ergibt sich aus der Anmeldung. Eine Priorität gibt es bewusst nicht (entfallen in Phase 3).
- **Mensch bestätigt immer:** Der erkannte Text landet editierbar im Feld, erst „Absenden“ erzeugt die Nachricht.
- **Lokal:** faster-whisper (CTranslate2, int8 auf der CPU). Modell `large-v3-turbo`.

### 7.2 Pipeline (`stt/`)

| Schritt | Umsetzung |
|---|---|
| Aufnahme | `MediaRecorder` im Browser, mono, **ohne** Echo-/Rauschunterdrückung und AGC (Rohaudio), 64 kbit/s. Android: webm/opus, iOS: mp4/aac. Stille-Stopp relativ zum Grundrauschen. Zum Vergleich: `?audio=verarbeitet`. |
| Dekodierung | `whisper.decode_audio()` mit PyAV (bringt FFmpeg mit) → 16 kHz mono float32. Eigene Implementierung, weil `faster_whisper.decode_audio` mit PyAV ≥ 15 nicht läuft. |
| Erkennung | `language="de"`, `beam_size=5`, Silero-VAD, `condition_on_previous_text=False`, feldspezifischer `initial_prompt` (+ `hotwords` für „An“) |
| Prompt „An“ | Funktionsnamen **und Aliase** des Einsatzes. Ohne Aliase zieht der Prompt z.B. „Einsatzleitwagen“ zum ähnlichen „Einsatzleitung“. |
| Prompt „Inhalt“ | Beispielmeldung mit Fachbegriffen (PA, C-Rohr, RTW, NEF, DLK, Hydrant …) |
| Halluzinationsfilter | Bekannte Untertitel-Floskeln („Untertitel im Auftrag des ZDF“ …) und Segmente mit hoher No-Speech-Wahrscheinlichkeit bei geringer Konfidenz werden verworfen. |
| Normalisierung | Leerraum, Großschreibung von Abkürzungen (RTW, DLK, HLF …) |
| Wiederholungen („An“) | `entferne_wiederholungen()`: Das Modell wiederholt kurze Eingaben gern („Einsatzabschnitt, Brand, Einsatzabschnitt, Brand.“). Direkt aufeinanderfolgende gleiche Wortfolgen werden reduziert. |
| Empfänger-Zuordnung | `match_funktion()`: Füllwörter entfernen („an die …“), `rapidfuzz.ratio` gegen Name, Aliase und generierte Varianten („EA X“ → „Einsatzabschnitt X“, „Abschnitt X“). Ab 80 % automatisch übernommen. |

### 7.3 Austauschbarkeit

Alles hinter dem Protokoll `SpeechToText` (`load()`, `transcribe(audio, hint) -> Transcript`). Andere Engines
(whisper.cpp, eigenes Fine-Tuning, GPU-Rechner) lassen sich einsetzen, ohne API oder Frontend zu ändern.

### 7.4 Messung

Ergebnisse und Bewertung: [spracherkennung-messung.md](spracherkennung-messung.md). Kurzfassung: Die Idee
funktioniert. Mit echter Stimme und `large-v3-turbo` liegt die Wortfehlerrate bei 6 %, die Empfänger werden zu
100 % richtig zugeordnet, ca. 3 s pro Meldung bei 8 CPU-Threads. Entscheidend ist unverarbeitetes Audio vom Handy.

---

## 8. Querschnittliche Konzepte

### 8.1 Zeitstempel und Nachvollziehbarkeit

- **Maßgeblich ist `eingang_at`** (Serverzeit beim Speichern). Die Handy-Uhr (`erfasst_at`, Beginn der Erfassung)
  wird nur informativ gespeichert – Handyuhren können abweichen.
- Alle Zeitpunkte werden als UTC gespeichert (`UTCDateTime`) und nur zeitzonenbehaftet angenommen
  (Pydantic `AwareDatetime`); die Anzeige erfolgt in Ortszeit.
- **Laufende Nummer** pro Einsatz, vergeben per atomarem `UPDATE … RETURNING` – auch bei gleichzeitigen Meldungen
  lückenlos und ohne Dubletten.
- Jede Anlage/Änderung erzeugt einen `audit_event` mit alt/neu-Werten.

### 8.2 Datenschutz und Sicherheit

| Thema | Maßnahme |
|---|---|
| Datenfluss | Handy → HTTPS → ELW-Rechner → NAS daneben (Kabel). Sonst nichts. Auf dem Handy liegt nur der Offline-Puffer (4.4). |
| Spracherkennung | Lokal mit Whisper. **Keine Web Speech API** (Chrome/Android sendet an Google, Safari an Apple). |
| Externe Ressourcen | Keine CDNs, Schriften oder Telemetrie; erzwungen per CSP `default-src 'self'`. |
| Offline | `MELDI_STT_LOCAL_FILES_ONLY=true`, `HF_HUB_OFFLINE=1` (in der Dienstkonfiguration gesetzt). |
| Netz | uvicorn nur auf `127.0.0.1`; von außen ausschließlich über Caddy/HTTPS. Mit `zertifikat.json` ein Let's-Encrypt-Zertifikat für den WLAN-Namen (`meldi.<name>.dedyn.io`, zeigt auf die private WLAN-Adresse), sonst die lokale CA. Im Zertifikat-Betrieb stehen in den QR-Links immer der erste Name, nie eine IP. |
| Zertifikat | Caddy holt es per DNS-01 über deSEC, kein offener Port. Der deSEC-Token steht nur in `zertifikat.json` und als `DESEC_TOKEN` in der Umgebung von Caddy (im Caddyfile nur als `{env.DESEC_TOKEN}`), nie beim Server, nie auf der Kommandozeile oder im Log. Caddy läuft mit `admin off`. Token-Richtlinie nur für TXT unter `_acme-challenge.meldi.<name>`. CAA-Eintrag: nur Let's Encrypt, nur das eigene ACME-Konto, nur `dns-01`. Der echte Name steht in keiner versionierten Datei (`tools/leak_check.py`). |
| Anmeldung | **Zugang per QR-Code** je Einsatz und Rolle (4.1), serverseitig in `zugang_service` geprüft, auch für `GET /auth/funktionen`. Codes stehen nie im Log, in der Ablage oder im Browser-Speicher und nach dem Laden nicht mehr in der Adressleiste. Fehlversuche werden gezählt und geloggt. Das ELW sieht unter „Angemeldet“, wer im System ist, und kann jeden Code ersetzen. Namen sind weiter nicht geprüft. |
| Session | Zufallstoken (256 bit) im Cookie `HttpOnly; Secure; SameSite=Strict`; in der DB nur SHA-256; Abmelden beendet serverseitig. |
| Rechte | Die Rolle folgt aus dem Code. Serverseitig je Endpunkt (`ElwAnmeldung`, `LeseAnmeldung`, `MeldeAnmeldung` in `api/deps.py`); WebSocket prüft Rolle beim Verbindungsaufbau. Melder sehen nur eigene Nachrichten der aktuellen Anmeldung. |
| Privathandys | `Cache-Control: no-store` für die API; localStorage und sessionStorage bleiben ungenutzt. Nur die Melder-Seite hält im Klartext in IndexedDB, was noch nicht übermittelt ist, und die eigene Anmeldung (Name, Funktion, Funktionsliste), nie den Zugangscode (4.4). Gelöscht wird nach Bestätigung durch den ELW, beim Abmelden, bei anderem Einsatz und nach 48 h. Schutz bietet die Bildschirmsperre des Handys. Die Beobachter-Ansicht zeigt **alle** Nachrichten des Einsatzes auf einem Privathandy: Rolle nur gezielt vergeben, Filter und Liste liegen nur im Speicher, Abmelden leert die Ansicht. |
| Fotos | Vom Handy direkt hochgeladen (Kamera über `<input capture>`). Die App hält ein Foto nur im Offline-Puffer (4.4), bis der ELW es bestätigt hat; ob die Kamera-App zusätzlich in die Galerie speichert, hängt vom Gerät ab (vor dem Einsatz prüfen). Der Server dekodiert und speichert sie neu als JPEG; nur GPS und Aufnahmezeit bleiben als EXIF erhalten. Ablage wie Audio (8.6). |
| Audio | Aufnahmen abgesendeter Nachrichten liegen in der Einsatzablage auf dem ELW-Rechner (8.6). Nie abgesendete Aufnahmen werden nach dem Absenden bzw. Abmelden gelöscht, bei abgelaufenen Anmeldungen spätestens beim nächsten Serverstart. Zusätzlich `MELDI_STT_KEEP_AUDIO=true` (nur Testphase, Benchmark-Material). |
| Header | CSP (`img-src` zusätzlich `blob:` für die Foto-Vorschau), `Permissions-Policy: microphone=(self)`, `Referrer-Policy: no-referrer`, `X-Content-Type-Options: nosniff`, `frame-ancestors 'none'` |

Betriebliche Empfehlungen (BitLocker, Firewall, Löschfristen): [betrieb.md](betrieb.md).

### 8.3 Fehlerbehandlung

- Spracherkennung nicht verfügbar (Modell fehlt, Fehler) → `503`, UI zeigt „bitte tippen“. **Tippen geht immer.**
- Modell lädt im Hintergrund beim Start; Ladefehler werden geloggt, der Server bleibt erreichbar.
- Senden fehlgeschlagen (Netz weg) → die Nachricht wartet im Offline-Puffer des Handys, der Melder öffnet sie nach der
  Rückkehr, prüft sie und sendet selbst (4.4).
- Abgelaufene Session → Melder landet auf der Anmeldung.

### 8.4 Konfiguration

Umgebungsvariablen mit Präfix `MELDI_` oder `backend/.env` (Vorlage: `backend/.env.example`), definiert in `app/config.py`.

| Variable | Standard | Bedeutung |
|---|---|---|
| `MELDI_DATA_DIR` | `<repo>/data` | Lokal: Datenbanken, Modelle, Logs, ggf. Testaufnahmen |
| `MELDI_ABLAGE_DIR` | `DATA_DIR/ablage` | Einsatzablage (8.6), vom Startfenster auf den Einsatzordner gesetzt |
| `MELDI_EINSATZ_KENNUNG` | leer | vom Startfenster: Datenbank unter `DATA_DIR/einsaetze/<kennung>/` |
| `MELDI_EINSATZ_BEZEICHNUNG` | leer | vom Startfenster: Name für einen neuen Einsatz |
| `MELDI_ABLAGE_NEU_AUFBAUEN` | `false` | vom Startfenster: Einträge aus der Datenbank neu schreiben (8.6) |
| `MELDI_ADRESSE` | leer | Basis der Links in den QR-Codes, vom Startfenster gesetzt (z.B. `https://192.168.8.10`). Leer: aus dem Host der Anfrage |
| `MELDI_ADRESSE_FEHLT` | `false` | Vom Startfenster bei eigenem Proxy ohne `adresse` in `einstellungen.json`. Bei `true` (und leerer `MELDI_ADRESSE`) antworten `GET /api/zugang` und die QR-Bilder mit `409` und einem Hinweis, das Ersetzen eines Codes mit `204` ohne Links (Widerruf bleibt möglich), und nur `/api/zugang/starter` liefert weiter die Links für „Im Browser öffnen“ |
| `MELDI_STARTER_TOKEN` | leer | vom Startfenster je Start erzeugt, nur in der Umgebung des Servers. Leer: `GET /api/zugang/starter` antwortet `404` |
| `MELDI_MAX_FOTOS` / `_MAX_FOTO_BYTES` | `5` / 8 MB | je Nachricht / je Foto (das Frontend nimmt ebenfalls 5 an) |
| `MELDI_DATABASE_URL` | SQLite in `DATA_DIR` | alternative Datenbank |
| `MELDI_COOKIE_SECURE` | `true` | nur für lokale Entwicklung ohne HTTPS `false` |
| `MELDI_SESSION_HOURS` | `24` | Gültigkeit einer Anmeldung |
| `MELDI_STT_ENABLED` | `true` | Spracherkennung an/aus |
| `MELDI_STT_MODEL` | `large-v3-turbo` | Name oder Pfad zu einem CTranslate2-Modell |
| `MELDI_STT_DEVICE` / `_COMPUTE_TYPE` | `cpu` / `int8` | |
| `MELDI_STT_CPU_THREADS` | `0` (alle) | |
| `MELDI_STT_BEAM_SIZE` | `5` | |
| `MELDI_STT_MODEL_DIR` | `DATA_DIR/models` | |
| `MELDI_STT_LOCAL_FILES_ONLY` | `false` | im Einsatzbetrieb `true` |
| `MELDI_STT_MAX_AUDIO_SECONDS` / `_MAX_UPLOAD_BYTES` | `90` / 10 MB | |
| `MELDI_STT_KEEP_AUDIO` | `false` | nur Testphase: Aufnahmen speichern |

### 8.5 Tests

| Ebene | Wo | Inhalt |
|---|---|---|
| Unit | `tests/test_postprocess.py`, `test_audio.py` | Halluzinationsfilter, Empfänger-Zuordnung, Dekodierung von webm/opus, mp4/aac, ogg, wav |
| API | `tests/test_api.py` | Anmeldung, Rechte, lfd. Nr., Audit, WebSocket, Transcribe (mit `FakeSTT`), Header |
| Technik | `tests/test_technik.py` | Schwellen und Stufen (`bewerte`), Prüfung der Ablage mit eigener Uhr und ohne Warten, Endpunkt, Ladefehler, keine Daten in der Antwort |
| Ablage | `tests/test_ablage.py`, `test_foto.py` | Ordner und Dateien je Nachricht, Übernahme/Löschen vorläufiger Uploads, Rollback, Sende-ID, fehlende Uploads, Fotos (GPS, Metadaten, Grenzen) |
| Startfenster | `tests/test_starter.py` | Ordner analysieren, Kennungsdatei, Kindprozesse (ohne Tk), Zertifikat mit Fake-Caddy und selbst erzeugten Zertifikaten |
| Migrationen | `tests/test_migrations.py` | Upgrade/Downgrade gegen eine Datenbank mit Daten (Fremdschlüssel bei Batch-Migrationen) |
| Modell (langsam) | `tests/test_whisper.py` | Echte Erkennung + Stille ohne Halluzination (`MELDI_TEST_WHISPER=1`) |
| Qualität | `tools/stt_bench` | Modellvergleich auf Testaufnahmen |

Jeder Test bekommt eine eigene SQLite-Datei mit echten Migrationen und eine eigene Einsatzablage.

### 8.6 Einsatzablage

Ziel ist eine lückenlose Dokumentation, die auch ohne Meldi lesbar bleibt. Jede Nachricht wird beim Absenden
zusätzlich zur Datenbank als Ordner abgelegt (`services/ablage.py`):

```
<MELDI_ABLAGE_DIR>/2026-11-07_1432_Übung_E3/
  einsatz.json
  0007_EA-Brand/
    nachricht.txt      zum Lesen: Nr., Von, An, Zeiten, Inhalt, Rohtext, Anhänge
    nachricht.json     vollständig, inkl. SHA-256 der Anhänge
    protokoll.jsonl    Audit, append-only (eine Zeile je Ereignis)
    an_1.webm  inhalt_1.webm  inhalt_2.webm  foto_1.jpg
```

- **NAS:** Im Betrieb ist die Wurzel der Ordner, den das Startfenster festlegt (mit Kennungsdatei
  `meldi-einsatz.json`). Bewusst ohne Puffer: Die Ablage liegt neben dem Rechner, fällt sie aus, schlägt das Absenden
  fehl.
- **Neuaufbau:** Fehlt der Einsatzordner, schreibt `MELDI_ABLAGE_NEU_AUFBAUEN` die lesbaren Einträge aus der
  Datenbank neu in einen neuen Ordner. `protokoll.jsonl` entsteht zuletzt und bekommt einen eigenen Eintrag, fehlende
  Audios und Fotos stehen in `nachricht.txt/json`. Vorhandene Einträge bleiben unberührt, der Vorgang ist wiederholbar.
- **Vorläufige Uploads:** Aufnahmen und Fotos entstehen vor der Nachricht. `transcribe` bzw.
  `uploads/foto` legen sie lokal unter `DATA_DIR/…/vorlaeufig/<anmeldung_id>/` ab und geben eine ID zurück, die das Formular
  beim Absenden in `anhaenge` mitschickt. Der Server prüft, dass die ID zur selben Anmeldung gehört. Der
  MIME-Typ folgt aus einer festen Liste von Endungen, nie aus Angaben des Handys.
- **Fehlende Uploads** (z.B. Serverneustart zwischen Aufnahme und Absenden) blockieren das Absenden nicht. Die
  Nachricht kommt an, das Fehlen steht im Protokoll und in `nachricht.txt`, das Handy zeigt einen Hinweis. Der
  Offline-Puffer sendet mit `anhaenge_streng`: Dann antwortet der Server `409` mit den fehlenden IDs, das Handy lädt
  sie aus seinem Puffer neu hoch, und die Nachricht kommt mit allen Anhängen an.
- **Wiederholtes Absenden:** Jedes Formular schickt eine `sende_id`. Kommt sie ein zweites Mal (Antwort ging
  verloren), liefert der Server die schon angelegte Nachricht zurück (`200`) statt einer zweiten.
- **Fotos:** Das Handy liest GPS und Aufnahmezeit aus den EXIF-Daten (`exifr`, gebündelt), verkleinert auf
  2560 px lange Kante (JPEG) und lädt hoch. Der Server dekodiert das Bild vollständig (Pillow, Schutz vor
  Dekompressionsbomben: Abmessungen werden vor dem Dekodieren geprüft, höchstens 25 MP, höchstens zwei
  Fotos gleichzeitig), begrenzt auf 4096 px, speichert es neu als JPEG und schreibt GPS und Aufnahmezeit
  wieder in die EXIF-Daten. Fremde Metadaten (Gerät, Software) fallen dabei weg. Viele Android-Handys geben
  Fotos ohne GPS an den Browser weiter; dann fehlt es.
- **Konsistenz:** Die Uploads werden vor der Datenbanksperre in einen Bereitstellungsordner kopiert und
  gehasht. In der Transaktion wird dieser Ordner nur noch umbenannt und um `nachricht.txt/json` und
  `protokoll.jsonl` ergänzt. Schlägt etwas fehl, wird der Ordner entfernt und die Transaktion zurückgerollt; die
  vorläufigen Uploads bleiben erhalten, erneutes Senden funktioniert.
- **Nie abgesendet:** Nach dem Absenden fallen die übernommenen Uploads weg, alle mit derselben `sende_id` und alle
  ohne `sende_id`, die laut Server-Zeitstempel vor dem Absenden hochgeladen wurden (alte Clients). Uploads mit anderer
  `sende_id` gehören zu einem anderen Formular der Anmeldung, das noch wartet, und bleiben. Alle gehen beim Abmelden. Bei abgelaufenen Anmeldungen ohne
  Abmelden bleiben sie bis zum nächsten Serverstart liegen.
- **Dateisperren (Windows):** Virenscanner oder geöffnete Programme sperren Dateien. Umbenennen, Ersetzen und
  Anhängen werden deshalb bis zu ca. 1,5 s wiederholt. Bleibt die Sperre, antwortet der Server mit `503`, die
  Nachricht bzw. der Status wird zurückgerollt, und erneutes Senden funktioniert.
- **Serverstart:** Ist der Ablageort nicht beschreibbar (z.B. Datenträger fehlt), startet der Server nicht.
- **Nie überschreiben:** Existiert der Ordner einer Nachricht schon (Rest eines abgebrochenen Absendens), wird
  er in `…_alt_<Zeitstempel>` umbenannt.
- **Feste Pfade:** Einsatz- und Nachrichtenordner werden einmal festgelegt und in der Datenbank gespeichert.
  Eine geänderte Zeitzone oder Bezeichnung verschiebt nichts.
- `einsatz.json` wird nur geschrieben, wenn sich der Inhalt geändert hat.
- **Zeiten** in `nachricht.txt` in der Zeitzone des ELW-Rechners, in den JSON-Dateien als ISO-8601 mit Offset.

---

## 9. Verteilungssicht

```
┌────────── ELW ──────────────────────────────────────┐
│  LTE-/WLAN-Router ── WLAN ── Handys der Melder      │
│        │                                            │
│        └── LAN ── ELW-Rechner (Windows)             │
│                    ├─ Startfenster (meldi-start)    │
│                    │   ├─ Kind: Caddy   :443/:80      │
│                    │   └─ Kind: uvicorn 127.0.0.1:8000│
│                    ├─ data/ (einsaetze/, models/,     │
│                    │         caddy/)                  │
│                    └─ Kabel ── NAS (Einsatzablage)    │
└─────────────────────────────────────────────────────┘
         ┆ optional: WireGuard-VPN für Melder außer WLAN-Reichweite
```

**HTTPS ist Pflicht**, weil Browser das Mikrofon nur in sicheren Kontexten freigeben (Ausnahme `localhost`). Der
ELW-Rechner nutzt genau diese Ausnahme: „Im Browser öffnen“ geht immer auf `http://localhost:8000`, ohne Caddy und
ohne Zertifikat. `Secure`-Cookies gelten dort auch ohne HTTPS. Die Links in den QR-Codes kommen weiter aus
`MELDI_ADRESSE`, zeigen also auf die Adresse für die Handys.

| Frage | Empfehlung | Details |
|---|---|---|
| Wie erreichen die Handys den ELW? | PoC: ELW-WLAN. Größere Einsatzstellen: WireGuard-VPN. **Kein offener Port** (Mobilfunk meist ohne feste/öffentliche IP; sonst Daten offen im Internet). | [betrieb.md](betrieb.md#netzwerk) |
| Woher kommt das Zertifikat? | Wahl im Startfenster (`starter/verbindung.py`, gemerkt in `data/einstellungen.json`). „deSEC“: `meldi.<name>.dedyn.io` + Let's Encrypt per DNS-Challenge, geholt von Caddy (keine Installation auf den Handys, E17). „Lokal“ und Rückfall: lokale CA (`tls internal`) in `data/caddy/`, Root einmal je Handy über den Zertifikat-QR (E16). | [betrieb.md](betrieb.md#https-zertifikat) |

**Lokale CA** (`deploy/Caddyfile`, Verbindung „Lokal“ und Rückfall):

- `storage file_system {$MELDI_CADDY_DIR}` (`data/caddy/`) in beiden Caddyfiles und `skip_install_trust`. Die CA
  hängt so nicht am Benutzerprofil und bleibt über Updates und Benutzer gleich. Eine CA am alten Ort (`%AppData%\Caddy`,
  `$XDG_DATA_HOME/caddy`, `~/.local/share/caddy`) übernimmt das Startfenster einmalig (`verbindung.uebernimm_alte_ca`, Marke in `data/einstellungen.json`, damit ein
  gelöschtes `data/caddy/` eine neue CA bekommt).
- Per HTTP leitet Caddy nur `/zertifikat*` an den Server, alles andere per `308` auf HTTPS. `GET /zertifikat` ist eine
  Anleitung mit Fingerabdruck, `GET /zertifikat/meldi-root.crt` die Datei aus `MELDI_CA_ROOT`. Beide ohne Anmeldung, der
  Server liest nur diese eine Datei. Ohne `MELDI_CA_ROOT` (deSEC aktiv) `404`.

**Zertifikat über deSEC** (`starter/zertifikat.py`, Verbindung „deSEC“, nur mit `zertifikat.json`):

| Datei | Inhalt |
|---|---|
| `deploy/caddy/`, `deploy/bin/caddy(.exe)` | Meldis eigener Caddy: Go-Modul (`main.go`, `go.mod`, `go.sum`) mit dem offiziellen Caddy und dem deSEC-Modul `caddy-dns/desec`. Gebaut mit `tools/caddy_bauen.py`, in CI vom Job `Caddy-Build` geprüft, Updates über Dependabot (`gomod`). Kein Download mit Prüfsumme in `WERKZEUGE`, dafür `go.sum` und `go mod verify`. Der Bau schreibt die Lizenztexte aller eingebundenen Go-Module und von Go nach `deploy/bin/caddy-lizenzen-windows.txt`, das Paket legt sie als `lizenzen/caddy-lizenzen.txt` bei (fehlt einem Modul die Lizenzdatei, bricht der Bau ab) |
| `deploy/Caddyfile.desec` | Seite `https://{$MELDI_HOSTS}` (alle Namen) mit `issuer acme` (`dir {$MELDI_ACME_CA}`, `dns desec`, Token als `{env.DESEC_TOKEN}`, `propagation_timeout 90s`). `admin off`, wie in `deploy/Caddyfile`. Teil ab `encode` gleich wie dort |
| `deploy/beispiele/Caddyfile.desec-eigen` | Dasselbe für Nutzer mit eigenem Caddy vor Meldi (Verbindungsart „Eigener Proxy“). CI validiert es mit dem eigenen Build |
| `<MELDI_DATA_DIR>/zertifikat.json` | `namen` (der erste ist der WLAN-Name), `desec_token`, optional `email` und `server`. Von Hand angelegt, überlebt Updates |
| `<MELDI_DATA_DIR>/caddy/certificates/<ca-verzeichnis>/<name>/<name>.crt` | Das Zertifikat (mit Zwischenzertifikat), von Caddy abgelegt. Das Startfenster liest nur die `.crt`. `<ca-verzeichnis>` leitet sich aus der ACME-URL ab wie in certmagic (`ACMEIssuer.issuerKey`): Host plus Pfad mit `-`, also `acme-v02.api.letsencrypt.org-directory` bzw. `acme-staging-v02.api.letsencrypt.org-directory`. Mit Staging liegt es so in einem anderen Ordner als das echte |
| `<MELDI_DATA_DIR>/caddy/acme/…` | ACME-Konto von Caddy (die Konto-URI für den CAA-Eintrag, siehe [betrieb.md](betrieb.md#https-zertifikat)) |
| `<MELDI_DATA_DIR>/logs/caddy.log` | Ausgabe von Caddy, dort stehen auch die Fehler beim Holen |

Ablauf beim Start eines Einsatzes:

- Bei „Lokal“ liest das Startfenster `zertifikat.json` und den Speicher von Caddy gar nicht. Ohne oder mit fehlerhafter
  `zertifikat.json` ist „deSEC“ nicht wählbar.
- Caddy bekommt in seiner Umgebung `MELDI_HOST` (erster Name, auch gegen ein gesetztes `MELDI_HOST`), `MELDI_HOSTS` (alle
  Namen, durch Leerzeichen, für die Seitenadresse), `MELDI_CADDY_DIR`, `MELDI_ACME_CA` (Let's Encrypt, mit
  `"server": "letsencrypt-staging"` dessen Test-Server), `MELDI_EMAIL_OPTION` (leer oder `email <adresse>`, als Text
  eingesetzt, weil ein leerer Platzhalter für die E-Mail Caddy abbrechen ließe) und `DESEC_TOKEN`. Der Server bekommt nie
  den Token. `MELDI_ADRESSE` für die QR-Links wird `https://<erster Name>`.
- Mit brauchbarem Zertifikat im Speicher (da, nicht abgelaufen, gilt für den ersten Namen, kein Staging bei echtem Server)
  startet Caddy sofort mit `Caddyfile.desec`. Die Erneuerung macht Caddy selbst im Hintergrund, ohne Neustart. Fehlt es
  oder ist es unbrauchbar, startet Caddy trotzdem mit `Caddyfile.desec` und holt es. Das Startfenster wartet höchstens 180 s
  („Zertifikat wird geholt...“, abbrechbar mit „Ohne Zertifikat starten“ oder Schließen), bis eines im Speicher liegt,
  und startet erst dann den Server, weil seine Adresse davon abhängt.
- Kommt keines (Zeitgrenze, Abbruch, Caddy beendet sich), startet Caddy mit `Caddyfile` (lokale CA) und der Server mit
  deren Adresse und Root: derselbe Rückfall wie vor E17, mit rotem Hinweis und Verweis auf `data/logs/caddy.log`.
- Anzeige im Startfenster, im Takt neu aus dem Speicher bewertet: Gültigkeit, rot nach Ablauf, gelbe Hinweise unter 14
  Tagen Rest (die Erneuerung klappt dann offenbar nicht), bei einem Staging-Zertifikat, bei einem Namen, der am
  ELW-Rechner nicht auf eine eigene Adresse oder `127.x` auflöst (Prüfung höchstens 3 s), und bei einem Zertifikat älter
  als 120 Tage (deSEC löscht Namen nach sechs Monaten ohne Änderung). Mehrere Namen: Alle stehen in der Seitenadresse,
  Caddy holt je Name ein Zertifikat. Angezeigt wird das des ersten.
- `data/zertifikat/` einer älteren Installation (lego) wird nicht mehr gelesen und nicht gelöscht.

**Schnittstelle zum Vorbau** (E18): Meldi spricht nur HTTP auf `127.0.0.1:8000` (mit eigenem Proxy konfigurierbar).
`Host` bleibt unverändert, `X-Forwarded-Proto` und `X-Forwarded-For` glaubt der Server nur den Adressen aus
`--forwarded-allow-ips`, WebSockets (`/api/ws`) und Uploads bis 12 MB müssen durchgehen. Der Vorbau (Caddy, nginx,
Traefik) liegt auf demselben oder einem anderen Rechner. Die Beispiele stehen in `deploy/beispiele/`.

---

## 10. Architekturentscheidungen

| # | Entscheidung | Begründung | Verworfen |
|---|---|---|---|
| E1 | **Web-App** statt nativer App | Private Handys, nichts installieren, ein Code für Android/iOS | Native App (Store, Verteilung, zwei Plattformen) |
| E2 | **Spracherkennung auf dem Server (Whisper)** | Datenschutz; einheitliche Qualität unabhängig vom Handy; Vokabular steuerbar | Web Speech API (Audio an Google/Apple); Whisper im Browser (zu langsam/groß auf Handys) |
| E3 | **Push-to-Talk pro Feld** | Eindeutige Feldzuordnung, feldspezifischer Prompt, robuste Fehlerbehandlung | Gesamtdiktat mit Feldextraktion (regelbasiert fehleranfällig, LLM auf CPU langsam) – ggf. später |
| E4 | **faster-whisper `large-v3-turbo`, int8, CPU** | Mit echter Stimme deutlich genauer als kleinere Modelle, ~3 s pro Meldung bei 8 Threads (siehe Messung) | Kleinere Whisper-Modelle (mehr Fehler), `large-v3` (nicht genauer, 50 % langsamer), andere Engines (schwächer bei Fachbegriffen) |
| E5 | **Python/FastAPI + SQLite** | Whisper-Ökosystem in Python; SQLite ohne Serverbetrieb, eine Datei, WAL reicht für einen ELW | PostgreSQL (Betriebsaufwand), Node-Backend (Whisper-Anbindung umständlich) |
| E6 | **Kein Docker**, Start über das Startfenster | Office-PC mit Windows; der Server soll genau so lange laufen, wie das Fenster offen ist | Docker Compose; Windows-Dienste (laufen ohne Fenster weiter) |
| E7 | **Caddy** als TLS-Proxy | Eine Datei, lokale CA eingebaut, holt Zertifikate selbst (E17), läuft unter Windows | nginx (Zertifikatsverwaltung manuell), TLS in uvicorn |
| E8 | **Vue 3 ohne UI-Framework** | Kleine Bundles für Handys, keine externen Ressourcen, wenig Abhängigkeiten | React/Komponentenbibliotheken |
| E9 | **Serverzeit maßgeblich**, Handyzeit informativ | Handyuhren weichen ab; eine Zeitquelle für die Dokumentation | Handyzeit als Erfassungszeit |
| E10 | **Audit append-only** statt Überschreiben | Nachvollziehbarkeit: jede Änderung mit alt/neu und Name | Nur „zuletzt geändert“ |
| E11 | **Offline-Puffer nur auf der Melder-Seite, in IndexedDB im Klartext** | Im Funkloch geht sonst eine Meldung verloren. Der Puffer ist klein und kurzlebig (Löschen nach Bestätigung, beim Abmelden, bei anderem Einsatz, nach 48 h), die Bildschirmsperre schützt ihn | Kein Puffer (Meldungen gehen im Funkloch verloren), Puffer verschlüsselt (Schlüssel des Einsatzes, siehe [plan-offline.md](plan-offline.md)) |
| E12 | **Datenbank lokal, Ablage auf der NAS** | SQLite im WAL-Modus braucht ein lokales Laufwerk; die lesbare Einsatzakte gehört auf die NAS | Datenbank auf der NAS |
| E13 | **Ablage ohne Puffer** | Die NAS steht per Kabel neben dem Rechner; bei Ausfall wird ein lokaler Einsatz geöffnet | Erst lokal sichern, dann auf die NAS übertragen |
| E14 | **Zugang per QR-Code je Einsatz und Rolle** | Nichts zu merken oder zu verwalten, Codes verfallen mit dem Einsatz, das ELW gibt sie aus und kann sie ersetzen. Funktioniert ohne Benutzerliste auch mit Kräften anderer Wehren | PIN je Benutzer (bis Phase 4, Benutzerverwaltung nötig), freie Rollenwahl ohne Prüfung (Phase 5) |
| E15 | **lego mit Datei-Zertifikat** statt Caddy-Build mit DNS-Modul. **Ersetzt durch E17.** | Das offizielle Caddy-Release enthält kein deSEC-Modul. Ein eigenes Build mit `xcaddy` bräuchte Go und ließe sich nicht als offizielles Release mit fester Prüfsumme in `WERKZEUGE` halten. lego (Provider `desec`) kommt wie Caddy und uv als offizielles Release mit Prüfsumme ins Paket. Nur lego sieht den deSEC-Token. Preis: Caddy liest Datei-Zertifikate nur beim Start, nach einer Erneuerung startet das Startfenster Caddy neu | Caddy mit DNS-Modul (`xcaddy` oder Download mit Plugin von caddyserver.com), Challenge per `http-01`/`tls-alpn-01` (offener Port, im ELW-WLAN von außen nicht erreichbar) |
| E16 | **Verbindungsart im Startfenster, ELW-Rechner über `localhost`** | Ohne Internet bleibt nur die lokale CA. Damit sie nicht lästig ist: CA im Datenordner statt im Benutzerprofil (sonst je Benutzer, Rechner oder Startart eine neue CA mit gleichem Namen, Firefox meldet dann `SEC_ERROR_BAD_SIGNATURE`), Root per QR-Code auf die Handys, der ELW-Rechner braucht über `localhost` gar keins | Reines HTTP für die Handys (kein Mikrofon, kein Service Worker, Klartext im WLAN), `https://localhost` am ELW-Rechner mit `hosts`-Eintrag |
| E17 | **Caddy mit deSEC-Modul, eigener Build** statt lego (ersetzt E15) | Caddy holt und erneuert das Zertifikat selbst, ohne Neustart, und bedient ohne Internet mit dem vorhandenen weiter. Das spart den Großteil von `starter/zertifikat.py` (lego-Prozess, Zeitgrenzen, Erneuerung, Neustart). Der Build (`deploy/caddy/`, Versionen in `go.mod`/`go.sum`, CI-Job `Caddy-Build`, Dependabot `gomod`) bleibt nachprüfbar. Der Token steht nur in der Umgebung von Caddy, im Caddyfile als `{env.DESEC_TOKEN}` (das Modul ersetzt ihn erst in `Provision`, nicht schon beim Einlesen), und Caddy läuft mit `admin off`. Nur Let's Encrypt als Aussteller | lego (zusätzlicher Prozess, eigener Zeitplan, Neustart nach Erneuerung), Download von caddyserver.com mit Plugin (keine feste Prüfsumme, Version nicht in unserem Repository), Rückfall-Aussteller `tls internal` unter dem deSEC-Namen (ohne Internet lösen die Handys den Namen nicht auf, Warnungen ohne erkennbaren Grund verwirren) |
| E18 | **Schnittstelle zum Vorbau:** Meldi spricht nur HTTP, HTTPS macht ein Vorbau nach der üblichen Reverse-Proxy-Konvention | Wer schon einen Proxy hat (Caddy, nginx, Traefik, NAS), betreibt Meldi ohne unseren. Vertrag: `Host` durchreichen, `X-Forwarded-*` nur von den erlaubten Adressen (`--forwarded-allow-ips`, nie `*`), WebSockets, 12 MB Upload. Öffentliche Adresse und Lauschadresse aus `einstellungen.json` | Eigene TLS-Schicht in uvicorn, ein auf Caddy festgelegter Betrieb |

---

## 11. Risiken und technische Schulden

| Risiko | Auswirkung | Maßnahme |
|---|---|---|
| Fachbegriffe/Dialekt schlecht erkannt | Melder müssen mehr tippen | Echte Aufnahmen sammeln, Vokabular erweitern, ggf. Fine-Tuning |
| ELW-Rechner langsamer als gemessen | Wartezeit > 5 s | Auf Zielhardware messen (≥ 8 Threads); Auslastung der Spracherkennung auf der Statusseite sichtbar |
| Ähnlich klingende Empfänger (Einsatzleitwagen ↔ Einsatzleiter) | Falscher Empfänger übernommen | Melder sieht Ergebnis vor dem Senden; Sprachregelung „ELW“; ggf. höhere Schwelle |
| HTTPS mit Privathandys | Ohne vertrautes Zertifikat kein Mikrofon | Let's Encrypt über deSEC (E17). Schlägt das Holen fehl, Rückfall auf die lokale CA mit roter Meldung im Startfenster |
| Zertifikat oder Name verfällt | Startet der ELW-Rechner lange nicht mit Internet, läuft das Zertifikat ab (Let's Encrypt verkürzt bis 2028 auf 45 Tage), und deSEC löscht den Namen nach sechs Monaten ohne Änderung | Caddy erneuert ab einem Drittel Restlaufzeit selbst, gelbe Hinweise im Startfenster, Warnmail von deSEC an ein gelesenes Funktionspostfach |
| Einsatz ohne Internet | Die Handys lösen den Namen bei deSEC nicht auf | Lokaler DNS-Eintrag im Router, sonst offen (Roadmap) |
| Caddy-Konfiguration und Windows-Skripte noch nicht auf Zielsystem getestet | Inbetriebnahme hakt | Test auf ELW-Rechner (Roadmap) |
| Weitergegebener QR-Code | Wer ein Foto des Codes hat, kommt bis zum Einsatzende hinein; Namen sind nicht geprüft | Kurzanleitung: nicht per Messenger, Ausdrucke vernichten. ELW prüft „Angemeldet“ und ersetzt den Code bei Verdacht |
| Gelöschter Einsatzordner | Audio und Fotos verloren, Texte neu schreibbar | NAS-Rechte, Snapshots, Warnung im Startfenster, Neuaufbau |
