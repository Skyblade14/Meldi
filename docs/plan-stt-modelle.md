# Umsetzungsplan: Sprachmodelle austauschbar, Auswahl und Nachladen im Startfenster

Stand: 19.12.2026 · Für die Umsetzung in einer neuen Session. Vorher `CLAUDE.md` lesen. Es gelten alle Regeln. Neu ist
nur, dass das Startfenster auf ausdrücklichen Klick Modelle herunterladen darf (Abschnitt 5).

Mehrere Pull Requests in der Reihenfolge unter „Aufteilung“. Vor jedem Merge `python tools/regression.py voll`, bei
Änderungen an `app/stt/` zusätzlich `whisper`.

---

## Ziel und Abgrenzung

1. **Eine Schnittstelle für alle Modelle.** API, Technik-Ansicht und Benchmark sprechen nur mit `SpeechToText`. Welche
   Engine dahinter steckt, entscheidet ein Katalog. Ein neues Modell bedeutet einen Katalogeintrag und, falls nötig,
   eine Engine-Datei, sonst nichts. Das Vorbild ist die Vorbau-Umstellung (`docs/plan-vorbau.md`): klare Grenze im Code
   mit Importregel in `test_regeln.py` und gepinnten Versionen.
2. **Auswahl im Startfenster.** Der Betreiber wählt das Modell. Fehlt es auf dem Rechner, lädt er es per Klick nach.
3. **Unterstützt werden zunächst diese Modelle:**

| Kennung | Modell | Engine | Download | RAM (float32) | Prompt/Hotwords |
|---|---|---|---|---|---|
| `whisper-turbo` (Vorgabe) | Whisper large-v3-turbo, CTranslate2 int8 | faster-whisper | ~1,6 GB | ~2 GB | ja |
| `cohere-2` | `CohereLabs/cohere-transcribe-2.0` (2B) | transformers + torch | ~4 GB | ~8,6 GB | nein |
| `cohere-2-nano` | `CohereLabs/cohere-transcribe-2.0-nano` (450M) | transformers + torch | ~0,9 GB | ~2 GB | nein |

**Kein Ziel dieses Plans:**
- Modelle bewerten oder eine neue Vorgabe festlegen. Die Vorgabe bleibt turbo, bis auf dem ELW-PC gemessen ist.
- Nachkorrektur (Ortsliste, Fachbegriffe) und weitere Modelle (large-v3, Parakeet). Der Katalog macht beides später
  leicht.

## Messergebnisse als Grundlage

Echte Aufnahmen, Sätze or/fb, ohne Vokabular. Gemessen auf dem Entwicklungsrechner, Details im Messplan aus dem
Worktree `stt-ortsnamen`:

| Modell | WER | Fachbegriffe | Orte | Ø Zeit |
|---|---|---|---|---|
| Whisper turbo | 18 % | 86 % | 60 % | 3,3 s (mit AVX-512) |
| Cohere 2.0 | 6 % | 86 % | 76 % | 0,69 s mit nativem bf16, 12,7 s mit emuliertem bf16 (AVX2) |
| Cohere 2.0 Nano | 11 % | 82 % | 60 % | 0,60 s (float32, AVX2) |

Folgen für die Umsetzung:
- **Cohere ohne bf16-Hardware nur in float32.** Der ELW-PC hat weder AVX-512 noch AMX. Emuliertes bf16 ist dort
  ~20× langsamer. Deshalb wählt die Engine den Datentyp selbst (Abschnitt 2.3).
- **Cohere nimmt keinen Prompt.** Feuerwehrkürzel trifft es schlechter: „C-Rohr“ → „See war“, „RTW“ → „RcW“. Den
  Empfänger im Feld „An“ fand es in der Gegenprobe trotzdem immer (100 %), weil `match_funktion` unscharf zuordnet. Das
  Startfenster nennt den Unterschied in der Beschreibung des Modells.
- **Geschwindigkeit auf dem ELW-PC offen.** Cohere 2.0 in float32 dort geschätzt 2–3 s. Gemessen wird mit dem
  Benchmark nach PR 2 (Abschnitt 7).

---

## 1. Entscheidungen

| Frage | Entscheidung | Grund |
|---|---|---|
| Schnittstelle | `SpeechToText` (Protocol in `stt/base.py`) bleibt. Neu ist eine Basisklasse `Engine`, die alles Gemeinsame übernimmt. | API und Tests bleiben unverändert, `FakeSTT` passt weiter. Gemeinsam sind: Dekodierung, Längengrenze, Warteschlange im Worker-Thread, Nachbearbeitung, `Transcript`. Eine neue Engine schreibt nur noch „laden“ und „erkennen“. |
| Wo stehen die Modelle? | Katalog `stt/katalog.py`, ein Eintrag je Modell: Kennung, Anzeigename, Beschreibung, Engine, Hub-Repo, **gepinnte Revision**, SHA-256 der Gewichte, Größe, RAM, Fähigkeiten, nötiges Extra | Wie `go.sum` beim Caddy-Build: nachprüfbar, was geladen wird. Ohne Pin könnte ein Update im Hub das Verhalten im Einsatz ändern. |
| Abhängigkeiten von Cohere (torch, transformers) | Optionales Extra `cohere` in `pyproject.toml`, fest in `uv.lock`, torch aus dem CPU-Index von PyTorch. Installiert wird es nur bei Bedarf. | Spart rund 1 GB im Paket und auf jedem Rechner, der nur Whisper nutzt. `uv sync --frozen --extra cohere` prüft die Hashes aus `uv.lock` wie die übrigen Pakete. Der CPU-Index verhindert, dass unter Linux die CUDA-Pakete (mehrere GB) ins Lock geraten. |
| Grenze im Code | `torch` und `transformers` nur in `stt/engines/cohere.py`, `faster_whisper` nur in `stt/engines/whisper.py`, beide erst in `load()` importiert. Außerhalb von `app/stt/` importiert niemand eine Engine. | Regel in `test_regeln.py`. Ohne das Extra startet der Server weiter, und das Startfenster lädt nie torch. |
| Wahl des Datentyps | Whisper bleibt int8. Cohere: bf16 nur, wenn die CPU es nativ kann, sonst float32. int8 nicht, die Messungen dazu waren ungültig. | Siehe Messergebnisse. |
| Wo steht die Wahl? | `einstellungen.json` im Datenordner, Schlüssel `modell` (Kennung). Das Startfenster gibt sie dem Server als `MELDI_STT_MODELL`. | Gleicher Ort wie die Verbindungsart. Das überlebt Updates, weil der Datenordner außerhalb der Versionen liegt. |
| Wechsel im laufenden Einsatz | Nur über „Server neu starten“ (gibt es schon), mit Hinweis im Startfenster | Ein Modell im laufenden Server zu tauschen hieße zwei Modelle im RAM oder eine Lücke ohne Erkennung. Den Neustart überbrückt der Offline-Puffer der Melder. |
| Herunterladen | Startfenster, nur auf Klick, als Kindprozess `meldi modell laden <kennung>` | Abschnitt 5. |

## 2. Schnittstelle (`backend/app/stt/`)

### 2.1 Aufbau

```
stt/
  base.py          SpeechToText, TranscribeHint, Transcript, Fehler (wie heute) + Faehigkeiten
  engine.py        Basisklasse Engine (aus FasterWhisperEngine herausgelöst)
  audio.py         decode_audio() (heute in whisper.py)
  katalog.py       Modell-Einträge, finde(kennung), vorhanden(kennung, models_dir)
  fabrik.py        erzeuge(kennung, settings) -> SpeechToText
  engines/
    whisper.py     FasterWhisperEngine (heute stt/whisper.py)
    cohere.py      CohereEngine (aus tools/stt_bench/alt_engines.py)
  postprocess.py, vocabulary.py   unverändert
```

### 2.2 Basisklasse `Engine`

- Hält das Modell, `_load_lock`, den Worker-Thread (`max_workers=1`) und `pending`, wie heute `FasterWhisperEngine`.
- `transcribe()` und `transcribe_sync()` sind fertig implementiert: dekodieren, Länge prüfen, `_erkenne()` aufrufen,
  `clean_text`/`entferne_wiederholungen` anwenden, `Transcript` bauen.
- Eine Engine implementiert nur:
  - `_lade(self) -> None`
  - `_erkenne(self, audio: np.ndarray, hint: TranscribeHint) -> tuple[str, list[Segment], list[Segment]]`
    liefert den Rohtext, die behaltenen und die verworfenen Segmente.
- `Faehigkeiten(prompt: bool, hotwords: bool, segmente: bool)` steht im Katalogeintrag. Eine Engine ohne Prompt
  ignoriert `hint.prompt` stillschweigend. `vocabulary.py` bleibt dadurch unverändert.
- Cohere liefert keine Segmente mit `no_speech_prob`. Die Halluzinationsprüfung `is_hallucinated_segment` entfällt
  dort. Gegenprobe im Benchmark: stille Aufnahmen (`stille`-Sätze in `samples.yaml`) dürfen keinen Text ergeben.

### 2.3 Cohere-Engine

Übernommen aus `tools/stt_bench/alt_engines.py`, ohne `_quantisiere_int8`:
- `AutoModelForSpeechSeq2Seq` mit `attn_implementation="eager"`, `language="de"` und `max_new_tokens=256`. Ohne die
  Grenze schneidet `generate()` nach ~20 Tokens ab.
- `torch.set_num_threads(cpu_threads)`, wenn `cpu_threads` gesetzt ist.
- Den Datentyp wählt `_datentyp()`: bf16 nur, wenn `torch.backends.mkldnn` natives bf16 meldet (in der Umsetzung
  prüfen, welche Abfrage in torch 2.16 verlässlich ist), sonst float32. Ins Log schreibt sie die Wahl und den Grund.
- Lädt mit `local_files_only=True` aus `models_dir` und mit der Revision aus dem Katalog.

### 2.4 Konfiguration (`config.py`)

- Neu `stt_modell: str = "whisper-turbo"`, also die Kennung aus dem Katalog.
- `stt_model` bleibt ein Jahr lang als Übergang: Ist es gesetzt und `stt_modell` nicht, gilt es als Whisper-Name oder
  -Pfad, wie heute. Mit Warnung im Log.
- `stt_compute_type` gilt nur für Whisper. Für Cohere entscheidet `_datentyp()`, es sei denn,
  `MELDI_STT_COMPUTE_TYPE` ist ausdrücklich gesetzt.
- `build_stt()` in `main.py` ruft nur noch `fabrik.erzeuge()` auf.
- Unbekannte Kennung oder fehlendes Extra: Der Server startet ohne Spracherkennung, `stt_ladefehler` ist gesetzt, und
  das Log nennt den Grund. Das Startfenster zeigt dann „Modell konnte nicht geladen werden“ (gibt es schon).

### 2.5 Sichtbarkeit

- `/api/health` und die Technik-Ansicht zeigen den Anzeigenamen des Modells statt des Hub-Namens.
- `Transcript.model` bleibt der Hub-Name mit Revision, für die Nachvollziehbarkeit im Log.

## 3. Abhängigkeiten und Paket

- **`pyproject.toml`:**
  - `[project.optional-dependencies] cohere = ["torch>=2.16", "transformers>=5.27"]`
  - `[tool.uv.sources] torch = { index = "pytorch-cpu" }` mit `explicit = true`
  - `[[tool.uv.index]] name = "pytorch-cpu", url = "https://download.pytorch.org/whl/cpu"`
  - `uv lock` neu. Die Umsetzung prüft, ob transformers weitere Audio-Pakete braucht (librosa, soundfile). Wir geben
    ihm ein fertiges numpy-Array aus `decode_audio()`, also möglichst ohne.
- **`tools/paket.py`:** keine Änderung an `VERSIONIERT`. `uv.lock` und `pyproject.toml` sind schon drin, die Wheels
  kommen nicht ins Paket.
- **Installer (`deploy/installieren.ps1`):**
  - `Installiere-Abhaengigkeiten` liest `modell` aus `einstellungen.json`. Braucht das Modell ein Extra, kommt
    `--extra cohere` dazu. Sonst fehlte torch nach einem Update oder beim Rückweg, denn jede Version hat ihr eigenes
    venv.
  - `Lade-Modell` ruft `meldi modell laden <kennung>` mit der gewählten Kennung auf, statt nach turbo zu suchen.
  - Nur ASCII.
- **Dependabot:** torch und transformers kommen in die Gruppe `spracherkennung`. Vor dem Merge der Gruppe künftig
  `regression.py modelle` (Abschnitt 6).
- **Wer pflegt die Pins:** Revision und SHA-256 im Katalog pflegt Dependabot nicht. Gleiche Notiz wie bei den
  Werkzeugen in `CLAUDE.md` (Stolperfallen).

## 4. Startfenster (`backend/app/starter/`)

### 4.1 Auswahl

- Neuer Abschnitt „Spracherkennung“ auf der Startseite (`zeige_start`), unter der Verbindungsart:
  - `CTkOptionMenu` mit den Anzeigenamen aus dem Katalog.
  - Darunter eine Zeile mit Beschreibung, Download- und RAM-Größe und dem Zustand: „vorhanden“, „nicht geladen“ oder
    „wird geladen ... 42 %“.
  - Knopf „Herunterladen“, nur sichtbar, wenn das Modell fehlt.
- **Starten mit fehlendem Modell:** Rückfrage „Ohne Spracherkennung starten?“, denn tippen geht immer. Ist turbo
  vorhanden, wird es angeboten.
- **Zu wenig RAM:** Ist der gesamte Arbeitsspeicher kleiner als der RAM des Modells plus 4 GB Reserve, erscheint ein
  gelber Hinweis. Die Wahl wird nicht gesperrt.
- Die Wahl schreibt `einstellungen.json` (`_schreibe_einstellung`, atomar). `prozesse.server_umgebung()` setzt
  `MELDI_STT_MODELL`.
- Alle Texte nur Latin-1 (»x«, `-`, `...`).

### 4.2 Im Betrieb

- Die Zeile „Spracherkennung“ zeigt „bereit (Cohere 2.0 Nano)“.
- Die Auswahl gibt es im Betrieb nicht. Ein Wechsel geht über „Beenden“ und neu starten oder später einen eigenen
  Knopf, offene Frage 3.

### 4.3 Logik testbar halten

Neues Modul `starter/modelle.py` ohne Tk, wie `verbindung.py` und `proxy.py`:
- `lade_wahl(data_dir)` / `speichere_wahl(data_dir, kennung)`
- `zustand(data_dir, kennung)` liefert vorhanden, fehlt oder kaputt. „Kaputt“ heißt: Die Datei ist da, aber die
  Prüfsumme stimmt nicht.
- `ladebefehl(kennung)` baut die Kommandozeile für den Kindprozess.
- `fortschritt(zeile)` liest den Fortschritt aus der Ausgabe des Kindprozesses.

`fenster.py` ruft nur diese Funktionen auf.

## 5. Herunterladen („nachladen“)

**Regel (neu, in `CLAUDE.md` und `docs/architecture.md` als Entscheidung eintragen):** Das Startfenster darf auf
ausdrücklichen Klick des Betreibers Modelle und die zugehörigen Pakete laden. Es lädt nur von zwei Quellen:
`huggingface.co` für die Modelle und den Paketindex aus `uv.lock` für torch und transformers. Telemetrie ist aus
(`HF_HUB_DISABLE_TELEMETRY=1`). Es gibt keinen automatischen Download, keine Update-Prüfung, und es gehen keine Daten
hinaus. Server und Frontend bleiben ohne externe Requests (`HF_HUB_OFFLINE=1` wie heute).

Ablauf von `meldi modell laden <kennung>` (`cli.py`, ersetzt `download-model`, das als Alias bleibt):
1. **Extra prüfen.** Fehlt torch, kommt `uv sync --frozen --no-dev --no-install-project --extra cohere` mit dem
   mitgelieferten `deploy/bin/uv.exe`. Das läuft in das venv der aktiven Version, mit denselben Schaltern wie der
   Installer.
2. **Modell laden.** `huggingface_hub.snapshot_download(repo, revision=<Pin>, cache_dir=models_dir)`. Nur die
   Dateien aus `allow_patterns` des Katalogeintrags, keine Beispiel-Audios.
3. **Prüfen.** SHA-256 der Gewichte gegen den Katalog. Bei Abweichung die Dateien löschen und einen Fehler melden.
   Gerechnet wird über den Dateiinhalt, nicht über den Blob-Namen: Im Xet-Cache ist der Name nicht der SHA-256.
4. **Fortschritt.** Zeilen im Format `FORTSCHRITT <prozent>` auf stdout. Das Startfenster liest sie (`job.py`, Kindprozess
   im Job-Objekt). Abbrechen beendet den Prozess, der nächste Versuch macht weiter.

**Ohne Internet im ELW:** `meldi modell export <kennung> <ordner>` / `meldi modell import <ordner>`, z. B. per
USB-Stick. Beide prüfen die Prüfsumme. Die Pakete für das Extra sind darin nicht enthalten: Cohere setzt einmal
Internet voraus. Das steht in `docs/betrieb.md`, offene Frage 2.

## 6. Tests

| Was | Wo |
|---|---|
| Katalog: Kennungen eindeutig, jeder Eintrag hat Pin, SHA-256, Engine und Größen, Vorgabe ist `whisper-turbo` | `tests/test_stt_katalog.py` |
| `Engine`-Basisklasse mit einer Test-Engine: Längengrenze, Dekodierfehler, Nachbearbeitung, `pending`, Warteschlange | `tests/test_stt_engine.py` (die Inhalte heutiger Whisper-Tests, die nicht das Modell brauchen, ziehen hierher) |
| Fabrik: unbekannte Kennung bzw. fehlendes Extra ergibt einen Ladefehler, kein Absturz; Übergang `MELDI_STT_MODEL` | `tests/test_stt_engine.py` |
| Importregeln: torch/transformers/faster_whisper nur in ihrer Engine, keine Engine außerhalb von `app/stt/` | `tests/test_regeln.py` |
| Startfenster-Logik: Wahl speichern/lesen, Zustand vorhanden/fehlt/kaputt, Fortschritt parsen, Umgebung enthält `MELDI_STT_MODELL` | `tests/test_starter.py` |
| `meldi modell laden`: mit gefälschtem Hub (lokaler Ordner), falsche Prüfsumme löscht | `tests/test_cli.py` |
| Echtes Cohere (Nano) erkennt einen synthetischen Satz | `-m slow` mit `MELDI_TEST_COHERE=1` |
| Regression | `tools/regression.py modelle`: wie `whisper` plus Cohere Nano. Nur lokal, CI lädt nie Modelle. |

Bugfixes beginnen mit einem Test, wie immer. Der Test-Schutz (`tools/testschutz.py`) meldet verschobene Whisper-Tests.
Vor `MELDI_TESTS_ENTFERNEN_OK=1` dem Nutzer die Liste zeigen.

## 7. Benchmark

- `tools/stt_bench/run.py --modell <kennung>` nutzt `fabrik.erzeuge()`. Gemessen wird also derselbe Code, der in der
  App läuft. `alt_engines.py` entfällt.
- Aus dem Worktree `stt-ortsnamen` übernehmen: die Erweiterungen von `run.py` (Orte, Fachbegriffe, `--ids`,
  `--vokabular`), die or/fb-Sätze in `samples.yaml`, `einsatz_vokabular.yaml`, `ortsliste.txt` (erfunden),
  `nachkorrektur.py` mit Tests und `vorlesen.py`. Nur das, was PR 2 braucht. Den Rest entscheiden wir beim Aufräumen.
- Ergebnisse aus dem Messplan kommen gekürzt nach `docs/spracherkennung-messung.md`, Abschnitt „Ortsnamen und andere
  Modelle“. Das Gerät nur allgemein nennen („Büro-CPU ohne AVX-512, 32 GB RAM“).
- Danach Worktree und Branch `stt-ortsnamen` löschen (Rückfrage beim Nutzer).
- **Messung auf dem ELW-PC**, sobald er da ist: turbo, Cohere 2.0 und Nano, je Feld, Zeit pro Aufnahme. Unter
  Windows mit `uv run python ../tools/stt_bench/run.py`. Die Aufnahmen kommen per USB-Stick, nie über das Repository.

## 8. Doku

- `docs/architecture.md`: neue Entscheidung (Modellkatalog, Extra, Download aus dem Startfenster), Abschnitt STT.
- `docs/betrieb.md`: Modell wählen, nachladen, ohne Internet übertragen, RAM-Bedarf. Den Abschnitt „Modell ohne
  Internet“ ersetzen.
- `docs/funktionen.md`, `site/doku/` (Nutzerdoku), `CHANGELOG.md`.
- `CLAUDE.md`: Regel zum Download (Abschnitt 5), Befehle `meldi modell ...`, `regression.py modelle`, Stolperfalle
  „Pins im Katalog pflegt Dependabot nicht“, Struktur `stt/engines/`.

## Aufteilung

| PR | Inhalt | Verhalten für Nutzer |
|---|---|---|
| 1 | Basisklasse `Engine`, `audio.py`, Katalog mit nur `whisper-turbo`, Fabrik, `stt_modell` mit Übergang, Whisper nach `engines/`, Importregeln | unverändert |
| 2 | Cohere-Engine, Extra `cohere` mit CPU-Index, Katalogeinträge mit Pins, `regression.py modelle`, Benchmark auf die Fabrik umstellen (Werkzeug aus `stt-ortsnamen` übernehmen), Messergebnisse in die Doku | per Umgebungsvariable wählbar |
| 3 | `meldi modell laden/export/import`, Prüfsummen, Installer liest die Wahl | Installer lädt das gewählte Modell |
| 4 | Startfenster: Auswahl, Herunterladen mit Fortschritt, Anzeige im Betrieb, Doku | sichtbar |
| – | Aufräumen `stt-ortsnamen`, danach Messung auf dem ELW-PC | – |

**Abhängigkeit:** PR 3 und 4 berühren `installieren.ps1`, `fenster.py` und `prozesse.py`. Dort arbeitet noch
Vorbau Schritt 3 (Worktree `vorbau-3`). Beide erst nach dessen Merge beginnen, PR 1 und 2 sind unabhängig.

## Offene Fragen an den Nutzer

1. **Download aus dem Startfenster:** Ist die neue Regel aus Abschnitt 5 in Ordnung? Die Alternative wäre, nur der
   Installer lädt (mit Schalter `-Modell cohere-2`), dazu `modell import` für den USB-Stick. Dann wäre im Startfenster
   nur die Wahl zwischen vorhandenen Modellen.
2. **Cohere ganz ohne Internet:** Sollen die Pakete für das Extra ein eigenes Zusatzpaket werden (Wheels, mehrere hundert MB),
   damit Cohere auch auf einem Rechner ohne Internet installierbar ist? Das wäre mehr Aufwand im Release.
3. **Wechsel im Betrieb:** Reicht „Beenden und neu starten“, oder braucht es einen Knopf „Modell wechseln“, der nur den
   Server neu startet?
4. **Vorgabe nach der Messung:** Bleibt turbo die Vorgabe, bis auf dem ELW-PC gemessen ist? Der Plan geht davon aus.
