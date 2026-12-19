"""Katalog der Spracherkennungsmodelle. Ein Eintrag je Modell, mit gepinnter Revision und Prüfsummen der Gewichte.

Die Pins pflegt Dependabot nicht. Ohne Pin könnte ein Update im Hub das Verhalten im Einsatz ändern."""

from dataclasses import dataclass, field
from pathlib import Path

from app.stt.base import Faehigkeiten

VORGABE = "whisper-turbo"


@dataclass(frozen=True)
class Modell:
    kennung: str
    anzeigename: str
    beschreibung: str
    engine: str  # Name der Engine-Datei in app/stt/engines/
    repo: str  # Hub-Repository
    revision: str  # Commit im Hub (40 Hex-Zeichen)
    sha256: dict[str, str]  # Gewichtsdatei -> SHA-256
    download_mb: int
    ram_mb: int
    faehigkeiten: Faehigkeiten
    bisheriger_name: str | None = None  # Name in Technik, Detail und Audit, falls abweichend vom Repo (bleibt gleich)
    extra: str | None = None  # nötiges Extra in pyproject.toml, None = im Grundpaket
    allow_patterns: tuple[str, ...] = field(default_factory=tuple)


KATALOG: tuple[Modell, ...] = (
    Modell(
        kennung="whisper-turbo",
        anzeigename="Whisper large-v3-turbo",
        beschreibung="Versteht Funktionsnamen und Feuerwehrkürzel am besten, weil er Vokabular als Hinweis annimmt.",
        engine="whisper",
        # faster-whisper bildet "large-v3-turbo" auf dieses Repository ab (faster_whisper.utils._MODELS)
        repo="mobiuslabsgmbh/faster-whisper-large-v3-turbo",
        bisheriger_name="large-v3-turbo",
        revision="0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf",
        sha256={"model.bin": "e76620f83d5f5b69efd3d87e3dc180c1bd21df9fbebacfd4335e5e1efcc018da"},
        download_mb=1_620,
        ram_mb=2_000,
        faehigkeiten=Faehigkeiten(prompt=True, hotwords=True, segmente=True),
        # dieselben Dateien wie faster_whisper.utils.download_model
        allow_patterns=("config.json", "preprocessor_config.json", "model.bin", "tokenizer.json", "vocabulary.*"),
    ),
)


def finde(kennung: str) -> Modell | None:
    return next((m for m in KATALOG if m.kennung == kennung), None)


def vorhanden(kennung: str, models_dir: Path) -> bool:
    """Liegt der gepinnte Snapshot mit allen Dateien im Modellordner? Prüft nicht die Prüfsumme."""
    modell = finde(kennung)
    if modell is None:
        return False
    snapshot = models_dir / ("models--" + modell.repo.replace("/", "--")) / "snapshots" / modell.revision
    return all((snapshot / datei).exists() for datei in modell.sha256)
