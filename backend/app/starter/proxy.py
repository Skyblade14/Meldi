"""Einstellungen für den Server hinter dem Reverse Proxy, ohne Oberfläche.

Meldi spricht nur HTTP, HTTPS macht ein Reverse Proxy des Betreibers. Die Werte stehen in `einstellungen.json` im
Datenordner, die Adresse für die Handys trägt das Startfenster dort ein, siehe `docs/betrieb.md`.
"""

import ipaddress
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from app.starter.einstellungen import lese_einstellungen

VORGABE_LAUSCHADRESSE = "127.0.0.1"
VORGABE_PORT = 8000
VORGABE_PROXY_ADRESSEN = ("127.0.0.1",)
MIN_PRAEFIX = {4: 8, 6: 32}  # weitere Netze glaubten die Kopfzeilen praktisch jedem

ADRESSE_FEHLT = (
    "Die Adresse für Handys fehlt. Im Startfenster eintragen, z. B. https://meldi.beispiel.org. "
    "Bis dahin gibt es keine QR-Codes."
)
ADRESSE_HTTP = (
    "Die Adresse beginnt mit http://. Handys bekommen darüber keine Sitzung (das Cookie gilt nur über HTTPS), die "
    "QR-Links funktionieren nicht. TLS am Proxy einrichten und https:// eintragen."
)
BROWSER_OHNE_SITZUNG = (
    "»Im Browser öffnen« geht ohne Adresse nach {ziel}. Darüber gibt es keine Sitzung (das Cookie gilt nur über HTTPS)."
)
QR_FEHLT = (
    "QR-Codes gibt es erst, wenn die Adresse eingestellt ist (siehe gelber Hinweis). Bis dahin zeigt »Zugang« keine."
)


class ProxyFehler(ValueError):
    """Ein Wert in `einstellungen.json` oder im Adressfeld ist unbrauchbar. Die Meldung steht dem Betreiber im Startfenster."""


@dataclass(frozen=True)
class EigenerProxy:
    adresse: str = ""  # öffentliche Adresse ohne Schrägstrich am Ende, leer solange sie fehlt
    lauschadresse: str = VORGABE_LAUSCHADRESSE
    port: int = VORGABE_PORT
    proxy_adressen: tuple[str, ...] = VORGABE_PROXY_ADRESSEN

    @property
    def _ip(self) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
        return ipaddress.ip_address(self.lauschadresse)

    @property
    def loopback(self) -> bool:
        return self._ip.is_loopback

    @property
    def _ziel(self) -> str:
        """Wie sich das Startfenster mit dem Server verbindet: `0.0.0.0` und `::` sind keine Ziele."""
        ip = self._ip
        if ip.is_unspecified:
            ip = ipaddress.ip_address("::1" if ip.version == 6 else "127.0.0.1")
        return f"[{ip}]" if ip.version == 6 else str(ip)

    @property
    def server_url(self) -> str:
        return f"http://{self._ziel}:{self.port}"

    @property
    def lokale_adresse(self) -> str:
        """Wohin „Im Browser öffnen“ geht. `localhost` gilt im Browser als sicherer Kontext.

        Lauscht Meldi auf einer LAN-Adresse, wäre `http://<LAN-Adresse>` kein sicherer Kontext, und das Cookie der Sitzung
        (nur über HTTPS) käme nicht an. Dann geht es über die öffentliche Adresse, falls es sie gibt.
        """
        if not (self.loopback or self._ip.is_unspecified) and self.adresse:
            return f"{self.adresse}/"
        ziel = "localhost" if self._ziel == "127.0.0.1" else self._ziel
        return f"http://{ziel}:{self.port}/"

    @property
    def zeile(self) -> tuple[str, bool]:
        """Text für die Betriebsansicht und ob er gelb ist."""
        text = f"Meldi lauscht auf {self.lauschadresse}:{self.port}"
        return (text, bool(self.hinweise))

    @property
    def hinweise(self) -> list[str]:
        """Gelbe Hinweise, solange sie zutreffen."""
        hinweise = []
        if not self.adresse:
            hinweise.append(ADRESSE_FEHLT)
        elif self.adresse.startswith("http://"):
            hinweise.append(ADRESSE_HTTP)
        if not self.loopback:
            hinweise.append(
                f"Meldi lauscht auf {self.lauschadresse}:{self.port}, nicht nur lokal. Zwischen Proxy und Meldi läuft "
                f"alles unverschlüsselt, auch Zugangscodes und Aufnahmen. Nur in einem vertrauenswürdigen Netz "
                f"betreiben, und die Firewall soll Port {self.port} nur vom Proxy zulassen."
            )
            if not self.adresse and not self._ip.is_unspecified:
                hinweise.append(BROWSER_OHNE_SITZUNG.format(ziel=self.lokale_adresse))
        return hinweise


def pruefe_adresse(wert: object) -> str:
    """Die Adresse ohne Schrägstrich am Ende, leer bei keiner Angabe. `ProxyFehler`, wenn sie unbrauchbar ist."""
    if wert is None:
        return ""
    fehler = ProxyFehler(
        "adresse: Erwartet wird eine Adresse wie https://meldi.beispiel.org, ohne Pfad und ohne Benutzerangaben."
    )
    if not isinstance(wert, str):
        raise fehler
    wert = wert.strip().rstrip("/")
    if not wert:
        return ""
    if any(z.isspace() or z in "#?" for z in wert):  # sonst kaputte QR-Links
        raise fehler
    try:
        teile = urlsplit(wert)
        teile.port  # noqa: B018 - löst bei einem ungültigen Port einen ValueError aus
    except ValueError:
        raise fehler from None
    if teile.scheme not in ("http", "https") or not teile.hostname or teile.path or teile.query or teile.fragment:
        raise fehler
    if "@" in teile.netloc:  # Benutzer und Kennwort gehörten nie in einen Link, der auf Papier und in QR-Codes landet
        raise fehler
    return teile.scheme + wert[len(teile.scheme):]  # das Schema klein, `HTTP://x` ist sonst kein `http://`


def _lauschadresse(wert: object) -> str:
    if wert is None:
        return VORGABE_LAUSCHADRESSE
    if wert == "localhost":
        return VORGABE_LAUSCHADRESSE
    try:
        if not isinstance(wert, str):
            raise ValueError  # ip_address(5) wäre sonst 0.0.0.5
        return str(ipaddress.ip_address(wert.strip()))
    except ValueError:
        raise ProxyFehler("lauschadresse: Erwartet wird eine IP-Adresse wie 127.0.0.1.") from None


def _port(wert: object) -> int:
    if wert is None:
        return VORGABE_PORT
    if isinstance(wert, bool) or not isinstance(wert, int) or not 1 <= wert <= 65535:
        raise ProxyFehler("port: Erwartet wird eine Zahl von 1 bis 65535.")
    return wert


def _proxy_adressen(wert: object) -> tuple[str, ...]:
    if wert is None:
        return VORGABE_PROXY_ADRESSEN
    if not isinstance(wert, list) or not wert or not all(isinstance(a, str) for a in wert):
        raise ProxyFehler("proxy_adressen: Erwartet wird eine Liste von IP-Adressen, z. B. [\"192.168.8.2\"].")
    ergebnis = []
    for eintrag in wert:
        eintrag = eintrag.strip()
        # Mit * glaubte Meldi die Proxy-Kopfzeilen jedem Absender und könnte sich über X-Forwarded-For täuschen lassen.
        if eintrag == "*":
            raise ProxyFehler(
                "proxy_adressen: »*« ist nicht erlaubt. Hier gehören nur die Adressen des Proxys hin, denen Meldi "
                "die Kopfzeilen X-Forwarded-* glauben darf."
            )
        try:
            netz = ipaddress.ip_network(eintrag, strict=False)
        except ValueError:
            raise ProxyFehler(f"proxy_adressen: »{eintrag}« ist keine IP-Adresse oder kein Netz.") from None
        if netz.prefixlen < MIN_PRAEFIX[netz.version]:
            raise ProxyFehler(
                f"proxy_adressen: »{eintrag}« ist zu weit und nicht erlaubt (mindestens /{MIN_PRAEFIX[4]} bei IPv4, "
                f"/{MIN_PRAEFIX[6]} bei IPv6). Besser nur die Adresse des Proxys eintragen."
            )
        # Normalisiert weitergeben: uvicorn liest Netze streng und glaubte bei „192.168.8.2/24“ sonst nie einem Proxy.
        ergebnis.append(str(netz.network_address) if "/" not in eintrag else str(netz))
    return tuple(ergebnis)


def lade(data_dir: Path) -> EigenerProxy:
    """Liest die Einstellungen. Fehlt die Datei oder ist sie nicht lesbar, gelten die Vorgaben. Ein unbrauchbarer Wert dagegen ist ein `ProxyFehler`: Still zu raten wäre hier gefährlich."""
    daten = lese_einstellungen(data_dir)
    try:
        return EigenerProxy(
            adresse=pruefe_adresse(daten.get("adresse")),
            lauschadresse=_lauschadresse(daten.get("lauschadresse")),
            port=_port(daten.get("port")),
            proxy_adressen=_proxy_adressen(daten.get("proxy_adressen")),
        )
    except ProxyFehler as exc:
        raise ProxyFehler(f"einstellungen.json im Datenordner: {exc}") from None


def lade_adresse_text(data_dir: Path) -> str:
    """Die gespeicherte Adresse für das Eingabefeld, leer ohne Datei oder bei einem unbrauchbaren Wert."""
    try:
        return pruefe_adresse(lese_einstellungen(data_dir).get("adresse"))
    except ProxyFehler:
        return ""
