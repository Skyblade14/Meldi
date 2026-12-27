# Eigener Reverse Proxy

Meldi spricht nur HTTP. HTTPS für die Handys macht ein Reverse Proxy, den du selbst wählst und einrichtest, etwa
Caddy, nginx, Traefik oder der Proxy einer NAS. Meldi liefert dafür kein Zertifikat und keinen eigenen Proxy mit. Ohne
HTTPS gibt es auf den Handys kein Mikrofon, und die Sitzung kommt nicht zustande. Am ELW-Rechner selbst geht
`http://localhost:8000` ohne Proxy.

## Schnittstelle

Meldi lauscht per HTTP auf `127.0.0.1:8000`. Der Proxy muss Folgendes leisten:

- TLS übernehmen und die Verbindung zu den Handys verschlüsseln.
- Den Host-Header unverändert an Meldi weitergeben. Die Sicherheitsrichtlinie (CSP) baut darauf auf, und der Live-Kanal
  öffnet nur für Seiten, deren Adresse zum Host-Header oder zur Adresse für Handys passt. Bei älteren Browsern hängen
  auch Anmelden und Senden daran.
- Die Header `Sec-Fetch-Site` und `Origin` nicht entfernen oder ändern. Daran erkennt Meldi Anfragen fremder Seiten.
- `X-Forwarded-Proto` (`https`) und `X-Forwarded-For` setzen. Nach fünf Versuchen mit dem ELW-Passwort sperrt Meldi die
  Absenderadresse für eine Minute. Fehlt `X-Forwarded-For`, teilen sich alle Geräte eine Sperre.
- WebSocket-Upgrades durchlassen, für den Live-Kanal unter `/api/ws`.
- Uploads bis 12 MB annehmen. Aufnahmen und Fotos von den Handys brauchen das. Größeres am besten schon im Proxy
  ablehnen, Meldi lehnt es selbst mit `413` ab.

Läuft Meldi ohne Startfenster (`meldi server`), verwaltet das ELW die Einsätze im Browser unter `/verwaltung/`. Ist Meldi
auch von außen erreichbar, sperrt der Proxy dafür `/api/verwaltung/`. Die Seite allein zeigt nichts. Ein auskommentierter
Block dafür steht im Beispiel für nginx.

Ein Beispiel für nginx liegt unter [`deploy/beispiele/nginx.conf`](../../deploy/beispiele/nginx.conf). Traefik
reicht Host-Header und Forwarded-Header in der Grundeinstellung ebenfalls weiter. Das Upload-Limit ist dort gesondert
einzustellen.

## Einstellungen

Meldi liest die Einstellungen aus `data/einstellungen.json` im Datenordner. Die Datei
ist optional, es gelten dann die Vorgaben. Ist die Datei nicht lesbar oder kein JSON, gelten ebenfalls die Vorgaben. Das Startfenster ersetzt eine solche Datei beim Start durch `{"adresse": …}`, von Hand gesetzte Schlüssel gehen dabei verloren.
Ein einzelner unbrauchbarer Wert dagegen bricht den Start ab. Das Startfenster nennt dann den Schlüssel und was
erwartet wird.

| Schlüssel | Bedeutung | Vorgabe |
|---|---|---|
| `adresse` | Öffentliche Adresse, unter der die Handys Meldi erreichen, z. B. `https://meldi.beispiel.org`. Sie steht im Startfenster im Feld „Adresse für Handys“, das Fenster speichert sie hier. Ohne Pfad und ohne Benutzerangaben, ein Port ist erlaubt. Fehlt sie, zeigt das Startfenster einen gelben Hinweis, und Meldi gibt keine QR-Codes aus: Auch die Seite „Zugang“ im ELW zeigt dann statt der Codes einen Hinweis und nichts zum Drucken, „Code ersetzen“ geht weiter. Die Links zeigten sonst auf `localhost` und taugten für Handys nicht. Mit `http://` gibt es einen gelben Hinweis: Handys bekommen darüber keine Sitzung. | keine |
| `lauschadresse` | IP-Adresse (oder `localhost`), auf der Meldi lauscht | `127.0.0.1` |
| `port` | Port, auf dem Meldi lauscht (1 bis 65535) | `8000` |
| `proxy_adressen` | Liste von IP-Adressen oder Netzen (CIDR, z. B. `192.168.1.0/24`), denen Meldi die `X-Forwarded-*`-Header glaubt. `*` ist nicht erlaubt, ebenso zu weite Netze: IPv4 mindestens `/8`, IPv6 mindestens `/32`. Besser nur die Adresse des Proxys eintragen. | `["127.0.0.1"]` |
| `hauptordner` | Nur für `meldi server`: vollständiger Pfad des Ordners, in dem neue Einsätze entstehen, am besten ein Unterordner der Freigabe auf der NAS. Meldi legt ihn nicht selbst an. Fehlt der Eintrag, liegen Einsätze auf dem Rechner selbst. | keiner |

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
    Die Firewall des ELW-Rechners lässt Port 8000 nur vom Proxy zu. Der Installer öffnet keinen Port. Dafür eine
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
