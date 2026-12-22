# Plan: Ein einzelnes Gerät darf den Server nicht lahmlegen

Stand: 22.12.2026 · Heikel: ja (Überlastschutz vor der Anmeldung, `main.py`) · Prüfstufe: whisper

## Ziel

Das Sicherheitsreview hat drei Wege gefunden, auf denen ein einzelnes Gerät den Server blockiert oder den Speicher füllt:

1. `POST /api/speech/transcribe` hält während der ganzen Erkennung eine DB-Verbindung. Der Pool hat 15. Bei 15 wartenden
   Aufnahmen antwortet jede andere Anfrage nach 30 s mit 500.
2. `decode_audio()` dekodiert die ganze Datei, erst danach greift die 90-s-Grenze. 1,3 MB FLAC-Stille (2 h) belegen über 1 GB RAM.
3. Request-Bodies sind unbegrenzt und werden vor der Anmeldeprüfung gelesen. 300 MB an `/api/auth/login` landen ohne
   Anmeldung im RAM, an `/api/uploads/foto` in einer Temp-Datei.

Danach ist jeder dieser Wege begrenzt. Für normale Nutzung ändert sich nichts, und keine Aufnahme geht verloren.

## Kein Ziel

- Obergrenze für vorläufige Uploads je Anmeldung (`ablage.vormerken`): eigener Plan und PR nach diesem.
- Paket 2 des Reviews (`schemas/`, `nachricht.txt`, API-Doku, Origin-Prüfung, Installer): läuft in einer anderen Sitzung.
- Änderungen am Frontend, PR #62, Schutz gegen viele Verbindungen gleichzeitig oder absichtlich langsame Uploads.

## Entscheidungen

- **Body-Grenze mit Bordmitteln:** FastAPI 0.168 (steht im Lock) kennt `max_body_size` an der App und an `include_router`.
  Geprüft: zählt auch ohne `Content-Length`, bricht beim Überschreiten sofort ab, die Grenze am Router gewinnt. Eine eigene
  Middleware entfällt.
- **512 KB für alles außer Uploads:** Die größte zulässige Nachricht hat rund 371 KB (alle Felder voll, jedes Zeichen als
  12 Byte JSON-Escape), das Handy schickt höchstens rund 126 KB.
- **Uploads: größte erlaubte Datei plus 2 MB,** mit den Vorgaben also 12 MB wie in der Proxy-Doku. Aus den Einstellungen
  berechnet, damit ein erhöhtes `MELDI_STT_MAX_UPLOAD_BYTES` weiter wirkt.
- **Der 413-Text der Body-Grenze bleibt englisch** (`Content Too Large`, bei zu großem `Content-Length` als Klartext und ohne
  unsere Header). Die App erreicht diese Grenze nie, die deutschen Meldungen „Aufnahme zu groß“ und „Foto zu groß“ greifen vorher.
- **Höchstens 12 Erkennungen gesamt und 3 je Anmeldung** (Entscheidung des Nutzers). Bei rund 3 s je Aufnahme sind 12 etwa
  36 s, das Handy bricht nach 60 s ab.
- **Abgelehnt wird mit 503, nicht 429:** `RecordButton.vue` behält einen gesprochenen Inhalt bei Status 0, 401 und ab 500. Bei
  429 ginge die Aufnahme verloren. Mit 503 passt auch `useWarteschlange.ts` ohne Änderung.
- **Feste Werte statt neuer Umgebungsvariablen:** Niemand muss sie einstellen.

## Umsetzung

Eigener Worktree `.claude/worktrees/server-ueberlast`, Branch `light/server-ueberlast` von `origin/main`. Volle Regressionsläufe
vorher mit der Sitzung „planner2“ absprechen, falls sie läuft.

1. **`backend/app/stt/audio.py`, `decode_audio`:** neuer Parameter `max_seconds`. Abtastwerte nach dem Resampler mitzählen (auch
   beim Leeren des Puffers) und bei Überschreitung sofort `AudioTooLongError` werfen, bevor der Block gesammelt wird. Ohne
   Angabe wie bisher unbegrenzt, das braucht `tools/stt_bench/run.py`.
2. **`backend/app/stt/engine.py`, `transcribe_sync`:** `self._max_audio_seconds` an `decode_audio` geben. Die vorhandene Prüfung
   bleibt für fertige Abtastwerte.
3. **`backend/app/services/erkennungen.py` (neu):** Zähler `Erkennungen`, siehe Schnittstellen. Läuft nur im Event-Loop,
   braucht also keine Sperre (als Kommentar festhalten). In `create_app` als `app.state.erkennungen` anlegen, neben `fehlversuche`.
4. **`backend/app/api/speech.py`, `transcribe`:** nach der Prüfung auf `stt is None`
   - alles aus der Datenbank in einfache Werte holen: Anmeldungs-ID, Funktion und je Funktion `(id, name, alias_liste)`,
   - dann `db.close()`, mit Kommentar zum Warum. Danach weder `anmeldung` noch ORM-Objekte anfassen,
   - Lesen der Datei und Erkennung in `with erkennungen.belege(anmeldung_id)`, `WarteschlangeVoll` wird 503. Diesen Fall nicht
     vom vorhandenen `except Exception` verschlucken lassen.
5. **`backend/app/main.py`:** `FastAPI(max_body_size=MAX_JSON_BYTES)`, dazu `include_router(..., max_body_size=upload_grenze)` für
   `speech.router` und `uploads.router`. Beide enthalten nur den Upload-Endpunkt.
6. **`backend/pyproject.toml`:** `fastapi>=0.168`, dann `uv lock`. Ältere Versionen nehmen unbekannte Argumente stillschweigend
   an, die Grenze fehlte dann unbemerkt. Im Lock darf sich nur diese Angabe ändern (keine `nvidia-*`-Pakete).
7. **Doku:**
   - `site/doku/eigener-proxy.md`: Uploads bis 12 MB annehmen, Größeres am besten schon im Proxy ablehnen. Meldi lehnt es
     selbst mit 413 ab.
   - `docs/architecture.md`: Fehlercodes (413 auch für zu große Anfragen, 503 auch bei voller Warteschlange) und Ablauf der Erkennung.
   - `CHANGELOG.md` und `docs/funktionen.md`.

## Schnittstellen

```python
# app/stt/audio.py
def decode_audio(audio: bytes, max_seconds: float | None = None) -> np.ndarray: ...
# wirft AudioTooLongError("Aufnahme zu lang (max. 90 s)")

# app/services/erkennungen.py
MAX_GESAMT = 12
MAX_JE_ANMELDUNG = 3
class WarteschlangeVoll(Exception): ...
class Erkennungen:
    def __init__(self, gesamt: int = MAX_GESAMT, je_anmeldung: int = MAX_JE_ANMELDUNG) -> None: ...
    def belege(self, anmeldung_id: int) -> AbstractContextManager[None]: ...  # wirft WarteschlangeVoll

# app/main.py
MAX_JSON_BYTES = 512 * 1024
UPLOAD_RESERVE_BYTES = 2 * 1024 * 1024
upload_grenze = max(settings.stt_max_upload_bytes, settings.max_foto_bytes) + UPLOAD_RESERVE_BYTES
```

| Fall | Antwort |
|---|---|
| Warteschlange voll (gesamt oder je Anmeldung) | `503`, `detail`: `Zu viele Aufnahmen warten auf die Erkennung` |
| Aufnahme länger als erlaubt | `400`, `detail` beginnt mit `Aufnahme zu lang` |
| Body über der Grenze | `413`, auch ohne Anmeldung |

## Akzeptanz

1. Während eine Erkennung hängt (`stt.anhalten()`), ist keine DB-Verbindung ausgeliehen (`get_engine().pool.checkedout() == 0`).
   Nach `freigeben()` kommt 200 mit Text, Vorschlägen (Feld `an`) und `aufnahme_id`.
2. Hat eine Anmeldung 3 Erkennungen offen, bekommt ihre vierte sofort 503. Eine andere Anmeldung kommt durch.
3. Sind insgesamt 12 offen (4 Anmeldungen mit je 3), bekommt eine fünfte Anmeldung 503. `GET /api/auth/me` antwortet weiter mit 200.
4. Plätze werden wieder frei, auch nach Fehlern (unlesbares Audio, Ausnahme in der Erkennung, leere oder zu große Datei).
5. Eine lange Aufnahme (WAV-Stille, 8 kHz, 8 Bit, 20 min, rund 9,6 MB) ergibt `AudioTooLongError`. Der mit `tracemalloc`
   gemessene Höchststand beim Dekodieren bleibt unter 20 MB (ohne Fix über 100 MB).
6. Über die API mit echter `Engine`-Basisklasse (`TestEngine` aus `test_stt_engine.py`): 400, „Aufnahme zu lang“.
7. `decode_audio` ohne `max_seconds` liefert eine 2-min-Aufnahme vollständig.
8. Ohne Anmeldung und ohne `Content-Length`: Der Login mit einem endlosen Body ergibt 413, und es werden höchstens rund 512 KB
   abgenommen. Ebenso beide Upload-Endpunkte, dort höchstens rund 12 MB.
9. Mit zu großem `Content-Length`: 413, ohne dass etwas vom Body gelesen wird.
10. Die größte zulässige Nachricht (alle Felder voll, Emoji als `\uXXXX\uXXXX`) wird mit 201 angenommen.
11. Aufnahme mit 10 MB und Foto-Upload mit 8 MB scheitern nicht an der Body-Grenze. Knapp darüber kommen weiter „Aufnahme zu
    groß“ und „Foto zu groß“.
12. Mit `MELDI_STT_MAX_UPLOAD_BYTES` = 20 MB wird eine Aufnahme mit 15 MB angenommen.
13. Handy bei voller Warteschlange: Ein gesprochener Inhalt bleibt als `[Aufnahme 1]` im Feld, mit „Aufnahme gespeichert“. Sind
    die Plätze wieder frei, bringt „Absenden“ den erkannten Text ins Feld. Beim Empfänger erscheint die Meldung des Servers.

## Tests

### Integration und UI

- `backend/tests/test_ueberlast.py` (neu): 1 bis 4, 6 und 8 bis 12. Für 8 und 9 die App direkt über ASGI mit eigenem `receive`
  aufrufen, das die abgenommenen Bytes zählt: Der TestClient liest den Body vorher ganz ein. Für 1 bis 3 mehrere Anfragen
  gleichzeitig (Threads oder `httpx.AsyncClient` mit `ASGITransport`). Auf den Zustand über `stt.calls` mit Zeitgrenze warten,
  nie per festem `sleep`, und `freigeben()` immer in `finally`.
- `backend/tests/ui/test_sprache.py`: 13, je ein Test für Inhalt und Empfänger. Plätze belegen: `stt.anhalten()`, dann drei
  Anfragen aus Threads mit dem Sitzungs-Cookie der Seite. `waechter.erlaube("status of 503")`.

### Unit

- `backend/tests/test_audio.py`: 5, 7 und die Grenze selbst (genau `max_seconds` geht durch).
- `backend/tests/test_erkennungen.py` (neu): Zählen gesamt und je Anmeldung, Freigabe nach einer Ausnahme, ein abgelehnter
  Versuch belegt keinen Platz.

Kein bestehender Test wird geändert oder entfernt, `conftest.py` bleibt unberührt.

## Funktionskatalog

- „Spracherkennung“: Warten zu viele Aufnahmen auf die Erkennung (12 insgesamt, 3 je Anmeldung), lehnt der ELW weitere ab. Ein
  gesprochener Inhalt bleibt auf dem Handy und wird später erkannt. Alles andere läuft weiter.
- „Spracherkennung“: Zu lange Aufnahmen werden schon beim Einlesen abgebrochen und füllen den Speicher nicht.
- „Rechte und Datenschutz“: Zu große Anfragen lehnt der Server ab, bevor er sie ganz annimmt, auch ohne Anmeldung.

Jeweils mit den Tests, die sie absichern.

## Stolperfallen

- Nicht `db.rollback()` statt `db.close()`: Das lässt alle Attribute verfallen, der nächste Zugriff holt wieder eine Verbindung.
- `app/stt` importiert nichts aus `api`, `services` oder `models`.
- PR #62 und Paket 2 ändern ebenfalls `docs/funktionen.md`, `docs/architecture.md` und die Zeile `FastAPI(...)`. Vor dem PR `main` nachziehen.
- Die Stufe `whisper` braucht das lokale Modell. Fehlt es, `voll` fahren und das im PR nennen.

## Prüfung am Ende

`python tools/regression.py whisper` und `python tools/testschutz.py`, beides grün. Zusätzlich von Hand gegen einen echten
uvicorn mit Wegwerf-Datenordner: 300 MB per `curl` mit `Transfer-Encoding: chunked` an `/api/auth/login` und
`/api/uploads/foto`. Erwartet: 413, und der Speicher des Servers wächst nicht nennenswert.

## Änderungen während der Umsetzung
