"""Vorleseblatt für echte Aufnahmen: die Testsätze mit ID als Markdown, zum Ausdrucken oder am Handy.

Aufruf (aus backend/):

    uv run python ../tools/stt_bench/vorlesen.py or fb > vorlesen.md
"""

import argparse

from common import load_samples


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("ids", nargs="*", help="nur Sätze, deren ID so beginnt (z. B. or fb)")
    args = parser.parse_args()

    samples = [s for s in load_samples().values() if not args.ids or s["id"].startswith(tuple(args.ids))]
    print("# Testsätze zum Einsprechen\n")
    print("Normal sprechen wie am Funk, Zahlen als Wort. Pro Satz eine Aufnahme im Feld „Inhalt“ bzw. „An“.\n")
    for s in samples:
        print(f"- **{s['id']}** ({s['field']}): {s['text']}")


if __name__ == "__main__":
    main()
