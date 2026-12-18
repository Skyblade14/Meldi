"""Root-Zertifikat der lokalen CA, das Handys einmalig installieren (siehe docs/plan-verbindung.md)."""

import hashlib
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from cryptography import x509
from cryptography.hazmat.primitives import serialization

# Ein Root-Zertifikat ist wenige KB groß. Alles darüber ist nicht das, was hier ausgeliefert werden soll.
MAX_BYTES = 64 * 1024


class KeinZertifikat(Exception):
    """Es gibt (noch) nichts auszuliefern. Der Text geht als Fehlermeldung an den Client."""


@dataclass(frozen=True)
class RootZertifikat:
    daten: bytes  # genau die Datei, wie Caddy sie abgelegt hat (PEM)
    fingerabdruck: str  # SHA-256 über die DER-Form, z.B. 07:D8:B8:...


def fingerabdruck_von(zertifikat: x509.Certificate) -> str:
    digest = hashlib.sha256(zertifikat.public_bytes(serialization.Encoding.DER)).hexdigest().upper()
    return ":".join(digest[i : i + 2] for i in range(0, len(digest), 2))


def lade_root(ca_root: str) -> RootZertifikat:
    """Liest bei jedem Aufruf neu, denn Caddy legt die Datei erst nach dem Serverstart an.

    Der Pfad kommt ausschließlich aus der Einstellung, nie aus einer Anfrage. Nur ein lesbares Zertifikat wird
    ausgeliefert: Zeigt die Einstellung versehentlich auf einen Schlüssel, kommt er nie heraus.
    """
    if not ca_root.strip():
        raise KeinZertifikat("Kein lokales Zertifikat. Meldi läuft mit deSEC.")
    pfad = Path(ca_root)
    try:
        if pfad.stat().st_size > MAX_BYTES:
            raise KeinZertifikat("Zertifikat noch nicht erzeugt.")
        daten = pfad.read_bytes()
        zertifikat = x509.load_pem_x509_certificate(daten)
    except (OSError, ValueError) as fehler:
        raise KeinZertifikat("Zertifikat noch nicht erzeugt.") from fehler
    return RootZertifikat(daten=daten, fingerabdruck=fingerabdruck_von(zertifikat))


def anleitung_link(basis: str) -> str:
    """Die Seite mit dem Root-Zertifikat, per HTTP: Vor der Installation vertraut das Handy dem HTTPS noch nicht.

    Ohne Port, denn Caddy gibt `/zertifikat` nur auf Port 80 frei (`deploy/Caddyfile`).
    """
    host = urlsplit(basis).hostname or ""
    return f"http://{f'[{host}]' if ':' in host else host}/zertifikat"
