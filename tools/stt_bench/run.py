"""Misst die Spracherkennung auf den Testaufnahmen: Fehlerrate, Fachbegriffe, Empfänger-Zuordnung, Tempo.

Nutzt exakt denselben Erkennungsweg wie die App: die Fabrik (`app.stt.fabrik.erzeuge`) baut die Engine aus einer
Kennung des Katalogs, danach Prompts, VAD und Nachbearbeitung wie im Betrieb. Aufruf (aus backend/):

    uv run python ../tools/stt_bench/run.py
    uv run --extra cohere python ../tools/stt_bench/run.py --modell cohere-2-nano
    uv run python ../tools/stt_bench/run.py --audio ../tools/stt_bench/audio/real

Ordnerstruktur:  <audio>/<gruppe>/<sample-id>[_beliebig].<wav|m4a|webm|ogg|mp3>
Gruppe „leer“:   Aufnahmen ohne Sprache – hier darf nichts erkannt werden.

--vokabular (nur Feld „Inhalt“, Sätze mit `einsatz`, Vokabular aus lokal/einsatz_vokabular.yaml):
  aus               Prompt wie in der App
  einsatz           Einsatzvokabular ans Ende des Prompts und als hotwords
  einsatz-prompt    nur ans Ende des Prompts
  einsatz-hotwords  nur als hotwords
  kontext           Referenztexte der 3 vorherigen Sätze desselben Einsatzes ans Ende des Prompts
                    (simuliert die zuletzt bestätigten Nachrichten)
"""

import argparse
import csv
import dataclasses
import os
import statistics
import time
from collections import defaultdict
from pathlib import Path

import jiwer
import yaml

from common import BENCH_DIR, LOKAL_DIR, PROJECT_DIR, load_samples, normalize

from app.services.seed import STANDARD_FUNKTIONEN  # noqa: E402
from app.stt.postprocess import match_funktion  # noqa: E402
from app.stt.vocabulary import hint_for_field  # noqa: E402
from app.stt.base import TranscribeHint  # noqa: E402
from app.config import Settings  # noqa: E402
from app.stt import fabrik, katalog  # noqa: E402
from app.stt.audio import decode_audio  # noqa: E402

AUDIO_EXT = {".wav", ".m4a", ".mp4", ".webm", ".ogg", ".mp3", ".opus"}
FUNKTIONEN = [(i, name, [a.strip() for a in aliase.split(",") if a.strip()])
              for i, (name, aliase) in enumerate(STANDARD_FUNKTIONEN)]
FUNKTION_NAMEN = [v for _, name, aliases in FUNKTIONEN for v in (name, *aliases)]
VOKABULAR_MODI = ["aus", "einsatz", "einsatz-prompt", "einsatz-hotwords", "kontext"]
KONTEXT_SAETZE = 3
# faster-whisper kürzt Prompt und hotwords getrennt auf je max_length // 2 - 1 Tokens (Prompt: das Ende bleibt,
# hotwords: der Anfang bleibt). Siehe get_prompt() und generate_segments() in faster_whisper/transcribe.py.
MAX_PROMPT_TOKENS = 223


def load_vokabular() -> dict[str, dict]:
    """Einsatzvokabular aus dem lokalen Ordner, leer, wenn es fehlt."""
    pfad = LOKAL_DIR / "einsatz_vokabular.yaml"
    if not pfad.exists():
        return {}
    with open(pfad, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def _enthaelt(hyp_norm: str, begriff: str) -> bool:
    """Ganzes Wort bzw. ganze Wortfolge, normalisiert („Am Rain“ nicht in „am rainweg“)."""
    return f" {normalize(begriff)} " in f" {hyp_norm} "


def baue_hint(sample: dict | None, field: str, modus: str, ohne_prompt: bool, samples: dict,
              vokabular: dict, standard_einsatz: str | None = None) -> TranscribeHint:
    hint = TranscribeHint(field=field) if ohne_prompt else hint_for_field(field, FUNKTION_NAMEN)
    einsatz = (sample.get("einsatz") or standard_einsatz) if sample else None
    if field != "inhalt" or modus == "aus" or not einsatz:
        return hint
    prompt = hint.prompt or ""
    if modus == "kontext":
        # Die Sätze desselben Einsatzes in Dateireihenfolge, zyklisch: or01 bekommt die letzten von e1.
        reihe = [s for s in samples.values() if s.get("einsatz") == einsatz]
        if sample not in reihe:
            reihe.append(sample)
        i = reihe.index(sample)
        vorher = [reihe[(i - k) % len(reihe)] for k in range(KONTEXT_SAETZE, 0, -1)]
        vorher = [s["text"] for s in vorher if s is not sample]
        return dataclasses.replace(hint, prompt=f"{prompt} {' '.join(vorher)}".strip())
    begriffe = ", ".join(vokabular[einsatz]["begriffe"])
    if modus in ("einsatz", "einsatz-prompt"):
        prompt = f"{prompt} Einsatzort und Umgebung: {begriffe}.".strip()
    hotwords = begriffe if modus in ("einsatz", "einsatz-hotwords") else hint.hotwords
    return dataclasses.replace(hint, prompt=prompt or None, hotwords=hotwords)


def finde_aufnahmen(root: Path, samples: dict) -> list[tuple[str, str, Path]]:
    """→ [(gruppe, sample_id, pfad)]"""
    found = []
    for path in sorted(root.rglob("*")):
        if path.suffix.lower() not in AUDIO_EXT:
            continue
        gruppe = str(path.parent.relative_to(root))
        sid = path.stem.split("_")[0]
        if "leer" in Path(gruppe).parts or sid in samples:
            found.append((gruppe, sid, path))
    return found


def bewerte(sample: dict | None, text: str, vokabular: dict | None = None, standard_einsatz: str | None = None) -> dict:
    if sample is None:  # Leer-Aufnahme
        return {"wer": None, "halluziniert": bool(text.strip())}
    ref, hyp = normalize(sample["text"]), normalize(text)
    row = {
        "wer": jiwer.wer(ref, hyp) if hyp else 1.0,
        # Zeichenfehlerrate ohne Leerzeichen: „Angriff Trupp“ statt „Angriffstrupp“ zählt kaum.
        "cer": min(1.0, jiwer.cer(ref.replace(" ", ""), hyp.replace(" ", ""))) if hyp else 1.0,
    }
    if terms := sample.get("terms"):
        row["begriffe"] = sum(normalize(t) in hyp for t in terms) / len(terms)
    vokabular = vokabular if vokabular is not None else load_vokabular()
    if (einsatz := sample.get("einsatz") or standard_einsatz) and einsatz in vokabular:
        begriffe = vokabular[einsatz]["begriffe"]
        im_vok = [o for o in sample.get("orte", []) if o in begriffe]
        fremd = [o for o in sample.get("orte", []) if o not in begriffe]
        verfehlt = [o for o in sample.get("orte", []) if not _enthaelt(hyp, o)]
        row |= {
            "orte_vok_n": len(im_vok), "orte_vok_ok": sum(_enthaelt(hyp, o) for o in im_vok),
            "orte_fremd_n": len(fremd), "orte_fremd_ok": sum(_enthaelt(hyp, o) for o in fremd),
            "orte_verfehlt": "; ".join(verfehlt),
            # Vokabular, das im Ergebnis steht, aber nicht gesagt wurde: verbogene Gegenproben und Phantome.
            "vok_falsch": "; ".join(b for b in begriffe if _enthaelt(hyp, b) and not _enthaelt(ref, b)),
        }
    if sample["field"] == "an":
        matches = match_funktion(text, FUNKTIONEN)
        row["an_treffer"] = bool(matches) and matches[0].name == sample["expect"]
        row["an_score"] = matches[0].score if matches else 0
        row["an_erkannt"] = matches[0].name if matches else ""
    return row


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--modell", nargs="+", default=[katalog.VORGABE], metavar="KENNUNG",
                        help="Kennungen aus dem Katalog: " + ", ".join(m.kennung for m in katalog.KATALOG))
    parser.add_argument("--audio", type=Path, default=BENCH_DIR / "audio")
    parser.add_argument("--gruppen", nargs="*", help="nur diese Gruppen (Teilstring-Match)")
    parser.add_argument("--feld", choices=["an", "inhalt"], help="nur Aufnahmen für dieses Feld")
    parser.add_argument("--ids", nargs="*", help="nur Sätze, deren ID so beginnt (z. B. or fb)")
    parser.add_argument("--vokabular", choices=VOKABULAR_MODI, default="aus", help="siehe Modulbeschreibung")
    parser.add_argument("--einsatz-fuer-alle", metavar="EINSATZ",
                        help="Sätze ohne `einsatz` diesem zuordnen (prüft, ob Vokabular die alten Sätze stört)")
    parser.add_argument("--modell-ordner", type=Path,
                        help="Ordner mit den Modellen (Standard data/models; aus einem Worktree auf den "
                             "Hauptcheckout zeigen)")
    parser.add_argument("--device", default="cpu")
    parser.add_argument("--compute-type", help="nur wenn ausdrücklich gewollt (Whisper: int8, Cohere: automatisch)")
    parser.add_argument("--threads", type=int, default=0)
    parser.add_argument("--beam", type=int, default=5)
    parser.add_argument("--ohne-prompt", action="store_true", help="ohne Feuerwehr-Vokabular (Vergleich)")
    parser.add_argument("--out", type=Path, default=BENCH_DIR / "results")
    args = parser.parse_args()

    samples = load_samples()
    vokabular = load_vokabular()
    if args.vokabular != "aus" and not vokabular:
        parser.error(f"--vokabular {args.vokabular} braucht {LOKAL_DIR / 'einsatz_vokabular.yaml'} (siehe README.md)")
    aufnahmen = finde_aufnahmen(args.audio, samples)
    if args.ids:
        aufnahmen = [a for a in aufnahmen if a[1].startswith(tuple(args.ids))]
    if args.gruppen:
        aufnahmen = [a for a in aufnahmen if any(g in a[0] for g in args.gruppen)]
    if args.feld:
        aufnahmen = [a for a in aufnahmen if a[1] in samples and samples[a[1]]["field"] == args.feld]
    if not aufnahmen:
        raise SystemExit(f"Keine Aufnahmen unter {args.audio} gefunden (erst synth.py ausführen?)")
    print(f"{len(aufnahmen)} Aufnahmen, Modelle: {', '.join(args.modell)}, Gerät: {args.device}, "
          f"CPU-Kerne: {os.cpu_count()}, Prompt: {'nein' if args.ohne_prompt else 'ja'}, "
          f"Vokabular: {args.vokabular}\n")

    # Audio einmal vorab dekodieren, damit nur die Erkennung gemessen wird.
    audio = {p: decode_audio(p.read_bytes()) for _, _, p in aufnahmen}

    args.out.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    rows = []
    einstellungen = {"stt_device": args.device, "stt_cpu_threads": args.threads, "stt_beam_size": args.beam,
                     "stt_model_dir": args.modell_ordner or PROJECT_DIR / "data" / "models",
                     "stt_local_files_only": True}
    if args.compute_type:
        einstellungen["stt_compute_type"] = args.compute_type
    for model in args.modell:
        # stt_modell ausdrücklich: MELDI_STT_MODEL schaltet den Übergang nicht ein.
        engine = fabrik.erzeuge(model, Settings(_env_file=None, stt_modell=model, **einstellungen))
        t0 = time.perf_counter()
        engine.load()
        print(f"[{model}] geladen in {time.perf_counter() - t0:.1f} s")
        tokenizer = engine._model.hf_tokenizer if katalog.finde(model).faehigkeiten.prompt else None

        def tokens(text: str | None) -> int:
            # wie faster-whisper: mit führendem Leerzeichen, ohne Sondertokens
            if not text or tokenizer is None:
                return 0
            return len(tokenizer.encode(" " + text.strip(), add_special_tokens=False).ids)

        # Aufwärmen (erste Inferenz ist langsamer)
        engine.transcribe_sync(audio[aufnahmen[0][2]], TranscribeHint(field="inhalt"))
        for i, (gruppe, sid, path) in enumerate(aufnahmen, 1):
            sample = samples.get(sid)
            field = sample["field"] if sample else "inhalt"
            hint = baue_hint(sample, field, args.vokabular, args.ohne_prompt, samples, vokabular, args.einsatz_fuer_alle)
            res = engine.transcribe_sync(audio[path], hint)
            row = {"modell": model, "gruppe": gruppe, "id": sid, "feld": field, "vokabular": args.vokabular,
                   "text": res.text, "audio_s": res.audio_seconds, "rechen_s": res.processing_seconds,
                   "prompt_tokens": tokens(hint.prompt), "hotwords_tokens": tokens(hint.hotwords),
                   **bewerte(sample, res.text, vokabular, args.einsatz_fuer_alle)}
            rows.append(row)
            if i % 25 == 0:
                print(f"  {i}/{len(aufnahmen)}")
        del engine

    with open(args.out / f"{stamp}_details.csv", "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(dict.fromkeys(k for r in rows for k in r)))
        writer.writeheader()
        writer.writerows(rows)

    report = zusammenfassung(rows, args)
    (args.out / f"{stamp}_summary.md").write_text(report, encoding="utf-8")
    print("\n" + report)
    print(f"Details: {args.out / f'{stamp}_details.csv'}")


def _mean(values) -> float | None:
    values = [v for v in values if v is not None]
    return statistics.mean(values) if values else None


def _anteil(rows: list[dict], key: str) -> str:
    n = sum(r.get(f"{key}_n", 0) for r in rows)
    return f"{sum(r.get(f'{key}_ok', 0) for r in rows) / n * 100:.0f} % ({n})" if n else "–"


def _fmt(v, pct=False) -> str:
    if v is None:
        return "–"
    return f"{v * 100:.0f} %" if pct else f"{v:.2f}"


def zusammenfassung(rows: list[dict], args) -> str:
    out = [f"# STT-Benchmark ({time.strftime('%d.%m.%Y %H:%M')})", "",
           f"Gerät: {args.device}, compute: {args.compute_type or 'automatisch'}, beam: {args.beam}, "
           f"Prompt: {'nein' if args.ohne_prompt else 'ja'}, Vokabular: {args.vokabular}, "
           f"CPU-Kerne: {os.cpu_count()}", ""]

    out += ["## Gesamt je Modell", "",
            "| Modell | WER Inhalt | CER Inhalt | Fachbegriffe | Orte im Vokabular | Orte außerhalb (B') "
            "| Vokabular fälschlich | Empfänger richtig | Halluzination (leer) | Ø Rechenzeit | Echtzeitfaktor |",
            "|---|---|---|---|---|---|---|---|---|---|---|"]
    by_model = defaultdict(list)
    for r in rows:
        by_model[r["modell"]].append(r)
    for model, rs in by_model.items():
        inhalt = [r for r in rs if r["feld"] == "inhalt" and r["wer"] is not None]
        an = [r for r in rs if "an_treffer" in r]
        leer = [r for r in rs if "halluziniert" in r]
        sprache = [r for r in rs if r["wer"] is not None]
        out.append("| {} | {} | {} | {} | {} | {} | {} | {} | {} | {} s | {} |".format(
            model,
            _fmt(_mean(r["wer"] for r in inhalt), True),
            _fmt(_mean(r["cer"] for r in inhalt), True),
            _fmt(_mean(r.get("begriffe") for r in inhalt), True),
            _anteil(rs, "orte_vok"),
            _anteil(rs, "orte_fremd"),
            sum(bool(r.get("vok_falsch")) for r in rs) if any("vok_falsch" in r for r in rs) else "–",
            _fmt(_mean(r["an_treffer"] for r in an), True),
            f"{sum(r['halluziniert'] for r in leer)}/{len(leer)}" if leer else "–",
            _fmt(_mean(r["rechen_s"] for r in sprache)),
            _fmt(_mean(r["rechen_s"] / r["audio_s"] for r in sprache if r["audio_s"])),
        ))

    tok = [r for r in rows if r.get("prompt_tokens") is not None]
    if tok:
        p, h = max(r["prompt_tokens"] for r in tok), max(r["hotwords_tokens"] for r in tok)
        warnung = " **– wird gekürzt!**" if max(p, h) > MAX_PROMPT_TOKENS else ""
        out += ["", f"Längster Prompt: {p} Tokens, längste hotwords: {h} Tokens "
                f"(je höchstens {MAX_PROMPT_TOKENS}){warnung}"]

    verfehlt = defaultdict(lambda: defaultdict(int))
    falsch = defaultdict(lambda: defaultdict(int))
    for r in rows:
        for o in filter(None, (r.get("orte_verfehlt") or "").split("; ")):
            verfehlt[o][r["modell"]] += 1
        for b in filter(None, (r.get("vok_falsch") or "").split("; ")):
            falsch[f"{r['id']}: {b}"][r["modell"]] += 1
    for titel, daten in [("Verfehlte Orte (Anzahl Aufnahmen)", verfehlt),
                         ("Vokabular fälschlich im Ergebnis (Satz: Begriff)", falsch)]:
        if daten:
            out += ["", f"## {titel}", "", "| | " + " | ".join(by_model) + " |", "|---" * (len(by_model) + 1) + "|"]
            for k in sorted(daten, key=lambda k: -sum(daten[k].values())):
                out.append(f"| {k} | " + " | ".join(str(daten[k].get(m, 0)) for m in by_model) + " |")

    out += ["", "## WER Inhalt je Aufnahmebedingung", ""]
    gruppen = sorted({r["gruppe"] for r in rows if r["wer"] is not None})
    out += ["| Modell | " + " | ".join(gruppen) + " |", "|---" * (len(gruppen) + 1) + "|"]
    for model, rs in by_model.items():
        cells = [_fmt(_mean(r["wer"] for r in rs if r["gruppe"] == g and r["feld"] == "inhalt"), True) for g in gruppen]
        out.append(f"| {model} | " + " | ".join(cells) + " |")

    out += ["", "_WER = Wortfehlerrate, CER = Zeichenfehlerrate ohne Leerzeichen (0 % = perfekt). "
            "Echtzeitfaktor < 1 = schneller als die Aufnahme lang ist. Orte: Anteil richtig erkannter Namen "
            "(ganzes Wort), in Klammern die Anzahl. B' = Ort nicht im Vokabular seines Einsatzes. "
            "Vokabular fälschlich: Aufnahmen, in deren Ergebnis ein Vokabular-Eintrag steht, der nicht gesagt wurde._",
            ""]
    return "\n".join(out)


if __name__ == "__main__":
    main()
