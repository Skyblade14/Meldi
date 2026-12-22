# Plan: Vorläufige Uploads dürfen den ELW-Rechner nicht füllen

Stand: 22.12.2026 · Heikel: ja (`ablage.py`, Kernmodul `auth_service.py`) · Prüfstufe: voll und mutation

**Nach der Freigabe:** Diese Datei wird unverändert nach `docs/plaene/upload-obergrenze.md` gelegt (`python tools/leak_check.py`
darauf). Umgesetzt wird in einer neuen Sitzung mit `claude --model sonnet --effort medium "/umsetzen upload-obergrenze"`,
eigener PR, **erst wenn PR #65 gemergt ist** (ändert ebenfalls `ablage.py`, `CHANGELOG.md`, `docs/`).

## Context / Ziel

Folgeaufgabe aus dem Sicherheitsreview (nach PR #66). Fotos und Aufnahmen liegen bis zum Absenden unter
`vorlaeufig/<anmeldung_id>/` auf dem ELW-Rechner, auf demselben Laufwerk wie die Datenbank. Die Menge ist unbegrenzt: Ein
Gerät mit gültigem Code kann die Platte füllen, dann lassen sich auch keine Textnachrichten mehr speichern.

Danach gilt: Der ELW lehnt Uploads ab, bevor es eng wird. Textnachrichten gehen weiter. Was abgelehnt wird, bleibt mit
verständlicher Meldung auf dem Handy.

## Kein Ziel

- Schutz gegen viele Anmeldungen, viele Verbindungen oder absichtlich langsame Uploads.
- Grenze für die Einsatzablage (NAS) oder für `MELDI_STT_KEEP_AUDIO`.
- Uploads löschen, wenn der Melder ein Foto entfernt oder einen Entwurf löscht (bleibt bis Absenden, Abmelden oder Ablauf).
- Neue Umgebungsvariablen, Änderungen an `melder/puffer.ts` und `melder/useWarteschlange.ts`.

## Entscheidungen

- **1 GB muss auf dem Laufwerk frei bleiben** (Nutzer). Eine Grenze nur je Anmeldung umgeht man, indem man sich ohne Cookie
  immer neu anmeldet.
- **Abwägung Aussperren:** Jede gemeinsame Grenze kann ein störendes Gerät ausschöpfen, dann bekommt niemand mehr Fotos oder
  Aufnahmen durch. Der Server kann Geräte mit demselben Code nicht unterscheiden. Der freie Platz wird später erreicht als eine
  feste Summe und schützt auch eine schon volle Platte. Gegenmittel ist „Code ersetzen“: Es meldet alle mit dem alten Code ab und
  löscht sofort deren Uploads (`zugang_service.ersetzen`, vorhanden).
- **Je Anmeldung 500 MB und 300 Uploads** (Nutzer), gegen Versehen und einfache Fälle. Die Anzahl begrenzt auch die Zeit für das
  Zählen im Ordner.
- **Nachsenden nach Funkstille läuft durch:** Das Handy lädt erst beim Öffnen eines Eintrags hoch, und das Absenden gibt dessen
  Uploads frei. Wer viele Einträge öffnet, ohne zu senden, kann die bereits hochgeladenen immer noch absenden und bekommt damit
  wieder Platz.
- **Status 507:** `RecordButton.vue` behält eine Aufnahme bei Status ab 500 (ein 413 oder 429 würde sie verlieren), und 507 lässt
  sich von „Spracherkennung nicht verfügbar“ (503) unterscheiden.
- **Bei Aufnahmen auch vor der Erkennung prüfen,** sonst rechnet der ELW umsonst. Kein Text ohne gespeicherte Aufnahme: Das Handy
  würde die Aufnahme dann verwerfen.
- **Zählen im Dateisystem statt im Speicher,** unter einer Sperre zusammen mit dem Schreiben. So gibt es keinen Zähler, der vom
  wirklichen Stand abweicht.
- **Abgelaufene Anmeldungen:** Geprüft, ihre Uploads bleiben heute bis zum nächsten Serverstart liegen (`resolve_session` weist nur
  ab). Künftig räumt jede neue Anmeldung sie weg. Kein Zeitgeber: Ohne neue Anmeldung kommt auch kein neues Kontingent dazu.
  Verloren geht nichts, denn eine neue Anmeldung kommt an Uploads der alten ohnehin nicht heran (`ablage.hole`).
- **ELW-Hinweis ergänzen** (Nutzer): nur Text in der Technik-Ansicht.

## Umsetzung

1. **`backend/app/services/ablage.py`**
   - `freier_platz()` aus `technik.py` hierher verschieben, `technik.py` importiert den Namen (`from app.services.ablage import
     freier_platz`). `technik` importiert schon `ablage`, umgekehrt gäbe es einen Kreis. `conftest.py` ersetzt weiter
     `technik.freier_platz` und bleibt unverändert.
   - Konstanten, Ausnahme und `pruefe_platz()` nach „Schnittstellen“. Belegung per `os.scandir` über den Ordner der Anmeldung: Summe
     aller Dateigrößen, Anzahl der `*.json`. Verschwindet eine Datei dabei, wird sie übergangen. Fehlt der Ordner, ist die
     Belegung 0. Freien Platz am nächsten vorhandenen Ordner messen (wie `_speicher` in `technik.py`). Lässt er sich nicht
     bestimmen (`OSError`), nicht ablehnen.
   - Modulweite `threading.Lock`. `vormerken()` hält sie über Prüfen, `mkdir` und Schreiben, `verwerfen()` über die ganze Funktion.
     Grund als Kommentar: Parallele Uploads überschreiten sonst die Grenze, und `verwerfen()` kann den leeren Ordner löschen,
     während `vormerken()` hineinschreiben will.
   - Scheitert das Schreiben mit `OSError`, die angefangenen Dateien löschen (`_loesche`) und den Fehler weitergeben.
   - `vorlaeufige_anmeldungen()`: IDs aller Ordner mit reinem Zahlennamen.
   - Modul-Docstring anpassen (Grenzen, Ablauf).
2. **`backend/app/services/auth_service.py`:** `_raeume_beendete_auf(db)`, aufgerufen in `login()` nach dem Commit. **Reihenfolge:
   zuerst die Ordner auflisten, dann die gültigen Anmeldungen abfragen** (nicht abgemeldet, `gueltig_bis >= utcnow()`), den Rest mit
   `ablage.verwerfen(id)` löschen. Andersherum träfe es eine Anmeldung, die dazwischen entsteht und hochlädt (Kommentar). Ein
   `OSError` beim Aufräumen lässt die Anmeldung nicht scheitern. Das erfasst auch Uploads, die erst nach dem Abmelden fertig
   wurden (Erkennung lief noch).
3. **`backend/app/api/uploads.py`:** `SpeicherVoll` aus `vormerken()` wird `507`.
4. **`backend/app/api/speech.py`:** `pruefe_platz()` nach dem Lesen und vor `stt.transcribe`, außerhalb des `try` mit `except
   Exception`, aber innerhalb von `erkennungen.belege` (der Platz wird dabei frei). `vormerken()` und `pruefe_platz()` über
   `run_in_threadpool`, denn die Sperre und das Schreiben dürfen den Event-Loop nicht anhalten. `SpeicherVoll` an beiden Stellen
   wird `507`.
5. **`backend/app/services/technik.py`, `bewerte()`:** Hinweis für den Bereich „lokal“ bei weniger als `FREI_FEHLER` erweitern.
6. **`frontend/src/shared/RecordButton.vue`:** eigener Text bei 507 für das Feld „inhalt“. Das Feld „an“ zeigt schon die
   Servermeldung.
7. **`frontend/src/melder/MessageForm.vue`, `sendeFormular()`:** eigener Text bei `abbruch` mit 507. Sonst keine Änderung: Das Foto
   liegt schon im Puffer, bevor es hochgeladen wird, und „erneut“ sowie „Absenden“ laden es noch einmal hoch.
8. **Doku:** `docs/architecture.md` (Fehlercodes in Abschnitt 5, „Vorläufige Uploads“ und „Nie abgesendet“ in 8.6), `docs/betrieb.md`
   („Technik im Blick“ und „Code ersetzen“: Vorgehen bei einem störenden Gerät), `docs/funktionen.md`, `CHANGELOG.md`.

## Schnittstellen

```python
# app/services/ablage.py
MAX_BYTES_JE_ANMELDUNG = 500 * 1024**2
MAX_UPLOADS_JE_ANMELDUNG = 300
MIN_FREI_BYTES = 1024**3          # gleicher Wert wie technik.FREI_FEHLER
class SpeicherVoll(Exception): ...  # str(exc) ist der Meldungstext
def freier_platz(pfad: Path) -> tuple[int, int]: ...
def pruefe_platz(anmeldung_id: int, groesse: int) -> None: ...   # wirft SpeicherVoll
def vormerken(...) -> str: ...    # Signatur unverändert, wirft jetzt SpeicherVoll
def vorlaeufige_anmeldungen() -> list[int]: ...
```

Die Konstanten werden beim Aufruf gelesen (keine Vorgabewerte in Signaturen), Tests ersetzen sie und `ablage.freier_platz` per
`monkeypatch`. Abgelehnt wird in dieser Reihenfolge:

| Bedingung | Antwort |
|---|---|
| Belegt + neu > `MAX_BYTES_JE_ANMELDUNG` oder schon `MAX_UPLOADS_JE_ANMELDUNG` Uploads | `507`, `Zu viele Anhänge offen` |
| Frei − neu < `MIN_FREI_BYTES` | `507`, `Speicher im ELW voll` |

Die Texte sind so kurz, weil sie in der Foto-Kachel (ab 96 px) stehen. Weitere Texte:

- `RecordButton`, Inhalt: `<Servertext>. Aufnahme gespeichert, wird später erkannt`
- `MessageForm`, Absenden: `Nicht übermittelt: <Servertext>. Bitte erst andere offene Nachrichten senden, es später erneut versuchen
  oder nur den Text ohne Anhänge senden.`
- `bewerte()`, lokal unter 1 GB, nach „Platz auf dem ELW-Rechner schaffen.“: `Fotos und Aufnahmen werden abgelehnt, Textnachrichten
  gehen weiter. Bei Verdacht auf ein störendes Gerät unter „Zugang“ den Melder-Code ersetzen: Das meldet alle Melder ab und
  löscht ihre nicht abgesendeten Uploads.`

## Akzeptanz

1. Je Anmeldung: Das Foto oder die Aufnahme, die die Bytegrenze überschreitet, ergibt 507 „Zu viele Anhänge offen“. Genau auf der
   Grenze geht durch. Eine andere Anmeldung kann weiter hochladen.
2. Dasselbe für die Anzahl.
3. Freier Platz: Blieben weniger als 1 GB frei, ergeben beide Endpunkte 507 „Speicher im ELW voll“, für jede Anmeldung, auch eine
   ganz neue. Eine Textnachricht ergibt weiter 201, und schon hochgeladene Anhänge lassen sich absenden.
4. Nach einer Ablehnung liegt keine neue Datei in `vorlaeufig/`, und vorhandene Uploads sind unverändert.
5. Ist kein Platz, wird eine Aufnahme gar nicht erst erkannt (`stt.calls` bleibt leer), und ihr Platz in der Warteschlange ist
   wieder frei. Wird der Platz erst während der Erkennung knapp, kommt ebenfalls 507.
6. Zehn gleichzeitige Uploads einer Anmeldung bei Platz für drei: genau drei kommen durch.
7. Absenden, Abmelden und „Code ersetzen“ geben Platz frei, der nächste Upload geht.
8. Nachsenden: Reicht die Grenze nur für die Anhänge einer Nachricht, kommen zehn Nachrichten nacheinander alle vollständig an.
9. Uploads einer abgelaufenen Anmeldung sind nach der nächsten Anmeldung einer beliebigen Person gelöscht, ebenso ein Upload, der
   erst nach dem Abmelden fertig wurde. Uploads gültiger Anmeldungen bleiben.
10. Handy, Foto bei vollem Speicher: Die Kachel zeigt „Speicher im ELW voll“ und „erneut“. „Absenden“ zeigt „Nicht übermittelt: …“,
    Text und Foto bleiben, auch nach dem Neuladen der Seite. Ist wieder Platz, kommt die Nachricht mit Foto an.
11. Handy, Aufnahme bei vollem Speicher: `[Aufnahme 1]` steht im Feld, dazu „Speicher im ELW voll. Aufnahme gespeichert“. Ist wieder
    Platz, bringt „Absenden“ den erkannten Text ins Feld, danach kommt die Nachricht mit Aufnahme an.
12. Handy, drei Einträge mit Foto aus dem Funkloch, Grenze reicht für einen: nacheinander öffnen und absenden, alle drei kommen mit
    Foto an.
13. Technik-Ansicht: unter 1 GB lokal enthält die Meldung den neuen Hinweis, zwischen 1 und 5 GB nicht. Für die NAS ändert sich nichts.

## Tests

### Integration und UI

- `backend/tests/test_upload_grenzen.py` (neu): 1 bis 9. Muster für Aufnahmen, Fotos und parallele Anfragen in `test_ueberlast.py`
  und `test_ablage.py`, abgelaufene Anmeldung wie in `test_rechte.py` (`gueltig_bis` zurücksetzen). Freien Platz über
  `monkeypatch.setattr(ablage, "freier_platz", …)`, nie die echte Platte füllen.
- `backend/tests/ui/test_fotos.py`: 10. `backend/tests/ui/test_sprache.py`: 11 (Muster „Volle Warteschlange“).
  `backend/tests/ui/test_offline.py`: 12. Jeweils `waechter.erlaube("status of 507")`, wo eine Ablehnung erwartet wird.

### Unit

- `backend/tests/test_ablage.py`: Grenzwerte von `pruefe_platz`, unbekannter freier Platz lehnt nicht ab, Schreibfehler hinterlässt
  keine Dateien, fremde Ordnernamen werden übergangen.
- `backend/tests/test_technik.py`: 13 und `FREI_FEHLER == ablage.MIN_FREI_BYTES`.
- `backend/tests/test_api.py` oder `test_rechte.py`: Ein Fehler beim Aufräumen verhindert die Anmeldung nicht.
- `frontend/src/shared/RecordButton.test.ts`, `frontend/src/melder/MessageForm.test.ts`: Texte bei 507, der Text bei 503 bleibt.

Kein bestehender Test wird geändert oder entfernt, `conftest.py` bleibt unberührt. Kein neuer Endpunkt, `MATRIX` bleibt.

## Funktionskatalog

- „Einsatzablage auf der NAS“: Vorläufige Uploads können den ELW-Rechner nicht füllen: höchstens 500 MB und 300 Uploads je
  Anmeldung, und 1 GB bleibt immer frei. Was abgelehnt wird, bleibt auf dem Handy, Textnachrichten gehen weiter.
- Dort im vorhandenen Eintrag „Nie abgesendete werden gelöscht“ ergänzen: Uploads abgelaufener Anmeldungen bei der nächsten Anmeldung.
- „Technik-Status (ELW)“: Ist der Rechner fast voll, nennt die Meldung die Folgen und das Ersetzen des Melder-Codes.

## Stolperfallen

- In `speech.py` nach `db.close()` keine ORM-Objekte anfassen.
- `threading.Lock` ist nicht wiedereintretend: `pruefe_platz()` nimmt sie nicht selbst, und unter der Sperre `verwerfen()` nicht aufrufen.
- `auth_service.py` ist Kernmodul: Mutationsschwelle 79 halten, nicht senken.
- Abgelehnt wird schon knapp über 1 GB (Größe des Uploads), die Technik-Ansicht zeigt dann noch gelb. Das ist in Ordnung.

## Prüfung am Ende

- `python tools/regression.py voll`, `python tools/regression.py mutation` und `python tools/testschutz.py`, alle grün.
- Von Hand: Server mit Wegwerf-Datenordner und vorübergehend hochgesetztem `MIN_FREI_BYTES` starten, auf der Melder-Seite ein Foto
  aufnehmen: Kachel lesbar, Text ohne Foto geht durch, Technik-Ansicht im ELW bleibt erreichbar. Änderung danach zurücknehmen.

## Änderungen während der Umsetzung

- **Foto-Kachel mit 507 sperrt nicht** (Nutzer, 22.12.2026): Anders als in Schritt 7 angenommen, sperrt `sperrGrund` bei
  einem fehlerhaften Foto „Absenden“ und das Öffnen anderer Einträge. Nur bei Status 507 bleiben beide frei. „Absenden“ lädt
  das Foto erneut hoch und zeigt „Nicht übermittelt: …“, ohne das Foto geht nichts raus. Andere Upload-Fehler sperren weiter.
- **Testauswahl von mutmut** um `tests/test_upload_grenzen.py` erweitert (`backend/pyproject.toml`): Ohne die Datei überlebten
  die Mutanten im Aufräumen der Anmeldungen, `auth_service.py` lag unter der Schwelle. Die Prüfung wird nur strenger.
- **„erneut“ ist während des Sendens gesperrt** (Review): Seit ein Foto mit 507 nicht mehr sperrt, ließe es sich sonst
  parallel zum Absenden ein zweites Mal hochladen.
