"""Katalog der Spracherkennungsmodelle. Ein Eintrag je Modell, mit gepinnter Revision und Prüfsummen der Gewichte.

Die Pins pflegt Dependabot nicht. Ohne Pin könnte ein Update im Hub das Verhalten im Einsatz ändern."""

from dataclasses import dataclass, field
from pathlib import Path

from app.stt.base import Faehigkeiten

VORGABE = "cohere-2-nano"  # seit dem Startfenster mit Download (Entscheidung 19.12.2026), vorher whisper-turbo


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

# Ohne fp8_scales.safetensors (nur für fp8-Betrieb auf GPUs), Beispiele und Tests
COHERE_DATEIEN = (
    "config.json", "generation_config.json", "model.safetensors", "processor_config.json", "special_tokens_map.json",
    "tokenizer.json", "tokenizer_config.json", "chat_template.jinja", "alignment_tokenizer/*",
)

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
    Modell(
        kennung="cohere-2",
        anzeigename="Cohere Transcribe 2.0",
        beschreibung=(
            "Erkennt Sätze und Ortsnamen genauer als Whisper, kennt aber keine Feuerwehrkürzel (z. B. RTW, C-Rohr). "
            "Braucht viel Arbeitsspeicher."
        ),
        engine="cohere",
        repo="CohereLabs/cohere-transcribe-2.0",
        revision="e7a14c47621a0b2f905fe22e42f601ac0e218201",
        sha256={"model.safetensors": "fa297096a0ca09110b7d21c89a8987ed5e8bfbd377809221dd45f0da11319e30"},
        download_mb=4_300,
        ram_mb=8_600,  # float32
        faehigkeiten=Faehigkeiten(prompt=False, hotwords=False, segmente=False),
        extra="cohere",
        allow_patterns=COHERE_DATEIEN,
    ),
    Modell(
        kennung="cohere-2-nano",
        anzeigename="Cohere Transcribe 2.0 Nano",
        beschreibung=(
            "Klein und schnell, genauer als Whisper bei ganzen Sätzen, kennt aber keine Feuerwehrkürzel "
            "(z. B. RTW, C-Rohr)."
        ),
        engine="cohere",
        repo="CohereLabs/cohere-transcribe-2.0-nano",
        revision="d99838e261282b5198596c33d7a106ca66230ff0",
        sha256={"model.safetensors": "4b59b6cec716eb988ac7e2e519293d42c5ddd6c615f58914849508f6d2bedc14"},
        download_mb=920,
        ram_mb=2_000,  # float32
        faehigkeiten=Faehigkeiten(prompt=False, hotwords=False, segmente=False),
        extra="cohere",
        allow_patterns=COHERE_DATEIEN,
    ),
)


def finde(kennung: str) -> Modell | None:
    return next((m for m in KATALOG if m.kennung == kennung), None)


def anzeigename_fuer(modellname: str) -> str | None:
    """Anzeigename zu dem Namen, den eine Engine meldet (`model_name`: Repo mit Revision, bei Whisper der bisherige
    Name oder das Repo). None, wenn der Katalog das Modell nicht kennt, etwa bei einem eigenen Whisper-Pfad."""
    for m in KATALOG:
        if modellname in (f"{m.repo}@{m.revision[:12]}", m.bisheriger_name, m.repo):
            return m.anzeigename
    return None


def vorhanden(kennung: str, models_dir: Path) -> bool:
    """Liegt der gepinnte Snapshot vollständig im Modellordner? Geprüft werden die Gewichte und alle Dateien aus
    `allow_patterns` (bei Mustern wie `alignment_tokenizer/*` muss der Ordner Dateien enthalten). Nicht die Prüfsumme."""
    modell = finde(kennung)
    if modell is None:
        return False
    snapshot = models_dir / ("models--" + modell.repo.replace("/", "--")) / "snapshots" / modell.revision
    if not all((snapshot / datei).exists() for datei in modell.sha256):
        return False
    for muster in modell.allow_patterns:
        if "*" not in muster:
            if not (snapshot / muster).exists():
                return False
        elif "/" in muster and not any((snapshot / muster.rpartition("/")[0]).glob(muster.rpartition("/")[2])):
            return False
    return True
