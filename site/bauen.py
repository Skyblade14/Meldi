"""Baut die Projektseite nach _site/: Landingpage aus site/, Nutzerdoku per MkDocs nach _site/doku/.

Aus dem Projektordner:
    uv run --no-project --with-requirements site/requirements.txt python site/bauen.py
"""

import re
import shutil
import subprocess
import sys
from pathlib import Path

WURZEL = Path(__file__).resolve().parent.parent
ZIEL = WURZEL / "_site"
DOKU = WURZEL / "site" / "doku"
QUELLE = DOKU / "quelle"
GITHUB = "https://github.com/Skyblade14/Meldi/blob/main/"

LANDINGPAGE = [
    "site/index.html",
    "site/style.css",
    "site/sitemap.xml",
    "docs/logo/meldi.svg",
    "docs/logo/meldi-dunkel.svg",
]

# Nur diese Dateien kommen in die Doku (Pfad im Repo → Name dort). Pläne und interne Notizen bleiben draußen,
# Links darauf zeigen auf GitHub.
SEITEN = {
    "site/doku/start.md": "index.md",
    "docs/betrieb.md": "betrieb.md",
    "site/doku/eigener-proxy.md": "eigener-proxy.md",
    "CHANGELOG.md": "aenderungen.md",
}

MD_LINK = re.compile(r"\]\((?!https?://|#|mailto:)([^)\s#]+)(#[^)\s]*)?\)")


def links_umschreiben(text: str, quelle: str) -> str:
    def ersetze(m: re.Match[str]) -> str:
        ziel = (WURZEL / quelle).parent.joinpath(m.group(1)).resolve()
        try:
            pfad = ziel.relative_to(WURZEL).as_posix()
        except ValueError:
            sys.exit(f"{quelle}: Link zeigt aus dem Repository heraus: {m.group(1)}")
        anker = m.group(2) or ""
        if pfad in SEITEN:
            return f"]({SEITEN[pfad]}{anker})"
        art = "tree" if ziel.is_dir() else "blob"
        return f"]({GITHUB.replace('/blob/', f'/{art}/')}{pfad}{anker})"

    return MD_LINK.sub(ersetze, text)


# Alles, was der Browser beim Anzeigen nachlädt. Gewöhnliche Links (<a href>) zählen nicht.
NACHLADEN = [
    re.compile(r"<(?:script|img|iframe|source|audio|video)\b[^>]*\s(?:src|srcset)\s*=\s*[\"']?(?:https?:)?//", re.I),
    re.compile(
        r"<link\b(?=[^>]*\brel\s*=\s*[\"']?(?:stylesheet|preload|preconnect|prefetch|dns-prefetch|modulepreload|icon|manifest))"
        r"[^>]*\bhref\s*=\s*[\"']?(?:https?:)?//",
        re.I,
    ),
    re.compile(r"(?:url\(|@import)\s*[\"']?(?:https?:)?//", re.I),
]


def fremde_ressourcen(ordner: Path) -> list[str]:
    funde = []
    for datei in sorted(ordner.rglob("*")):
        if datei.suffix not in {".html", ".css"}:
            continue
        text = datei.read_text(encoding="utf-8", errors="replace")
        for muster in NACHLADEN:
            for m in muster.finditer(text):
                zeile = text.count("\n", 0, m.start()) + 1
                funde.append(f"{datei.relative_to(ordner)}:{zeile}")
    return funde


def main() -> None:
    shutil.rmtree(ZIEL, ignore_errors=True)
    ZIEL.mkdir()
    for datei in LANDINGPAGE:
        shutil.copy2(WURZEL / datei, ZIEL)

    shutil.rmtree(QUELLE, ignore_errors=True)
    QUELLE.mkdir()
    for quelle, name in SEITEN.items():
        text = (WURZEL / quelle).read_text(encoding="utf-8")
        (QUELLE / name).write_text(links_umschreiben(text, quelle), encoding="utf-8")
    shutil.copy2(WURZEL / "frontend" / "public" / "icon.svg", QUELLE)
    shutil.copy2(DOKU / "meldi.css", QUELLE)

    subprocess.run([sys.executable, "-m", "mkdocs", "build", "--config-file", str(DOKU / "mkdocs.yml")], check=True)

    # Wie die App: Die Seite lädt nichts von fremden Servern.
    if funde := fremde_ressourcen(ZIEL):
        sys.exit("Fremde Ressourcen in der gebauten Seite:\n  " + "\n  ".join(funde))
    print(f"Fertig: {ZIEL}")


if __name__ == "__main__":
    main()
