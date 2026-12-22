# Umsetzungsplan: Statusseite „Technik“ in der ELW-Ansicht

> **Umgesetzt** (Knopf „Technik“ in der ELW-Ansicht), der Plan bleibt als Verlauf. Meldi hat seit `plan-nur-http.md` weder Caddy noch Zertifikat im Startfenster. Die Angaben dazu unten sind überholt.

Stand: 17.12.2026 · Für die Umsetzung in einer neuen Session. Vorher `CLAUDE.md` lesen. Alle Regeln gelten unverändert.

Ein Paket, ein Branch, ein Pull Request. Vor dem Merge `python tools/regression.py voll`.

---

## Ziel und Abgrenzung

Das ELW-Personal sieht im Einsatz auf einen Blick, ob die Technik trägt: Spracherkennung, Einsatzablage auf der NAS,
Speicherplatz, Live-Verbindungen. Probleme fallen auf, **bevor** ein Melder „Absenden fehlgeschlagen“ meldet.

Heute zeigt nur das Startfenster etwas an (Server, Modell, Caddy, Zertifikat, Einsatzordner). Es liegt im Einsatz meist
hinter dem Browser. Gearbeitet wird in der ELW-Ansicht, also gehört die Anzeige dorthin.

## Entscheidungen

- **Ort: ELW-Ansicht**, Knopf „Technik“ in der Kopfzeile neben „Zugang“ und „Angemeldet“, öffnet ein Panel wie diese.
  Der Knopf trägt einen Punkt in der schlechtesten Stufe (grün, gelb, rot), damit ein Problem auch bei geschlossenem
  Panel auffällt. Bei Rot zusätzlich eine Leiste unter der Kopfzeile mit dem Text der Meldung.
- **Nur ELW.** Neuer Endpunkt `GET /api/technik` mit `ElwAnmeldung`. Melder und Beobachter sehen nichts davon, denn er
  zeigt Pfade und Interna des Rechners. `/api/health` bleibt ohne Anmeldung und so knapp wie heute.
- **Name „Technik“, nicht „Status“:** „Status“ ist in Meldi der Bearbeitungsstand einer Nachricht (`neu`, `erledigt`).
- **Der Server bewertet.** Schwellen und Stufen stehen in `services/technik.py` und werden mit pytest geprüft. Das
  Frontend zeigt nur an und formatiert Zahlen.
- **Abfragen statt Push:** Die ELW-Ansicht fragt alle 15 s ab, wie „Angemeldet“. Kein neues Ereignis im Live-Kanal.
- **Knopf „Jetzt prüfen“** im Panel: fragt sofort ab und erzwingt eine neue Prüfung der Ablage (`?frisch=1`). Nützt dem
  ELW nach dem Beheben eines Fehlers und erspart dem UI-Test jedes Warten auf den Takt.
- **Startfenster bleibt**, wie es ist, für das, was nur es weiß (Caddy, Zertifikat, Absturz des Servers). Einzige
  Ergänzung dort: ein fehlgeschlagenes Laden des Modells (2.4).
- **Hängende NAS blockiert nichts.** Die Prüfung der Ablage läuft in einem Thread, höchstens eine gleichzeitig, das
  Ergebnis wird zwischengespeichert (2.2).

---

## 1. Anzeige

Panel „Technik“, eine Zeile je Bereich mit Ampel, Wert und ggf. Hinweis:

| Bereich | Angezeigt | Gelb | Rot |
|---|---|---|---|
| Spracherkennung | Modell, „bereit“ bzw. „lädt“, Warteschlange, mittlere Antwortzeit der letzten 10 Erkennungen (Warten + Rechnen) | lädt noch; Warteschlange ≥ 3; Antwortzeit > 10 s | Modell konnte nicht geladen werden; deaktiviert (`MELDI_STT_ENABLED=false`) |
| Einsatzablage (NAS) | Pfad, beschreibbar ja/nein, freier Platz, letzter Fehler beim Absenden mit Uhrzeit | frei < 5 GB | nicht beschreibbar; antwortet seit > 5 s nicht; frei < 1 GB; letzter Schreibvorgang fehlgeschlagen |
| Rechner (lokal) | Datenordner, freier Platz, Größe der Einsatz-Datenbank | frei < 5 GB | frei < 1 GB |
| Verbindungen | Anzahl offener Live-Verbindungen | – | – |
| Server | Version (`VERSION`, sonst „Entwicklungsstand“), läuft seit, Serverzeit | – | – |

- Unten „Stand: hh:mm:ss“ und der Knopf „Jetzt prüfen“. Antwortet der Server nicht, zeigt das Panel „Keine Antwort vom Server“ und behält die letzten
  Werte ausgegraut. Der Punkt am Knopf wird grau.
- Hinweistexte sagen, was zu tun ist, z.B. „NAS prüfen: Kabel, Strom, Laufwerk verbunden?“ oder „Platz schaffen:
  alte Einsätze von der NAS verschieben“.
- Die Schwellen sind Startwerte (Messung: ~3 s je Erkennung auf 8 Threads,
  [spracherkennung-messung.md](../spracherkennung-messung.md)). Nach dem Praxistest anpassen.

---

## 2. Backend

### 2.1 Endpunkt und Schema

`backend/app/api/technik.py`, Router mit Prefix `/api`, in `create_app` einhängen:

```python
@router.get("/technik", response_model=TechnikOut)
async def technik(request: Request, _: ElwAnmeldung, frisch: bool = False) -> TechnikOut: ...
```

`frisch=1` verwirft das zwischengespeicherte Ergebnis der Ablage-Prüfung und startet eine neue, sofern keine läuft. Der
Query-Parameter ist unkritisch, er trägt keine Daten.

`backend/app/schemas/technik.py`:

```python
class Stufe(StrEnum):      # Reihenfolge = Schwere
    OK = "ok"
    WARNUNG = "warnung"
    FEHLER = "fehler"

class Meldung(BaseModel):
    bereich: Literal["spracherkennung", "ablage", "lokal"]
    stufe: Stufe
    text: str              # z.B. "Einsatzablage nicht beschreibbar. NAS prüfen: …"

class TechnikOut(BaseModel):
    stand: AwareDatetime   # Serverzeit
    stufe: Stufe           # schlechteste aller Meldungen, sonst OK
    meldungen: list[Meldung]
    spracherkennung: SpracherkennungOut   # aktiv, bereit, ladefehler, modell, warteschlange, antwortzeit_s | None, anzahl_gemessen
    ablage: AblageOut                     # pfad, beschreibbar | None, haengt_seit_s | None, frei_bytes | None, gesamt_bytes | None,
                                          # letzter_fehler_at | None, letzter_erfolg_at | None
    lokal: LokalOut                       # pfad, frei_bytes, gesamt_bytes, datenbank_bytes
    verbindungen: int
    version: str | None
    laeuft_seit: AwareDatetime
```

`/api/speech/status` wird damit überflüssig (kein Aufrufer im Frontend). Entfernen, samt Eintrag in `MATRIX` und
`SttStatus`.

### 2.2 `backend/app/services/technik.py`

Hält den Laufzeitzustand, liegt als `app.state.technik` (angelegt in `create_app`). Kennt FastAPI nicht.

- **Spracherkennung:** Ringpuffer der letzten 10 `(queue_seconds + processing_seconds)`. `merke_erkennung(transcript)`
  wird in `api/speech.py` nach jeder erfolgreichen Erkennung aufgerufen. `stt` selbst bleibt unverändert und importiert
  nichts aus `services` (Abhängigkeitsrichtung).
- **Ladefehler:** `_load_stt` in `main.py` setzt bei einer Ausnahme `app.state.technik.stt_ladefehler = True`.
- **Ablage, Schreibvorgänge:** `merke_ablage_erfolg()` nach erfolgreichem Absenden bzw. Statuswechsel,
  `merke_ablage_fehler(exc)` in `_ablage_fehler` (`api/messages.py`). Rot, solange der letzte Fehler jünger ist als der
  letzte Erfolg. Gespeichert wird nur Zeitpunkt und Fehlerklasse, keine Inhalte.
- **Ablage, Prüfung:** eigene Klasse `AblagePruefung`, testbar ohne NAS und ohne echtes Warten (Skizze unten).
  `pruefe()` führt `ablage.pruefe_schreibbar()` und `shutil.disk_usage(ablage.wurzel())` aus. Aufruf über das Modul
  (`ablage.pruefe_schreibbar()`, kein `from … import`), damit Tests es per `monkeypatch` ersetzen können.
  - Höchstens eine Prüfung gleichzeitig, Ergebnis 10 s gültig.
  - Der Endpunkt startet bei Bedarf eine neue Prüfung und wartet höchstens 2 s darauf, sonst liefert er das letzte
    Ergebnis. Läuft eine Prüfung länger als 5 s, ist das Rot („NAS antwortet nicht“) mit `haengt_seit_s`.
  - Ein hängender Thread wird nicht abgebrochen (geht nicht), aber es kommt kein zweiter dazu. Gleiches Muster wie
    `_kennung_laeuft` im Startfenster.
  - `disk_usage` funktioniert unter Windows auch mit UNC-Pfaden und verbundenen Laufwerken (Handtest, Abschnitt 6).

  ```python
  @dataclass
  class AblageErgebnis:
      beschreibbar: bool
      frei_bytes: int | None
      gesamt_bytes: int | None
      fehler: str | None          # nur die Fehlerklasse, z.B. "PermissionError"
      zeitpunkt: float            # Wert von jetzt() beim Ende der Prüfung

  class AblagePruefung:
      def __init__(self, pruefe: Callable[[], AblageErgebnis], jetzt: Callable[[], float] = time.monotonic,
                   gueltig_s: float = 10, warte_s: float = 2, haengt_ab_s: float = 5) -> None: ...

      async def stand(self, frisch: bool = False) -> tuple[AblageErgebnis | None, float | None]:
          """Letztes Ergebnis und ggf. seit wann die laufende Prüfung hängt (nur ab haengt_ab_s, sonst None)."""
          # 1. Läuft keine Prüfung und ist das Ergebnis fehlend, älter als gueltig_s oder frisch=True:
          #    self._laeuft = asyncio.ensure_future(asyncio.to_thread(self._pruefe)); self._gestartet = jetzt()
          # 2. Läuft eine: await asyncio.wait({self._laeuft}, timeout=warte_s), nie wait_for (das bricht ab)
          # 3. Ist sie fertig: Ergebnis übernehmen (Ausnahme in pruefe → beschreibbar=False), _laeuft = None
          # 4. Sonst: hängt = jetzt() - _gestartet, wenn ≥ haengt_ab_s
  ```

  Die Klasse lebt so lange wie die App (`app.state.technik`). Tests setzen `warte_s=0.05` und eine eigene Uhr
  (`jetzt=lambda: uhr[0]`), die sie per Hand vorstellen. Eine hängende Prüfung ist ein `pruefe`, das auf ein
  `threading.Event` wartet. Der Test gibt es am Ende frei, damit kein Thread übrig bleibt.
  Kein pytest-asyncio und kein anyio-Plugin im Projekt: Jeder Test ist eine `async def`-Hilfsfunktion, die einmal per
  `asyncio.run(...)` läuft. Alle Aufrufe von `stand()` eines Objekts gehören in dieselbe Event-Loop, weil die laufende
  Prüfung ein Future dieser Loop ist.
- **Lokal:** `shutil.disk_usage(settings.lokal_dir)` und die Größe der Datenbankdatei samt `-wal`. Lokal, also ohne
  Thread-Schutz.
- **Verbindungen:** `Notifier.anzahl` (neue Property, `len(self._clients)`).
- **Bewertung:** reine Funktion `bewerte(...) -> list[Meldung]` mit den Schwellen als Konstanten am Modulanfang. So
  lassen sich alle Stufen ohne Dateisystem testen.

### 2.3 Datenschutz

- Keine Zugangscodes, Namen oder Nachrichteninhalte im Ergebnis. Fehlertexte nur als Klasse und Pfad, nicht als
  vollständige Ausnahme mit Inhalt.
- Antwort wie alle API-Antworten `Cache-Control: no-store`.
- Die Schreibprobe nutzt das vorhandene `.schreibtest_*` und löscht es sofort. Alle 10 s eine leere Datei auf der NAS
  ist unkritisch.

### 2.4 Startfenster

`/api/health` bekommt zusätzlich `stt_fehler: bool`. Das Startfenster zeigt dann „Modell konnte nicht geladen werden,
Log: …“ statt endlos „Modell lädt…“. Keine weiteren Angaben in `/api/health`, es bleibt ohne Anmeldung.

---

## 3. Frontend

- **`frontend/src/elw/Technik.vue`:** Panel nach dem Muster von `Anmeldungen.vue` (Karte, Kopf mit „Schließen“,
  Tabelle). Zahlen mit `fmtBytes` (neu in `shared/format.ts`, „4,2 GB“) und `fmtZeit`.
- **`frontend/src/elw/useTechnik.ts`:** fragt alle 15 s `api.technik()` ab, solange die ELW-Ansicht offen ist,
  unabhängig vom Panel (für den Punkt am Knopf). Liefert `daten`, `stufe` (inkl. `"unbekannt"` ohne Antwort) und
  `fehler`. Testbar mit Vitest wie `useWarteschlange`.
- **`Eingang.vue`:** Knopf „Technik“ mit Punkt, schließt wie die anderen Panels die übrigen. Bei Stufe `fehler` eine
  rote Leiste unter der Kopfzeile mit den Texten der roten Meldungen und „Details“ (öffnet das Panel).
- **`shared/api.ts`:** `technik()`, Typen in `shared/types.ts`.
- Farben nur über die vorhandenen CSS-Variablen in `shared/style.css` (Ampel wie `.verbindung` und `.fehler`).
  Touch-Ziele ≥ 44 px.
- Eine abgelaufene Sitzung (401) behandelt wie überall `api.ts`. Ein 403 kann nicht vorkommen, weil nur die
  ELW-Ansicht abfragt.

---

## 4. Dokumentation

- `docs/architecture.md`: Endpunkt in die API-Tabelle, `services/technik.py` in die Modulübersicht, `/api/speech/status`
  streichen.
- `docs/betrieb.md`: kurzer Abschnitt „Technik im Blick“: was die Ampel bedeutet, was bei Gelb und Rot zu tun ist.
  Verweis darauf unter „NAS ausgefallen“.
- `ROADMAP.md`: Punkt „Statusseite bzw. Health-Check“ streichen. Unter „Test auf echter Hardware“ die Handtests aus
  Abschnitt 6 aufnehmen.
- `CLAUDE.md`: Unter „Struktur“ `elw/Technik.vue` bzw. `services/technik.py` nur, falls die Liste dort sonst irreführt.

---

## 5. Tests

### Backend (`backend/tests/`)

- `test_rechte.py`: `("GET", "/api/technik"): {"elw"}` in `MATRIX`, `/api/speech/status` entfernen.
- `test_api.py`: Antwort für ELW vollständig, mit `FakeSTT` „bereit“, ohne STT `aktiv: false` und Rot.
- `test_technik.py` (neu):
  - `bewerte()` für jede Schwelle: Warteschlange 2/3, Antwortzeit 10/11 s, frei 5 GB/1 GB, lokal wie NAS
  - Ablage: Fehler nach Erfolg ist Rot, Erfolg nach Fehler wieder grün
  - `AblagePruefung` direkt, mit eigener Uhr und `warte_s=0.05`, nie mit echtem Warten oder `sleep`:
    - Ergebnis innerhalb von `gueltig_s` aus dem Zwischenspeicher (`pruefe` nur einmal aufgerufen), danach neu
    - `frisch=True` prüft sofort neu
    - `pruefe` hängt (`threading.Event`): `stand()` kehrt zurück, `haengt` ist `None` bis Uhr + 5 s, dann gesetzt;
      weitere Aufrufe starten keine zweite Prüfung (Zähler in `pruefe`); nach `event.set()` wieder normal
    - `pruefe` wirft `OSError`: `beschreibbar=False`, `fehler` ist die Klasse
  - Ablage nicht beschreibbar (Wurzel ist eine Datei bzw. fehlt): Rot
  - Ringpuffer: nach 12 Erkennungen zählen nur die letzten 10
  - Ladefehler des Modells: Rot, `/api/health` liefert `stt_fehler: true`
  - Die Antwort enthält keinen Zugangscode und keinen Nachrichteninhalt (eine Nachricht anlegen, JSON durchsuchen)

### Frontend (Vitest)

- `useTechnik`: Abfrage im Takt, `"unbekannt"` bei Netzfehler, letzte Daten bleiben erhalten, Timer endet beim Unmount
- `fmtBytes`: Grenzen (Byte, MB, GB), deutsches Komma

### UI-Test (`backend/tests/ui/test_technik.py`)

- ELW öffnet „Technik“, sieht Spracherkennung „bereit“ und die Ablage beschreibbar, Punkt grün
- Ablage nicht beschreibbar: `monkeypatch.setattr(ablage, "pruefe_schreibbar", kaputt)` mit `kaputt` wirft
  `PermissionError` (der Server läuft im selben Prozess, Vorbild `test_nas_fehler_text_bleibt_und_erneutes_senden_klappt`
  in `test_melden.py`). Dann „Jetzt prüfen“: roter Punkt und rote Leiste. Panel schließen, „Details“ in der Leiste öffnet
  es wieder. `monkeypatch.undo()`, „Jetzt prüfen“: wieder grün. Gewartet wird nur über `expect(...)`, nie auf den
  15-s-Takt
- Der Fehler-Text erscheint nicht als Konsolenfehler (`waechter` ohne `erlaube`), denn `/api/technik` antwortet auch
  bei Rot mit 200
- Melder- und Beobachter-Ansicht haben keinen Knopf „Technik“

---

## 6. Handtests auf echter Hardware

In ROADMAP.md unter „Test auf echter Hardware → Windows-Rechner“ aufnehmen:

- Freier Platz der NAS über UNC-Pfad und über verbundenes Laufwerk stimmt mit dem Explorer überein
- NAS-Kabel ziehen: Rot nach 15 bis 30 s, ELW-Ansicht bleibt bedienbar, nach dem Einstecken wieder grün
- Modell fehlt (Ordner `data\models` umbenennen, ohne Internet starten): Rot in der ELW-Ansicht und Meldung im
  Startfenster

---

## 7. Fertig, wenn

- Panel und Ampel in der ELW-Ansicht, Endpunkt nur für ELW, `/api/speech/status` entfernt
- Startfenster meldet einen Ladefehler des Modells
- Tests aus Abschnitt 5 grün, `python tools/regression.py voll` grün
- Doku nach Abschnitt 4 angepasst

---

## Nicht Teil dieses Plans

- **Caddy und Zertifikat in der ELW-Ansicht:** weiß nur das Startfenster. Fällt Caddy aus, erreichen die Handys den
  Server ohnehin nicht, und das Startfenster meldet es schon.
- **CPU- und RAM-Auslastung:** bräuchte `psutil` und sagt wenig über das, was der Melder spürt. Die Antwortzeit der
  Erkennung misst das Richtige.
- **Verlauf und Diagramme:** nur der aktuelle Stand.
- **Akustische Signale bei Rot:** gehört zur Idee „Akustische und optische Signale“ in der Roadmap.
- **Status der Handys** (Offline-Puffer, Akku): Die Handys melden das nicht, und es bliebe auf dem Handy.
