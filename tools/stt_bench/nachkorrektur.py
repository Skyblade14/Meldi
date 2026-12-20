"""Phonetische Nachkorrektur von Ortsnamen (Messplan Schritt 4, Variante C).

Ersetzt Wortfolgen im erkannten Text durch einen Namen aus einer Liste, wenn sie gleich klingen (Kölner Phonetik)
und ähnlich geschrieben sind. Lieber nichts ändern als falsch: Ersetzt wird nur bei eindeutigem Kandidaten, nie
Füllwörter oder Fachbegriffe.

Ohne neue Erkennung messen, auf den Texten einer details.csv von run.py (aus backend/):

    uv run python ../tools/stt_bench/nachkorrektur.py <details.csv> --liste ortsliste|einsatz|beide
"""

import argparse
import re
from dataclasses import dataclass
from pathlib import Path

from rapidfuzz import fuzz

from common import LOKAL_DIR

from app.stt.vocabulary import FACHBEGRIFFE  # noqa: E402

# Kurze, häufige Wörter: dürfen nie Teil einer Ersetzung sein, außer der Name beginnt bzw. endet genauso („Am Rain“).
FUELLWOERTER = {
    "am", "an", "auf", "aus", "bei", "bis", "da", "das", "dem", "den", "der", "des", "die", "ein", "eine", "einen",
    "einer", "im", "in", "ist", "mit", "nach", "nicht", "noch", "über", "um", "und", "vom", "von", "vor", "wird",
    "zu", "zum", "zur", "ab", "ecke", "richtung", "straße", "weg", "sind", "es", "er", "sie", "wir", "hier", "dort",
}
MIN_AEHNLICHKEIT = 75  # rapidfuzz.ratio der Schreibweise, 0–100
MIN_ABSTAND = 5  # zum zweitbesten Kandidaten
MAX_FENSTER = 3

_CODE = {**dict.fromkeys("aeijouyäöü", "0"), "b": "1", "f": "3", "v": "3", "w": "3", **dict.fromkeys("gkq", "4"),
         "l": "5", "m": "6", "n": "6", "r": "7", "s": "8", "z": "8", "ß": "8"}


def koelner_phonetik(wort: str) -> str:
    """Kölner Phonetik (Postel 1969). Gleich klingende deutsche Wörter bekommen denselben Code."""
    w = [c for c in wort.lower() if c.isalpha()]
    roh = []
    for i, c in enumerate(w):
        vor = w[i - 1] if i else ""
        nach = w[i + 1] if i + 1 < len(w) else ""
        if c == "h":
            code = ""
        elif c == "p":
            code = "3" if nach == "h" else "1"
        elif c in "dt":
            code = "8" if nach in ("c", "s", "z", "ß") else "2"
        elif c == "c":
            if i == 0:
                code = "4" if nach in "ahkloqrux" and nach else "8"
            else:
                code = "4" if nach in "ahkoqux" and nach and vor not in ("s", "z") else "8"
        elif c == "x":
            code = "8" if vor in ("c", "k", "q") and vor else "48"
        else:
            code = _CODE.get(c, "")
        roh.append(code)
    ziffern = "".join(roh)
    out = []
    for z in ziffern:
        if not out or out[-1] != z:
            out.append(z)
    return out[0] + "".join(z for z in out[1:] if z != "0") if out else ""


@dataclass
class Ersetzung:
    alt: str
    neu: str
    score: float


_WORT = re.compile(r"[\wäöüÄÖÜß]+(?:-[\wäöüÄÖÜß]+)*")


def korrigiere(text: str, namen: list[str]) -> tuple[str, list[Ersetzung]]:
    """→ (korrigierter Text, Ersetzungen)."""
    eintraege = [(n, koelner_phonetik(n), n.lower()) for n in dict.fromkeys(namen)]
    bekannt = {n.lower() for n in namen}
    geschuetzt = {b.lower() for b in FACHBEGRIFFE}
    woerter = list(_WORT.finditer(text))

    kandidaten = []  # (score, start, ende, name)
    for i in range(len(woerter)):
        for n in range(1, MAX_FENSTER + 1):
            if i + n > len(woerter):
                break
            fenster = [m.group() for m in woerter[i:i + n]]
            roh = " ".join(fenster)
            klein = roh.lower()
            if klein in bekannt or any(f.lower() in geschuetzt for f in fenster):
                continue
            treffer = []
            for name, code, name_klein in eintraege:
                teile = name_klein.split()
                # Füllwörter am Rand nur, wenn der Name selbst so beginnt bzw. endet.
                if fenster[0].lower() in FUELLWOERTER and fenster[0].lower() != teile[0]:
                    continue
                if fenster[-1].lower() in FUELLWOERTER and fenster[-1].lower() != teile[-1]:
                    continue
                if n == 1 and klein in FUELLWOERTER:
                    continue
                if koelner_phonetik(roh) != code:
                    continue
                score = fuzz.ratio(klein, name_klein)
                if score >= MIN_AEHNLICHKEIT:
                    treffer.append((score, name))
            if not treffer:
                continue
            treffer.sort(reverse=True)
            if len(treffer) > 1 and treffer[0][0] - treffer[1][0] < MIN_ABSTAND:
                continue  # nicht eindeutig
            kandidaten.append((treffer[0][0], woerter[i].start(), woerter[i + n - 1].end(), treffer[0][1]))

    # Bekannte Namen im Text schützen: deren Wörter nie überschreiben.
    belegt = [(m.start(), m.end()) for name in bekannt
              for m in re.finditer(rf"(?<!\w){re.escape(name)}(?!\w)", text, re.IGNORECASE)]
    gewaehlt = []
    for score, start, ende, name in sorted(kandidaten, reverse=True):
        if any(start < e and s < ende for s, e in belegt):
            continue
        belegt.append((start, ende))
        gewaehlt.append((start, ende, name, score))

    ersetzungen = []
    for start, ende, name, score in sorted(gewaehlt, reverse=True):
        ersetzungen.append(Ersetzung(text[start:ende], name, score))
        text = text[:start] + name + text[ende:]
    return text, ersetzungen[::-1]


def lade_ortsliste(pfad: Path = LOKAL_DIR / "ortsliste.txt") -> list[str]:
    return [z.strip() for z in pfad.read_text(encoding="utf-8").splitlines() if z.strip() and not z.startswith("#")]


def main() -> None:
    import csv
    from types import SimpleNamespace

    import run

    parser = argparse.ArgumentParser()
    parser.add_argument("csv", type=Path, help="details.csv von run.py")
    parser.add_argument("--liste", choices=["ortsliste", "einsatz", "beide"], default="ortsliste")
    parser.add_argument("--einsatz-fuer-alle", metavar="EINSATZ")
    args = parser.parse_args()

    if args.liste != "einsatz" and not (LOKAL_DIR / "ortsliste.txt").exists():
        parser.error(f"--liste {args.liste} braucht {LOKAL_DIR / 'ortsliste.txt'} (siehe README.md)")
    samples, vokabular = run.load_samples(), run.load_vokabular()
    if args.liste != "ortsliste" and not vokabular:
        parser.error(f"--liste {args.liste} braucht {LOKAL_DIR / 'einsatz_vokabular.yaml'} (siehe README.md)")
    ortsliste = lade_ortsliste() if args.liste != "einsatz" else []
    rows = []
    with open(args.csv, encoding="utf-8") as f:
        for r in csv.DictReader(f):
            sample = samples.get(r["id"])
            for k in ("audio_s", "rechen_s"):
                r[k] = float(r[k])
            text, ersetzungen = r["text"], []
            einsatz = (sample.get("einsatz") or args.einsatz_fuer_alle) if sample else None
            if sample and r["feld"] == "inhalt":
                namen = [] if args.liste == "einsatz" else list(ortsliste)
                if args.liste != "ortsliste" and einsatz:
                    namen += vokabular[einsatz]["begriffe"]
                text, ersetzungen = korrigiere(text, namen)
            neu = {"modell": r["modell"], "gruppe": r["gruppe"], "id": r["id"], "feld": r["feld"], "text": text,
                   "audio_s": r["audio_s"], "rechen_s": r["rechen_s"],
                   **run.bewerte(sample, text, vokabular, args.einsatz_fuer_alle)}
            if sample:
                ref = run.normalize(sample["text"])
                neu["nk_n"] = len(ersetzungen)
                # Fehlkorrektur: der eingesetzte Name wurde gar nicht gesagt.
                falsch = [e for e in ersetzungen if not run._enthaelt(ref, e.neu)]
                neu["nk_falsch"] = len(falsch)
                neu["nk_liste"] = "; ".join(f"{e.alt} → {e.neu}" for e in ersetzungen)
            rows.append(neu)

    meta = SimpleNamespace(device="–", compute_type="–", beam="–", ohne_prompt=False,
                           vokabular=f"{args.csv.name}, Nachkorrektur {args.liste}")
    print(run.zusammenfassung(rows, meta))
    print(f"Ersetzungen: {sum(r.get('nk_n', 0) for r in rows)}, davon falsch: {sum(r.get('nk_falsch', 0) for r in rows)}")
    for r in rows:
        if r.get("nk_liste"):
            print(f"  {'FALSCH ' if r['nk_falsch'] else ''}{r['gruppe']}/{r['id']}: {r['nk_liste']}")


if __name__ == "__main__":
    main()
