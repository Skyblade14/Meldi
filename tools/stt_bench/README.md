# STT-Benchmark

Beantwortet die Frage: **Ist die lokale Spracherkennung auf dem ELW-Rechner gut und schnell genug?**

Alle Befehle aus `backend/` ausführen (nutzt dessen Python-Umgebung und exakt denselben Erkennungsweg wie die App).

## 1. Testaufnahmen

### Synthetisch (sofort verfügbar)
```bash
uv run python ../tools/stt_bench/synth.py
```
Erzeugt mit lokaler Sprachsynthese (Piper, 3 Stimmen) alle Sätze aus `samples.yaml` – jeweils sauber, mit
Pumpenlärm (10 dB / 3 dB SNR) und Wind (5 dB SNR), plus Aufnahmen ohne Sprache (Halluzinationstest).
→ `audio/synth/<stimme>_<bedingung>/<id>.wav`

Nur neue Sätze nachziehen: `--ids or fb` (Präfix der ID, ohne Leer-Aufnahmen). Aus einem Worktree mit
`--out` und `--voices` auf die Ordner im Hauptcheckout zeigen.

### Echt (aussagekräftiger!)
Kameraden lesen die Sätze aus `samples.yaml` ein (Vorleseblatt: `vorlesen.py or fb > vorlesen.md`) – am besten mit dem eigenen Handy, im Freien, gern neben
laufender Pumpe. Dateien benennen nach Sample-ID und in einen Ordner pro Sprecher/Bedingung legen:
```
audio/real/max_draussen/in01.m4a
audio/real/max_draussen/an03.m4a
audio/real/lisa_pumpe/in01.webm
```
Alternativ in der App sammeln: `MELDI_STT_KEEP_AUDIO=true` setzen (z.B. `deploy/start-lan-test.sh`), die Sätze
aus `samples.yaml` in die Felder einsprechen, dann übernehmen:
```bash
uv run python ../tools/stt_bench/import_app.py max_draussen     # → audio/real/max_draussen_roh/…
```
Das Skript ordnet jede Aufnahme anhand des erkannten Textes dem passenden Satz zu und überspringt unklare.
**Nur mit Übungstexten, `data/audio/` danach löschen.**

## 2. Auswerten
```bash
uv run python ../tools/stt_bench/run.py                                    # synthetisch + echt
uv run python ../tools/stt_bench/run.py --audio ../tools/stt_bench/audio/real
uv run python ../tools/stt_bench/run.py --ohne-prompt                      # Effekt des Vokabulars
uv run python ../tools/stt_bench/run.py --threads 8                        # Ziel-PC nachstellen
uv run python ../tools/stt_bench/run.py --ids or fb --vokabular einsatz    # Einsatzvokabular (lokal/einsatz_vokabular.yaml)
```

### Lokale Dateien mit Ortsnamen

Ortsnamen verraten den Standort. Deshalb liegen sie nur im gitignorierten Ordner `lokal/`, nie im Repository:

- `lokal/samples.yaml`: Sätze mit Orten (`or…`), gleicher Aufbau wie `samples.yaml`, zusätzlich `einsatz` und `orte`.
  `load_samples()` lädt sie dazu, wenn die Datei da ist.
- `lokal/einsatz_vokabular.yaml`: je Einsatz `bezeichnung` und `begriffe`, z. B.
  `e1: {bezeichnung: "Brand Sägewerk, Musterau", begriffe: [Musterau, Am Rain, Mühlweg]}`. Ohne die Datei bricht
  `--vokabular` mit einer Meldung ab, die Orte-Spalten fehlen in der Auswertung.
- `lokal/ortsliste.txt`: ein Name pro Zeile, `#` für Kommentare, für `nachkorrektur.py --liste ortsliste|beide`.

Ergebnisse: `results/<zeit>_summary.md` (Übersicht) und `results/<zeit>_details.csv` (jede Aufnahme).

**Wichtig:** Die Zeiten gelten für den Rechner, auf dem gemessen wird – final auf dem ELW-Rechner laufen lassen.

### Andere Modelle

`--modell <kennung>` wählt Modelle aus dem Katalog (`app/stt/katalog.py`), der Benchmark baut sie mit derselben
Fabrik wie die App. Cohere braucht das Extra `cohere` (torch und transformers) und die Gewichte im Modellordner
(`--modell-ordner`, Aufbau wie ein Hugging-Face-Cache). Das Laden geschieht nie über das Netz.
```bash
uv sync --extra cohere --all-groups                    # ~1 GB, torch aus dem CPU-Index
uv run python ../tools/stt_bench/run.py --modell whisper-turbo cohere-2 cohere-2-nano \
    --modell-ordner <ordner> --audio ../tools/stt_bench/audio/real --ids or fb
```
Cohere nimmt weder Prompt noch hotwords an, `--vokabular` wirkt dort nicht. Die Gruppe `leer` zeigt, ob das Modell
bei Stille Text erfindet (Cohere liefert keine Segmente und hat deshalb keine Halluzinationsprüfung).

## Kennzahlen
| Kennzahl | Bedeutung |
|---|---|
| WER Inhalt | Wortfehlerrate im Inhaltsfeld (0 % = perfekt). Getrennte Komposita („Angriff Trupp“) zählen voll als Fehler. |
| CER Inhalt | Zeichenfehlerrate ohne Leerzeichen – näher am „ist der Sinn noch klar?“ |
| Fachbegriffe | Anteil der in `samples.yaml` markierten Begriffe, die exakt erkannt wurden |
| Empfänger richtig | gesprochener Empfänger → richtige Funktion zugeordnet |
| Halluzination | Aufnahmen ohne Sprache, bei denen trotzdem Text erkannt wurde |
| Echtzeitfaktor | Rechenzeit / Aufnahmedauer (0,3 = 10 s Aufnahme in 3 s erkannt) |
