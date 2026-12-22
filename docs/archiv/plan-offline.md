# Umsetzungsplan: Offline-Puffer für Melder

> **Überholt in einem Punkt:** Das automatische Nachreichen (Abschnitt 2.3, „Jetzt senden“) gibt es nicht mehr. Der Melder
> öffnet nicht übermittelte Einträge von Hand, prüft den erkannten Text und tippt selbst auf „Absenden“. Als Zeit der
> Meldung gilt `erfasst_at`. Der Rest dieses Plans ist der historische Stand. Aktuell: `docs/architecture.md`, Abschnitt 4.4.

Stand: 17.12.2026 · Für die Umsetzung in einer neuen Session. Vorher `CLAUDE.md` lesen. Dieser Plan ändert die Regel
„Keine sensiblen Daten auf dem Handy“ (Abschnitt 4), alle anderen Regeln gelten unverändert.

Drei Pakete, je ein eigener Branch und Pull Request, in dieser Reihenfolge. Vor jedem Merge
`python tools/regression.py voll`.

| Teil | Inhalt | Nutzen allein |
|---|---|---|
| A | Backend: Zeitangaben, Doppelte über Anmeldungen hinweg, Einsatz-Kennung, Anzeige „nachgereicht“ | gering, Grundlage für B |
| B | Frontend: Puffer in IndexedDB, Warteschlange, Entwürfe, Liste „Nicht übermittelt“ | Daten überleben Funkloch, geschlossenen Tab und Browser-Neustart. Die Seite öffnet sich aber nur mit Verbindung |
| C | Service Worker: Melder-Seite startet ohne Verbindung | Erfassen auch nach Neuladen im Funkloch |

---

## Ziel und Abgrenzung

Ein Melder außerhalb der Reichweite des ELW-WLANs (oder später des Mobilfunks) kann weiter Nachrichten erfassen. Sie
werden auf dem Handy gesammelt und gehen raus, sobald der ELW-Rechner wieder erreichbar ist.

Ein Ausfall des Internets betrifft Meldi nicht: Handys, Server und Spracherkennung laufen im ELW-WLAN. Gemeint sind
Funklöcher am Abschnitt, ein kurzer Ausfall von Router oder Rechner im ELW und später Mobilfunklöcher beim Fernzugriff.

## Entscheidungen

- **Klartext:** Der Puffer liegt unverschlüsselt in IndexedDB. Schutz bieten die Bildschirmsperre des Handys und das
  Löschen (1.7). Verschlüsselung siehe [Nicht Teil dieses Plans](#nicht-teil-dieses-plans).
- **Nur der Browser:** Nichts wird installiert. Der Service Worker ist eine Funktion des Browsers und hält die gebauten
  Dateien der Melder-Seite vor.
- **Spracherkennung bleibt auf dem Server.** Offline wird nur aufgenommen, erkannt wird nach der Rückkehr. Die Web
  Speech API bleibt verboten.
- **Nur die Melder-Seite.** ELW und Beobachter zeigen ohne Verbindung nichts Neues und bekommen keinen Puffer.
- **Nachreichen über die vorhandenen Endpunkte**, gesteuert vom Handy: erst `transcribe` und `uploads/foto`, dann
  `POST /api/messages`. Kein neuer Endpunkt, keine nachträgliche Änderung des Inhalts auf dem Server.
- **lfd. Nr. und `eingang_at` beim Eingang im ELW**, wie bisher. Die Zeit am Handy wird zusätzlich gespeichert und
  angezeigt.
- **Einsatz meist noch offen.** Gehört ein Eintrag zu einem anderen Einsatz, wird er gelöscht.

---

## 1. Verhalten

### 1.1 Mit Verbindung

Wie heute. Zusätzlich speichert das Handy das offene Formular laufend als **Entwurf** im Puffer. Nach dem bestätigten
Absenden wird er gelöscht.

### 1.2 Verbindung weg

- „Verbindung weg“ heißt: Eine Anfrage scheitert ohne Antwort des Servers (`ApiError` mit Status 0) oder läuft in eine
  Zeitüberschreitung. `navigator.onLine` ist unzuverlässig, denn das Handy ist im WLAN, nur der ELW-Rechner antwortet
  nicht. Es dient nur als Auslöser für einen neuen Versuch.
- Oben erscheint eine Leiste „Keine Verbindung zum ELW, Nachrichten werden gesammelt“.
- **Absenden** ohne Verbindung: Die Nachricht wird zum Eintrag **„Wartet auf Versand“**, das Formular ist sofort frei.
  Bestätigung: „Gespeichert, wird gesendet, sobald das ELW erreichbar ist“.
- **Feld „An“:** Die Spracheingabe ist offline gesperrt, weil ohne Erkennung kein Empfänger feststeht und ein falscher
  Empfänger ungeprüft rausginge. Stattdessen Knöpfe mit den Funktionen des Einsatzes (aus dem Puffer, 2.2) oder Tippen.
- **Feld „Inhalt“:** Aufnehmen geht. Die Aufnahme kommt in den Puffer, im Textfeld steht an der Stelle ein Platzhalter
  `[Aufnahme 1]`. Der Melder kann davor und dahinter tippen.
- **Fotos:** Das vorbereitete Foto (`bereiteFotoVor`) kommt in den Puffer statt auf den Server.

### 1.3 Liste „Nicht übermittelt“

Über dem Formular, nur wenn Einträge da sind:

| Zustand | Anzeige | Aktionen |
|---|---|---|
| Entwurf | „Entwurf · 14:32 · an EA Brand · 1 Aufnahme, 2 Fotos“ | Öffnen, Löschen |
| Wartet auf Versand | „Wartet · abgesendet 14:35 · an Einsatzleitung“ | Öffnen (wird wieder Entwurf), Löschen, Jetzt senden |
| Fehler | „Nicht angenommen: <Meldung des Servers>“ | Öffnen, Löschen |

Öffnen lädt den Eintrag ins Formular. Steht dort schon etwas, wird das vorher als Entwurf gesichert. Löschen fragt
nach.

### 1.4 Verbindung zurück

- Neue Versuche: bei `online`, bei `visibilitychange` (sichtbar), beim Start der Seite und sonst alle 15 s per
  `GET /api/health`.
- **Wartet auf Versand** geht der Reihe nach raus, älteste zuerst (2.3). Enthält ein Eintrag Aufnahmen, wird erst
  erkannt, dann gesendet. Der erkannte Text ersetzt den Platzhalter. Der Melder hat ihn nicht gesehen, deshalb geht
  `eingabe.inhalt.geprueft = false` mit.
- **Entwürfe** gehen nie von selbst raus. Ihre Aufnahmen werden erst erkannt, wenn der Melder den Entwurf öffnet. So
  prüft er den Text vor dem Absenden, und die Erkennung im ELW wird nicht von einem Schwung alter Aufnahmen blockiert.
- Ergibt eine Aufnahme keinen Text, wird der Eintrag zum Entwurf mit dem Hinweis „Aufnahme 1 nicht erkannt, bitte
  prüfen“.
- Rückmeldung nach dem Versand: „2 Nachrichten nachgereicht (Nr. 17, 18)“.

### 1.5 Neuladen, geschlossener Tab, Browser-Neustart

- Teil B: Der Puffer bleibt erhalten. Ohne Verbindung zeigt der Browser seine eigene Fehlerseite, erst mit Verbindung
  erscheint die Liste wieder.
- Teil C: Die Seite öffnet auch ohne Verbindung. Ist `GET /api/auth/me` nicht erreichbar, gilt die letzte Anmeldung aus
  dem Puffer: „Offline · EA Brand · Max Muster“. Erfassen und die Liste gehen, Senden erst mit Verbindung.
- Der Zugangscode wird weiter **nie** gespeichert. Läuft die Sitzung während eines Funklochs ab und wurde die Seite neu
  geladen, muss der Melder den QR-Code neu scannen. Der Puffer bleibt dabei erhalten.

### 1.6 Andere Anmeldung oder anderer Einsatz

Jeder Eintrag merkt sich `einsatz_uid` sowie Name und Funktion des Absenders.

- **Gleicher Einsatz, gleicher Name und gleiche Funktion** (etwa nach Ablauf der Sitzung): Die Einträge gehen über die
  neue Anmeldung raus. Doppelte verhindert Teil A.
- **Gleicher Einsatz, andere Person oder Funktion:** Die Einträge werden nicht still unter fremdem Namen gesendet.
  Abfrage: „3 Nachrichten von Max Muster (EA Brand). Als Max Muster neu anmelden, oder löschen?“
- **Anderer Einsatz:** Die Einträge werden gelöscht. Hinweis einmal: „3 nicht übermittelte Nachrichten aus einem
  beendeten Einsatz verworfen“.

### 1.7 Löschen

Ein Eintrag verschwindet aus dem Puffer:

- nach Bestätigung durch den Server (`201`, oder `200` bei schon bekannter Sende-ID),
- durch den Melder (Löschen),
- beim **Abmelden**. Sind Einträge offen, fragt die App: „3 Nachrichten nicht übermittelt. Trotzdem abmelden und
  löschen?“ Danach ist der Puffer ganz leer, auch die gespeicherte Anmeldung,
- bei einem anderen Einsatz (1.6),
- nach **48 h** ohne Änderung, geprüft beim Start der Seite, mit Hinweis.

---

## 2. Frontend (Teil B, außer 2.5)

### 2.1 Neue Dateien

| Datei | Inhalt |
|---|---|
| `frontend/src/melder/puffer.ts` | Einzige Stelle mit Zugriff auf IndexedDB: öffnen, Schema-Version, lesen, schreiben, löschen, Höchstalter |
| `frontend/src/melder/useWarteschlange.ts` | Verbindungszustand, Versand der Reihe nach, Wiederholen |
| `frontend/src/melder/NichtUebermittelt.vue` | Liste aus 1.3 |
| `frontend/src/melder/sw.ts` | Service Worker (Teil C) |

Kein IndexedDB-Paket nötig, ein kleiner Wrapper mit Promises genügt. Für Vitest `fake-indexeddb` als devDependency.

### 2.2 Datenmodell im Puffer

Datenbank `meldi-melder`, Version 1, zwei Object Stores:

`sitzung` (ein Datensatz, für den Start ohne Verbindung und die Knöpfe bei „An“):

```ts
{ name: string; funktion: string; einsatz: string; einsatz_uid: string; funktionen: string[]; aktualisiert_at: string }
```

`eintraege` (Schlüssel `sende_id`):

```ts
{
  sende_id: string;              // bleibt über alle Versuche gleich
  zustand: "entwurf" | "wartet" | "fehler";
  fehler?: string;
  einsatz_uid: string;
  absender: { name: string; funktion: string };
  an: string;
  inhalt: string;                // mit Platzhaltern [Aufnahme n]
  eingabe: { an?: FeldEingabe; inhalt?: FeldEingabe };
  aufnahmen: { nr: number; feld: Feld; blob: Blob; spur: string; aufnahme_id?: string; text?: string }[];
  fotos: { blob: Blob; gps?: { lat: number; lon: number }; aufgenommenAt?: string; foto_id?: string }[];
  erfasst_at: string;            // Handy-Uhr, Beginn der Erfassung
  abgesendet_at?: string;        // Handy-Uhr, Tipp auf Absenden
  aktualisiert_at: string;
}
```

- `aufnahme_id` und `foto_id` merken sich, was schon auf dem Server liegt. Ein abgebrochener Versand fängt nicht von
  vorn an. Vorläufige Uploads verfallen auf dem Server allerdings beim Abmelden und beim Serverstart. Meldet
  `POST /api/messages` `fehlende_anhaenge`, ist die Nachricht trotzdem angekommen, und die Bestätigung zeigt den Hinweis
  wie heute.
- Schreiben: das Formular mit 500 ms Verzögerung nach jeder Änderung und sofort bei `pagehide`. Blobs sofort, wenn die
  Aufnahme bzw. das Foto fertig ist.
- `navigator.storage.persist()` beim ersten Eintrag anfragen, damit der Browser den Puffer bei Platzmangel nicht
  räumt. Ein Nein ändert nichts am Ablauf.

### 2.3 Versand (`useWarteschlange.ts`)

- Nur ein Versand gleichzeitig, über alle Tabs hinweg per `navigator.locks.request("meldi-versand", …)`. Ein doppelter
  Versand wäre dank Sende-ID harmlos, kostet aber Erkennungszeit.
- Je Eintrag „wartet“, ältester zuerst:
  1. Aufnahmen ohne `aufnahme_id`: `api.transcribe(blob, feld, spur)`, Text und `aufnahme_id` im Eintrag speichern.
  2. Fotos ohne `foto_id`: `api.ladeFotoHoch(...)`, `foto_id` speichern.
  3. Platzhalter durch die Texte ersetzen. Fehlt ein Platzhalter, weil der Melder ihn gelöscht hat, den Text anhängen.
  4. `api.sende(...)` mit `abgesendet_at`, `uhr_handy = jetzt` und `geprueft: false` bei erkannten Feldern.
  5. Bei Erfolg löschen. Bei `4xx` außer 401: Zustand „fehler“ mit der Meldung des Servers, nicht wiederholen. Bei 401:
     anhalten, die Anmeldung läuft wie heute über `beiAbgelaufenerSitzung`. Bei Status 0 oder Zeitüberschreitung:
     anhalten, später neu versuchen.
- Zeitüberschreitung im `api.ts`-Client per `AbortController`, Vorschlag 20 s für JSON und 60 s für Uploads und
  Erkennung. Heute wartet `fetch` im schlechten WLAN beliebig lange.

### 2.4 Änderungen an vorhandenen Dateien

- `melder/MessageForm.vue`: Entwurf laufend speichern, offline Absenden in den Puffer, Öffnen eines Eintrags,
  Knöpfe für „An“ offline. `sendeId` kommt aus dem Eintrag.
- `shared/RecordButton.vue`: neue Eigenschaft `offline`. Dann wird nicht erkannt, sondern `aufgenommen(blob, spur)`
  gemeldet. Der Knopf für „An“ ist offline deaktiviert, mit Hinweis.
- `melder/App.vue`: Start mit Puffer (1.5, 1.6), Leiste „Keine Verbindung“, Rückfrage beim Abmelden. Die Liste der
  Funktionen beim Start und nach der Anmeldung laden und in `sitzung` schreiben.
- `shared/api.ts`: Zeitüberschreitung, neue Felder in `NachrichtCreate` und `Me`.

### 2.5 Service Worker (Teil C)

- Registriert nur in `melder/main.ts`, Datei `/melder/sw.js`, Gültigkeitsbereich `/melder/`. Die CSP braucht keine
  Änderung, `default-src 'self'` deckt Worker vom eigenen Host ab.
- Build: `sw.ts` als eigener Einstieg in `vite.config.ts` mit festem Namen `melder/sw.js` (ohne Hash). Ein kleines
  Vite-Plugin schreibt beim Build die Liste der Dateien der Melder-Seite (HTML, JS, CSS, Icons) samt Build-Hash in den
  Worker.
- `install`: alle Dateien der Liste in den Cache `meldi-melder-<hash>`. `activate`: ältere Caches löschen. Kein
  `skipWaiting`: Eine offene Seite läuft mit ihrer Version weiter, die neue gilt ab dem nächsten Laden.
- `fetch`:
  - Navigation auf `/melder/`: erst Netz mit 3 s Zeitlimit, sonst Cache. So kommt ein Update an, sobald der Rechner
    erreichbar ist.
  - Dateien aus der Liste: Cache zuerst.
  - **Alles andere wird nicht beantwortet** (kein `respondWith`), insbesondere `/api/` und der WebSocket.
- Gilt die Seite nach einem Update als neu, die Datenbank im Puffer aber als älter, führt `puffer.ts` das Upgrade aus
  (`onupgradeneeded`). Eintragsformat nur abwärtskompatibel erweitern.

---

## 3. Backend (Teil A, Migration `0007`)

### 3.1 Datenmodell

- `einsatz.uid`: `String(32)`, zufällig (`secrets.token_hex(16)`), nicht geheim. Die Migration füllt vorhandene Zeilen,
  neue Einsätze bekommen ihn beim Anlegen. Grund: `einsatz.id` ist in jeder Einsatz-Datenbank 1 und taugt nicht zur
  Unterscheidung.
- `nachricht.abgesendet_at`: `UTCDateTime`, nullable. Handy-Uhr beim Tipp auf Absenden.
- `nachricht.uhr_abweichung_s`: `int`, nullable. `eingang_at − uhr_handy` in Sekunden. Damit lassen sich `erfasst_at`
  und `abgesendet_at` auf die Serverzeit umrechnen. Die gespeicherten Handy-Zeiten bleiben unverändert.
- Eindeutigkeit der Sende-ID: `uq_nachricht_sende_id` von `(anmeldung_id, sende_id)` auf
  `(einsatz_id, von_user_id, sende_id)` umstellen. Sonst käme eine Nachricht nach Ablauf der Sitzung doppelt an: erster
  Versuch angekommen, Antwort verloren, zweiter Versuch über die neue Anmeldung. `von_user_id` statt nur `einsatz_id`,
  damit eine Sende-ID nie die Nachricht einer anderen Person zurückgibt.
- `batch_alter_table` auf `nachricht`: Fremdschlüssel von `anhang` und `audit_event` beachten. `test_migrations.py`
  prüft Upgrade und Downgrade mit Daten, `test_audit_ist_append_only` die Trigger.

### 3.2 Schemas und API

- `NachrichtCreate`: neu `abgesendet_at: AwareDatetime | None` und `uhr_handy: AwareDatetime | None`. Ist
  `abgesendet_at` später als `uhr_handy`, antwortet der Server mit `422`.
- `FeldEingabe`: neu `geprueft: bool | None = None`. Nur `False` wird gesetzt, und zwar vom Handy bei Text, den der
  Melder vor dem Versand nicht gesehen hat.
- `NachrichtOut`: neu `abgesendet_at`, `uhr_abweichung_s` und berechnet `nachgereicht: bool` (korrigiertes
  `abgesendet_at` mehr als 60 s vor `eingang_at`).
- `MeOut`: neu `einsatz_uid`.
- `_per_sende_id` in `message_service.py` sucht nach `(einsatz_id, von_user_id, sende_id)`.
- Einsatzablage: `nachricht.txt` und `nachricht.json` zeigen „Abgesendet am Handy“, die Abweichung der Uhr und
  „nachgereicht“ bzw. „Text vom Melder nicht geprüft“ (`ablage.nachricht_text`, `schreibe_nachricht`).

### 3.3 Anzeige im ELW und beim Beobachter

- `Eingang.vue` und `Lage.vue`: Kennzeichen „nachgereicht“ an der Zeile bzw. Karte.
- `NachrichtDetail.vue`: „Abgesendet 14:32 (Handy, ohne Verbindung) · Eingang 14:51“ und bei `geprueft === false`
  „Text automatisch erkannt, vom Melder nicht geprüft“, neben der Aufnahme.
- Die Liste bleibt nach lfd. Nr. sortiert. Eine nachgereichte Nachricht steht oben als neueste, mit dem Kennzeichen.

---

## 4. Regeln und Dokumentation anpassen (mit Teil B)

`CLAUDE.md`, Regel „Keine sensiblen Daten auf dem Handy“ ersetzen durch:

> **Daten auf dem Handy nur im Offline-Puffer der Melder-Seite:** Nicht übermittelte Nachrichten (Text, Aufnahmen,
> Fotos) und die eigene Anmeldung (Name, Funktion, Funktionsliste) dürfen im Klartext in IndexedDB liegen, nur über
> `melder/puffer.ts`. Gelöscht wird nach Bestätigung durch den Server, beim Abmelden, bei anderem Einsatz und nach
> 48 h. Sonst nichts in localStorage, sessionStorage, IndexedDB oder Caches. Der Service Worker (`melder/sw.ts`) hält
> nur gebaute Dateien vor, nie `/api`. API-Antworten bleiben `Cache-Control: no-store`. Zugangscodes nie in den Puffer.

Außerdem:

- `CLAUDE.md`, Struktur: `melder/puffer.ts`, `melder/useWarteschlange.ts`, `melder/sw.ts`.
- `docs/architecture.md`: Abschnitt 1 (Zeile „keine Daten auf dem Gerät speichern“), 3.3 (neue Dateien), neuer
  Abschnitt 4.4 „Erfassen ohne Verbindung“ mit dem Ablauf aus 2.3, Abschnitt 5 (neue Felder).
- `docs/betrieb.md`: Hinweis für die Kurzanleitung. Seite einmal im ELW-WLAN öffnen, nicht im privaten Tab, Einträge vor
  dem Abmelden senden.
- `ROADMAP.md`: Zeile „Offline-Puffer“ unter Ideen entfernen. Unter „Bedingungen für den ersten echten Einsatz“ den
  Puffer in die Datenschutz-Dokumentation aufnehmen. Handtests aus Abschnitt 7 unter „Test auf echter Hardware“.

---

## 5. Tests

### Backend (Teil A)

- `test_api.py`:
  - Nachricht mit `abgesendet_at` und `uhr_handy` ergibt `uhr_abweichung_s` und `nachgereicht`.
  - `abgesendet_at` nach `uhr_handy` ergibt `422`.
  - Dieselbe Sende-ID über eine **neue Anmeldung derselben Person** gibt `200` mit der vorhandenen Nachricht.
  - Dieselbe Sende-ID von einer **anderen Person** legt eine eigene Nachricht an.
  - `geprueft: false` landet in `eingabe`.
  - `GET /api/auth/me` liefert `einsatz_uid`.
- `test_migrations.py`: `0007` hoch und runter mit vorhandenen Nachrichten. Danach gilt die neue Eindeutigkeit.
- `test_ablage.py` (oder wo `nachricht_text` getestet wird): Zeilen für „nachgereicht“ und „nicht geprüft“.
- `MATRIX` in `test_rechte.py`: Es gibt keine neuen Endpunkte, also keine Änderung.

### Frontend, Vitest (Teil B und C)

- `puffer.test.ts` mit `fake-indexeddb`: speichern, lesen, löschen, Höchstalter, Upgrade der Version.
- `useWarteschlange.test.ts`:
  - Reihenfolge, Abbruch bei Status 0, Fortsetzen ohne erneuten Upload, Zustand „fehler“ bei 4xx.
  - Platzhalter ersetzen bzw. anhängen, leere Erkennung wird zum Entwurf.
- `MessageForm.test.ts`: Absenden offline erzeugt „wartet“ und gibt das Formular frei, „An“ offline nur per Knopf.

### UI-Tests mit Playwright (`backend/tests/ui/`)

Verbindung weg: `context.route("**/api/**", lambda r: r.abort())` für „ELW nicht erreichbar“, `context.set_offline(True)`
für Teil C. Früh prüfen, ob beides auch Anfragen des Service Workers trifft (Chromium und WebKit). Sonst den Live-Server
anhalten und neu starten.

- `test_offline.py`:
  - Zwei Nachrichten ohne Verbindung absenden, Verbindung zurück, beide im ELW mit „nachgereicht“, Puffer leer.
  - Inhalt per Aufnahme ohne Verbindung: Platzhalter, nach der Rückkehr erkannt (FakeSTT), im ELW „nicht geprüft“.
  - Entwurf mit Foto, Seite neu laden (Teil B mit Verbindung), Entwurf öffnen, absenden.
  - Ablauf der Sitzung während des Funklochs, Neuanmeldung mit demselben Namen, keine Doppelten.
  - Abmelden mit offenen Einträgen: Rückfrage, danach ist IndexedDB leer.
  - Anderer Einsatz: Einträge werden verworfen, mit Hinweis.
  - Teil C: Neuladen ohne Verbindung öffnet die Seite mit „Offline · Funktion · Name“.
- **Wächter** (`tests/ui/conftest.py`, `SPEICHER_JS`): statt „gar nichts gespeichert“ künftig:
  - localStorage und sessionStorage leer.
  - IndexedDB höchstens `meldi-melder`, und nur auf `/melder/`. `eintraege` am Testende leer, außer der Test ruft
    `waechter.erwarte_puffer()` auf.
  - Caches nur `meldi-melder-*`, und jede Adresse darin aus der Build-Liste. Nie `/api/`.
  - Service Worker nur mit Gültigkeitsbereich `/melder/`.
  - ELW- und Beobachter-Seiten weiterhin ganz ohne Speicher.

### Regeltests (`test_regeln.py`)

- `test_verbotene_browser_apis_nicht_im_quellcode`: `indexedDB` nur in `melder/puffer.ts` erlaubt, `serviceWorker` nur
  in `melder/main.ts` und `melder/sw.ts`. Alle übrigen Dateien weiter ohne. `localStorage`, `sessionStorage` und
  `SpeechRecognition` bleiben ganz verboten.
- Neu: Der gebaute `melder/sw.js` enthält keine Antwort auf Pfade unter `/api/`. Geprüft über den UI-Test aus dem Wächter
  und zusätzlich als einfache Prüfung der Quelle: `respondWith` nur hinter dem Abgleich mit der Build-Liste bzw. der
  Navigation.
- Neu: `puffer.ts` enthält keine Referenz auf `zugang` (kein Code im Puffer).

---

## 6. Fertig, wenn

- Ein Melder im Funkloch Nachrichten mit Text, Aufnahme und Foto erfassen kann, sie nach der Rückkehr ohne Zutun im ELW
  ankommen, mit „nachgereicht“ und gegebenenfalls „nicht geprüft“.
- Entwürfe Neuladen und Browser-Neustart überstehen und sich öffnen, bearbeiten und löschen lassen.
- Teil C: Die Melder-Seite öffnet ohne Verbindung, wenn sie vorher einmal geladen war.
- Nach Abmelden, anderem Einsatz und 48 h nichts mehr im Puffer liegt.
- Keine Nachricht doppelt ankommt, auch nicht über eine neue Anmeldung.
- `python tools/regression.py voll` grün ist, auf Linux und Windows.

## 7. Handtests auf echter Hardware

- Android (Chrome) und iPhone (Safari): Registriert sich der Service Worker mit der lokalen CA? Er braucht ein als
  vertrauenswürdig installiertes Root-Zertifikat.
- Funkloch nachstellen (WLAN am Handy aus, bzw. Reichweite verlassen): Bleibt Android im WLAN ohne Internet, oder
  wechselt es auf Mobilfunk und meldet „keine Verbindung“?
- Android beendet den Tab im Hintergrund: Entwurf und Warteschlange danach vollständig?
- iPhone: Blobs in IndexedDB (Aufnahmen, Fotos) nach Neustart von Safari vorhanden?
- Speicherbedarf mit 10 Einträgen à 5 Fotos.
- Nach dem Update von Meldi: lädt das Handy die neue Version, sobald der Rechner erreichbar ist?

---

## Nicht Teil dieses Plans

- **Verschlüsselung des Puffers.** Vorgemerkte Variante, falls die/der Datenschutzbeauftragte sie fordert: Jeder Eintrag
  bekommt einen zufälligen Schlüssel, gespeichert nur verpackt mit dem öffentlichen Schlüssel des Einsatzes. Im
  Arbeitsspeicher bleibt er entpackt, bis die Seite neu lädt. Danach sind Inhalte gesperrt, Liste und Löschen gehen
  weiter. Mit Verbindung packt der Server die Schlüssel wieder aus, und der Melder kann weiterarbeiten.
- **Eigener Endpunkt zum Nachreichen** (Nachricht und Dateien in einem Request, atomar). Erst, wenn verfallene
  vorläufige Uploads in der Praxis stören.
- **Background Sync**: Versand bei geschlossener Seite. Nur Android, iOS kann es nicht.
- Offline für ELW und Beobachter.
- Erkennung auf dem Handy.
