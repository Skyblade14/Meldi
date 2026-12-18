# Eigener Reverse Proxy

Meldi bringt einen HTTPS-Vorbau mit (Caddy mit Zertifikat über deSEC oder einer lokalen Zertifizierungsstelle, siehe
[Betrieb und Installation](../../docs/betrieb.md)). Wer schon einen Proxy betreibt, etwa Caddy, nginx, Traefik oder den Proxy einer
NAS, kann Meldi ohne den Vorbau betreiben. Dann übernimmt dieser Proxy TLS.

## Schnittstelle

Meldi lauscht per HTTP auf `127.0.0.1:8000`. Der Proxy muss Folgendes leisten:

- TLS übernehmen und die Verbindung zu den Handys verschlüsseln.
- Den Host-Header unverändert an Meldi weitergeben. Die Sicherheitsrichtlinie (CSP) baut darauf auf.
- `X-Forwarded-Proto` (`https`) und `X-Forwarded-For` setzen.
- WebSocket-Upgrades durchlassen, für den Live-Kanal unter `/api/ws`.
- Uploads bis 12 MB annehmen. Aufnahmen und Fotos von den Handys brauchen das.

Ein Beispiel für nginx liegt unter [`deploy/beispiele/nginx.conf`](../../deploy/beispiele/nginx.conf). Traefik
reicht Host-Header und Forwarded-Header in der Grundeinstellung ebenfalls weiter. Das Upload-Limit ist dort gesondert
einzustellen.

## Wann läuft Meldi ohne Vorbau?

Meldi startet den mitgelieferten Vorbau (Caddy) immer dann, wenn es ihn findet: als `deploy/bin/caddy.exe` bzw.
`deploy/bin/caddy` im Meldi-Ordner oder als `caddy` im `PATH`. Nur wenn beides fehlt, läuft Meldi ohne Vorbau und gelten
die Einstellungen unten.

!!! warning "Ein eigener Caddy im PATH"
    Liegt auf dem ELW-Rechner ein eigener Caddy im `PATH`, startet Meldi **diesen** mit seiner eigenen Konfiguration und
    nicht den Betrieb ohne Vorbau. Das Paket „nur-http“ ohne mitgelieferten Caddy gibt es noch nicht. Bis dahin lässt sich
    der eigene Caddy nur auf einem anderen Gerät betreiben, auf dem Meldi nicht läuft.

## Einstellungen

Ohne den mitgelieferten Vorbau liest Meldi die Einstellungen aus `data/einstellungen.json` im Datenordner. Die Datei
ist optional, es gelten dann die Vorgaben. Ist die Datei nicht lesbar oder kein JSON, gelten ebenfalls die Vorgaben.
Ein einzelner unbrauchbarer Wert dagegen bricht den Start ab. Das Startfenster nennt dann den Schlüssel und was
erwartet wird. Mit dem Vorbau werden alle Schlüssel hier ignoriert.

| Schlüssel | Bedeutung | Vorgabe |
|---|---|---|
| `adresse` | Öffentliche Adresse, unter der die Handys Meldi erreichen, z. B. `https://meldi.example.org`. Ohne Pfad und ohne Benutzerangaben, ein Port ist erlaubt. Fehlt sie, zeigt das Startfenster einen gelben Hinweis, und Meldi gibt keine QR-Codes aus: Auch die Seite „Zugang“ im ELW zeigt dann statt der Codes einen Hinweis und nichts zum Drucken, „Code ersetzen“ geht weiter. Die Links zeigten sonst auf `localhost` und taugten für Handys nicht. Mit `http://` gibt es einen gelben Hinweis: Handys bekommen darüber keine Sitzung. | keine |
| `lauschadresse` | IP-Adresse (oder `localhost`), auf der Meldi lauscht | `127.0.0.1` |
| `port` | Port, auf dem Meldi lauscht (1 bis 65535) | `8000` |
| `proxy_adressen` | Liste von IP-Adressen oder Netzen (CIDR, z. B. `192.168.1.0/24`), denen Meldi die `X-Forwarded-*`-Header glaubt. `*` ist nicht erlaubt, ebenso zu weite Netze: IPv4 mindestens `/8`, IPv6 mindestens `/32`. Besser nur die Adresse des Proxys eintragen. | `["127.0.0.1"]` |

Beispiel, wenn der Proxy auf einem anderen Gerät mit der Adresse `192.168.1.10` läuft:

```json
{
  "adresse": "https://meldi.example.org",
  "lauschadresse": "192.168.1.20",
  "port": 8000,
  "proxy_adressen": ["192.168.1.10"]
}
```

!!! warning "Unverschlüsselt zwischen Proxy und Meldi"
    Liegt der Proxy auf einem anderen Gerät als Meldi, läuft die Verbindung zwischen beiden unverschlüsselt. Dabei
    sind auch Zugangscodes und Aufnahmen im Klartext sichtbar. Das ist nur in einem vertrauenswürdigen Netz vertretbar.
    Die Firewall des ELW-Rechners lässt Port 8000 nur vom Proxy zu. Der Installer öffnet den Port nicht. Dafür eine
    Regel in PowerShell (als Administrator):

    ```powershell
    New-NetFirewallRule -DisplayName "Meldi vom Proxy" -Direction Inbound -Protocol TCP -LocalPort 8000 -RemoteAddress 192.168.1.10 -Action Allow
    ```

    Ohne diese Regel erreicht der Proxy Meldi nicht. Mit `lauschadresse` außerhalb von `127.0.0.1` zeigt das
    Startfenster dauerhaft einen gelben Hinweis.

!!! warning "Windows-Firewall fragt beim ersten Start"
    Lauscht Meldi zum ersten Mal auf einer Adresse außerhalb von `127.0.0.1`, kann Windows einen Dialog für `python.exe`
    zeigen. **Zulassen** öffnet den Port dann für alle im Netz und übersteuert die Einschränkung auf den Proxy.
    **Abbrechen** legt Regeln an, die den Zugriff blockieren und stärker sind als die Regel mit `-RemoteAddress`, der
    Proxy erreicht Meldi dann nicht. Am besten die Regel von oben vor dem ersten Start anlegen. Danach unter
    „Windows Defender Firewall mit erweiterter Sicherheit“ bei den eingehenden Regeln die Einträge für `python.exe`
    prüfen und überzählige entfernen.

!!! danger "Nicht direkt per HTTP im LAN aufrufen"
    Wer Meldi direkt per `http://` im Netz aufruft, bekommt keine Sitzung, weil der Browser das Sitzungs-Cookie nur über
    HTTPS annimmt. Die Zugangscodes gehen dabei trotzdem im Klartext übers Netz. Deshalb Meldi nur über HTTPS
    aufrufen lassen.
