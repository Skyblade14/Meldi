# Konzept: Fernzugriff über Mobilfunk mit Zugang per QR-Code

> **Hinweis:** Seit [`archiv/plan-nur-http.md`](archiv/plan-nur-http.md) spricht Meldi nur HTTP, TLS endet künftig am Reverse Proxy des Betreibers. Aussagen zu deSEC, lego und der lokalen CA unten sind überholt, die Idee des Relays bleibt.

Stand: 29.11.2026 · Status: **Entwurf. Schritte 1 und 2 geplant, Mobilfunk über ein Relay am Heimanschluss eines
Mitglieds** · Verwandt: [Umsetzungsplan Schritte 1 und 2](archiv/plan-zugang-zertifikat.md) · [Architektur](architecture.md) ·
[Betrieb](betrieb.md#netzwerk) · [Roadmap](../ROADMAP.md)

## 1. Ziel

Melder sollen den ELW auch außerhalb der WLAN-Reichweite über Mobilfunk erreichen. Dabei gilt:

- Auf den Privathandys wird nichts installiert, weder VPN-App noch Zertifikat.
- Die Inhalte (Nachrichten, Audio, Fotos) kommen nur auf dem ELW-Rechner und der NAS an. Auch wer das Relay betreibt,
  kann sie nicht lesen.
- Es entstehen **keine Kosten**.
- Nur wer den QR-Code des ELW gescannt hat, kommt hinein. Das gilt auch im ELW-WLAN und erledigt den Roadmap-Punkt
  „Zugriff regeln“.
- **Eine Betriebsart je Einsatz: entweder WLAN oder Mobilfunk.** Im WLAN-Betrieb braucht es kein Internet. Im
  Mobilfunk-Betrieb gehen alle Handys über LTE und das Relay, auch die in der Nähe des ELW.

## 2. Grundprinzip: ein Relay, das TLS nur durchleitet

```
Handy (Mobilfunk)           Relay am Heimanschluss               ELW-Rechner (LTE, hinter Carrier-NAT)
  │ https://mobil.<name>…     FRITZ!Box ─▶ Raspberry Pi              │
  │ TLS-Verbindung ─────────▶│ liest nur den Hostnamen (SNI),       │
  │                          │ leitet den TCP-Strom unverändert ───▶│ WireGuard-Tunnel, vom ELW aus aufgebaut
  │                          │ weiter, sieht keinen Klartext        │   └▶ Caddy: TLS endet hier
  │◀──────── Ende-zu-Ende-TLS zwischen Handy und Caddy ─────────────│   └▶ uvicorn 127.0.0.1:8000

Betriebsart WLAN: Handy im ELW-WLAN ── direkt zum ELW-Rechner, ohne Internet ──▶ Caddy
```

Der LTE-Router im ELW hat keine öffentliche IP. Deshalb baut der ELW-Rechner selbst einen Tunnel zu einem Relay mit
öffentlicher Adresse auf. Das Relay steht am privaten Internetanschluss eines Mitglieds. Es darf TLS **nicht**
beenden: Es leitet die verschlüsselte Verbindung anhand des Hostnamens weiter, TLS endet erst in Caddy. Wer das Relay
betreibt, kann so weder mitlesen noch die ausgelieferte App verändern. Eine Verschlüsselung in der App ist deshalb
nicht nötig.

| Baustein | Software bzw. Anbieter | Kosten | Aufgabe |
|---|---|---|---|
| Zugangscode | Meldi | – | QR-Code je Einsatz und Rolle (Abschnitt 4) |
| DNS-Name und Zertifikat | deSEC e.V., Berlin (`dedyn.io`), Let's Encrypt | 0 € | Feste Namen, Zertifikat per DNS-Challenge. Die Handys vertrauen ihm ohne Installation (Abschnitt 5). |
| Relay | Raspberry Pi mit Debian, WireGuard, nginx am Heimanschluss | 0 € (vorhandene Hardware, Strom) | Öffentlich erreichbar, leitet TLS nur durch (Abschnitt 6) |

Alle Teile sind Open Source. Zugangscode und Zertifikat (Schritte 1 und 2) lohnen sich auch für das ELW-WLAN allein und
werden zuerst umgesetzt.

## 3. Bedrohungsmodell

| Angreifer | Geschützt? | Begründung |
|---|---|---|
| Jemand im Internet, der die Adresse kennt | **Ja** | Ohne gültigen Zugangscode gibt der Server außer den statischen Dateien der App nichts heraus. Die Adresse ist nicht geheim: Zertifikate stehen in öffentlichen Certificate-Transparency-Logs, Scanner finden neue Namen binnen Minuten. Deshalb ein neutraler Name ohne Bezug zu Feuerwehr oder Ort und eine Begrenzung von Fehlversuchen. |
| Betreiber des Relays liest mit oder protokolliert | **Inhalte ja, Metadaten nein** | Er sieht IP-Adressen der Handys, Hostnamen, Zeitpunkte, Dauer und Datenmengen, aber keine Inhalte und kein Sitzungs-Cookie. |
| Betreiber des Relays schaltet sich aktiv dazwischen | **Mit CAA-Eintrag weitgehend** | Wer die Adresse kontrolliert, auf die der Name zeigt, könnte sich per `http-01` oder `tls-alpn-01` ein gültiges Zertifikat holen und dann mitlesen. Ein CAA-Eintrag, der nur Let's Encrypt, nur unser ACME-Konto und nur `dns-01` erlaubt, verhindert das. Fehlausstellungen stünden zudem in den CT-Logs. |
| deSEC (DNS) | Weitgehend | deSEC sieht keinen Verkehr, könnte aber als DNS-Betreiber ein Zertifikat per `dns-01` erwirken. Das stünde in den CT-Logs. |
| Internetanbieter des Heimanschlusses | **Inhalte ja** | sieht nur verschlüsselten Verkehr, wie bei jedem Anschluss |
| Jemand mit Zugriff auf den Raspberry Pi (Diebstahl, Einbruch ins Heimnetz) | **Inhalte ja** | Auf dem Pi liegt nur der WireGuard-Schlüssel des Relays, nicht der TLS-Schlüssel. Der bleibt auf dem ELW-Rechner. Über den Tunnel erreicht der Pi nur den einen Port von Caddy. |
| Angreifer, der über das Relay ins Heimnetz will | Teilweise | Der Pi ist von außen nur auf 443/tcp und 51820/udp erreichbar und läuft mit aktuellen Debian-Paketen. Er darf selbst keine Verbindungen ins Heimnetz aufbauen (Abschnitt 6.2). |
| Jemand mit dem QR-Code (Foto, Ausdruck, weitergeleitet) | **Nein, bis der Code wechselt** | Ein Code gilt nur für einen Einsatz und lässt sich im ELW sofort ersetzen (Abschnitt 4). |
| Lastangriffe auf die öffentliche Adresse | Teilweise | Ohne Code endet jede Anfrage früh. Die Spracherkennung, das teuerste Stück, erreicht nur, wer angemeldet ist. Auf dem Relay zusätzlich `limit_conn`. Ein Lastangriff trifft auch den Heimanschluss selbst. |

## 4. Zugang per QR-Code

Ausgearbeitet im [Umsetzungsplan, Teil A](archiv/plan-zugang-zertifikat.md#teil-a-zugang-per-qr-code). Kurzfassung:

### 4.1 Codes

- **Je Einsatz und Rolle ein Code:** 128 Bit Zufall, als base64url 22 Zeichen. Er entsteht beim Anlegen des Einsatzes
  und liegt in der Einsatz-Datenbank (lokal, BitLocker, nie auf der NAS). Ein Absturz oder Neustart ändert nichts. Nach
  dem Einsatz ist der Code wertlos.
- **Rechte je Code:** Der Melder-Code erlaubt nur die Melder-Anmeldung, der Beobachter-Code nur die
  Beobachter-Anmeldung, der ELW-Code alle drei. Die Rollenwahl schützt damit nicht mehr nur vor Fehlbedienung.
- **Klartext in der Datenbank:** Das ELW muss den QR-Code jederzeit wieder anzeigen können. Er liegt auf demselben
  Rechner wie die Nachrichten selbst.
- **Code ersetzen:** In der ELW-Ansicht je Rolle. Alle Anmeldungen, die mit dem alten Code entstanden sind, enden
  sofort. Wer wann ersetzt hat, bleibt in der Datenbank nachvollziehbar.
- **Raten ist aussichtslos** (128 Bit). Fehlversuche werden trotzdem begrenzt und protokolliert, damit Angriffe im Log
  auffallen.

### 4.2 Ablauf

```
https://meldi.<name>.dedyn.io/melder/#z=<Code>
```

1. Das Handy öffnet die Adresse. Das Fragment (`#z=…`) schickt der Browser nie mit. Es landet also weder beim Relay
   noch in einem Server-Log.
2. Die App liest den Code und entfernt das Fragment sofort aus der Adressleiste (`history.replaceState`).
3. Die Anmeldung schickt den Code mit. Der Server prüft, ob er zur Rolle passt, und setzt das Sitzungs-Cookie wie
   bisher.
4. Den Code hält die App nur im Arbeitsspeicher der Seite, damit eine Neuanmeldung nach Ablauf der Sitzung ohne neuen
   Scan gelingt und der eingegebene Text erhalten bleibt. Nie in `localStorage`, `sessionStorage` oder IndexedDB.

Die Adresse mit Fragment kann im Browserverlauf stehen. Das ist in Kauf genommen, weil der Code mit dem Einsatz
verfällt. `GET /api/auth/funktionen` gibt es künftig nur noch mit Code oder Sitzung. `GET /api/health` bleibt offen,
die Antwort verrät nichts über den Einsatz.

### 4.3 Verteilung

- **Anzeige:** im Startfenster (für den ersten Melder) und in der ELW-Ansicht unter „Zugang“, je Rolle ein Code. Ein
  Ausdruck wird nach dem Einsatz vernichtet.
- **Weitergeben von Handy zu Handy:** Ein angemeldeter Melder kann den Melder-Code anzeigen. Beobachter- und ELW-Code
  erscheinen nur in der ELW-Ansicht.
- **Nicht per Messenger:** Ein Foto des Codes gibt den Zugang an Dritte. Das gehört in die Kurzanleitung.
- **QR-Erzeugung lokal** mit `segno` im Backend. Zu prüfen: Scanner-Apps mit eigenem Verlauf oder Cloud-Erkennung
  (z.B. Google Lens) gegenüber der eingebauten Kamera-App.

## 5. Name und Zertifikat (deSEC)

Ausgearbeitet im [Umsetzungsplan, Teil B](archiv/plan-zugang-zertifikat.md#teil-b-zertifikat-über-desec). Kurzfassung:

- Ein Konto bei deSEC für die Feuerwehr, ein Name unter `dedyn.io`. Meldi nutzt Subdomains wie
  `meldi.<name>.dedyn.io`. Den echten Namen nie ins Repository schreiben, `tools/leak_check.py` lehnt jeden Namen unter
  `dedyn.io` außer Platzhaltern ab.
- Das Zertifikat holt `lego` (offizielles Release mit Prüfsumme, Provider `desec`) per DNS-Challenge beim Start des
  Startfensters. Caddy liest es als Datei. Der deSEC-Token ist auf die Challenge beschränkt.
- **CAA-Eintrag:** nur Let's Encrypt, nur das eigene ACME-Konto, nur `dns-01` (Abschnitt 3).
- **Verfall:** Namen, die sechs Monate lang nicht geändert werden, löscht deSEC nach Warnung per E-Mail. Jede
  Zertifikatserneuerung zählt als Änderung.
- **Ein Name je Betriebsart:**
  - `meldi.<name>.dedyn.io` zeigt dauerhaft auf die feste WLAN-Adresse des ELW-Rechners. Von Hand gesetzt, ohne
    dynamisches Update.
  - `mobil.<name>.dedyn.io` zeigt auf die öffentliche IPv4 des Heimanschlusses. Die FRITZ!Box hält ihn per DynDNS
    aktuell (Abschnitt 6.3).
  - Ein Zertifikat deckt beide ab. Das Startfenster kennt die Betriebsart und setzt die Adresse in den QR-Codes
    entsprechend. So braucht es weder einen lokalen DNS-Eintrag im Router noch ein Umschalten von DNS-Einträgen. Der
    ELW-Rechner selbst nutzt in beiden Betriebsarten den lokalen Weg (`hosts`-Eintrag bzw. `localhost`).

## 6. Relay am Heimanschluss

### 6.1 Voraussetzungen

Am 29.11.2026 am vorgesehenen Anschluss geprüft (nur Einordnung, die Adresse steht nirgends im Repository):

| Prüfung | Ergebnis |
|---|---|
| Öffentliche IPv4, von außen gesehen | öffentlich |
| WAN-Adresse laut FRITZ!Box (UPnP) | öffentlich und gleich der Adresse von außen, also **kein CGNAT, kein DS-Lite** |
| Erster Hop hinter der FRITZ!Box | öffentlich |
| IPv6 | vorhanden, wird vorerst nicht genutzt |
| Eingehend auf 443/tcp und 51820/udp | **noch offen**, Erreichbarkeitstest vom Handy über Mobilfunk (Abschnitt 8, Schritt 3) |

Die IPv4 ist nicht fest. Das reicht, weil deSEC sie per DynDNS nachführt (Abschnitt 6.3). Handys in deutschen
Mobilfunknetzen erreichen IPv4-Ziele auch mit reinem IPv6 (464XLAT), deshalb genügt ein A-Record.

### 6.2 Aufbau

- **Raspberry Pi** (ab Pi 3) mit Raspberry Pi OS Lite bzw. Debian, per Kabel an der FRITZ!Box, mit fester Adresse im
  Heimnetz.
- **Portfreigaben in der FRITZ!Box** auf den Pi: 443/tcp für die Handys, 51820/udp für den Tunnel. Belegt der
  MyFRITZ-Fernzugang Port 443, ihn abschalten oder auf einen anderen Port legen.
- **WireGuard:** Der ELW-Rechner hält den Tunnel zum Pi. Er läuft als Windows-Dienst
  (`wireguard /installtunnelservice`) mit `PersistentKeepalive = 25` und `MTU = 1280`, Letzteres wegen des Mobilfunks.
  Endpunkt ist `mobil.<name>.dedyn.io:51820`. `AllowedIPs` enthält nur die Tunnel-Adresse des Pi, das Routing des
  Rechners ändert sich also nicht.
- **nginx `stream` mit `ssl_preread`** nimmt auf dem Pi Port 443 an. Es liest nur den Hostnamen und leitet unverändert
  durch, mit PROXY protocol, damit Meldi die echte Client-IP für die Begrenzung von Fehlversuchen sieht. Ziel ist ein
  eigener Port im Tunnel, z.B. `10.66.0.2:8443`.
- **Caddy** erwartet dort PROXY protocol nur vom Tunnel-Partner. Port 443 im WLAN bleibt unverändert, die
  Windows-Firewall lässt 8443 nur aus dem Tunnel zu.

```nginx
stream {
  access_log off;
  limit_conn_zone $binary_remote_addr zone=je_ip:1m;
  map $ssl_preread_server_name $ziel { mobil.<name>.dedyn.io 10.66.0.2:8443; default 127.0.0.1:9; }
  server { listen 443; ssl_preread on; proxy_pass $ziel; limit_conn je_ip 20;
           proxy_protocol on; proxy_timeout 1h; proxy_connect_timeout 5s; }
}
```

- **Abschottung vom Heimnetz:** Paketfilter (`nftables`) auf dem Pi. Eingehend nur 443/tcp, 51820/udp und SSH aus dem
  Heimnetz. Ausgehend nur in den Tunnel, zu DNS und zu den Paketquellen, keine Verbindungen in das übrige Heimnetz.
  Weiterleitung (`ip_forward`) aus. SSH nur mit Schlüssel.
- **Updates:** `unattended-upgrades` für Sicherheitsupdates.
- **Protokolle datensparsam:** `access_log off`, journald nur wenige Tage (`MaxRetentionSec`).

### 6.3 Dynamische IP

- **DynDNS über die FRITZ!Box:** Unter „Internet → Freigaben → DynDNS“ den Anbieter „Benutzerdefiniert“ mit der
  Update-URL von deSEC eintragen: `https://update.dedyn.io/?hostname=mobil.<name>.dedyn.io&myipv4=<ipaddr>`, ohne
  AAAA-Eintrag. Dafür einen eigenen deSEC-Token, der nur den A-Record von `mobil.<name>` ändern darf, getrennt vom
  Token für die Zertifikate.
- **Gültigkeit:** deSEC gibt DynDNS-Einträgen 60 s TTL. Nach einem Wechsel finden die Handys das Relay also nach
  etwa einer Minute wieder. Laufende Verbindungen brechen trotzdem ab, die App meldet sich neu an.
- **Zwangstrennung** in der FRITZ!Box auf die Nacht legen (z.B. 4 Uhr), soweit der Anbieter trennt. Bei Kabel und
  Glasfaser ändert sich die IP oft wochenlang nicht.
- **Tunnel nach einem Wechsel:** WireGuard für Windows löst den Endpunkt nur beim Start auf. Eine geplante Aufgabe unter
  `SYSTEM` prüft deshalb jede Minute den letzten Handshake. Ist er älter als etwa drei Minuten, setzt sie den Endpunkt
  neu (`wg set <tunnel> peer <schlüssel> endpoint mobil.<name>.dedyn.io:51820`). Das bildet das Skript
  `reresolve-dns` aus `wireguard-tools` nach. Im Pilot mit einer erzwungenen Neuverbindung der FRITZ!Box prüfen.

### 6.4 Pflege und Ausfall

- **Pflege:** Einrichtung etwa einen halben Tag mit Linux-Grundkenntnissen, danach etwa eine Stunde im Monat
  Sichtkontrolle. Eine Anleitung zum Neuaufbau mit Konfiguration (ohne Schlüssel) liegt bei der Feuerwehr, damit nicht
  alles an einer Person hängt.
- **Ausfall** (Strom oder Internet am Heimanschluss, Pi defekt, Mitglied verzogen): Im Mobilfunk-Betrieb verlieren die
  Melder den Zugang. Rückfall ist der WLAN-Betrieb, dafür einen neuen QR-Code ausgeben. Der Aufbau hängt nicht an diesem
  Anschluss: Ein anderer Rechner mit öffentlicher IPv4 übernimmt ihn mit derselben Anleitung, umgeschaltet wird über
  den A-Record von `mobil.<name>`.
- **Bandbreite:** Fotos laufen vom Handy über den Download des Heimanschlusses und dann über dessen Upload ins ELW. Der
  Upload begrenzt also, wie schnell Fotos ankommen. Im Pilot messen.

### 6.5 Ablage im Repository

Die Dateien für das Relay liegen in diesem Repository unter `deploy/relay/`, nicht in einem eigenen. Beide Seiten des
Tunnels müssen zusammenpassen (Tunnel-Adressen, Caddy-Port mit PROXY protocol, Name im nginx-`map`), und die Anleitung
zum Neuaufbau (Abschnitt 6.4) ist so für jeden bei der Feuerwehr greifbar und versioniert.

```
deploy/relay/
  README.md                    Einrichtung und Neuaufbau, Schritt für Schritt
  einrichten.sh                Pakete, Schlüssel, Dateien, Dienste; mehrfach ausführbar
  nginx-stream.conf            ssl_preread, limit_conn, PROXY protocol
  nftables.conf                nur 443/tcp, 51820/udp, SSH aus dem Heimnetz; nichts ins Heimnetz
  wg0.conf.vorlage
deploy/wireguard-elw.conf.vorlage
deploy/wg-neu-aufloesen.ps1    geplante Aufgabe zum Neuauflösen des Endpunkts (Abschnitt 6.3)
```

- **Nie ins Repository:** der echte deSEC-Name, die IP des Heimanschlusses, WireGuard-Schlüssel und deSEC-Tokens.
  `einrichten.sh` erzeugt die Schlüssel auf dem Pi und fragt den Namen ab, die Vorlagen enthalten nur Platzhalter wie
  `<name>`. Der Leak-Check lehnt öffentliche Adressen zusätzlich ab.
- **Nicht im Windows-Paket:** `tools/paket.py` nimmt nur Dateien aus `VERSIONIERT` auf. `deploy/relay/` wird dort nicht
  eingetragen, die beiden Dateien für den ELW-Rechner schon.
- **Nur Linux:** `deploy/relay/` läuft bewusst nur auf dem Pi. Das als Ausnahme von „Code muss unter Windows laufen“ in
  CLAUDE.md vermerken. `wg-neu-aufloesen.ps1` folgt den Regeln für `deploy/*.ps1` (ASCII, PowerShell 5.1).
- **Prüfung in CI (optional):** nginx aus Ubuntu installieren und `nginx-stream.conf` mit `nginx -t` prüfen,
  `einrichten.sh` mit `shellcheck`.

## 7. Datenschutz

| Beteiligter | Sieht | Regelung |
|---|---|---|
| Mitglied, das das Relay betreibt | IP-Adressen der Handys, Hostname, Zeitpunkte, Datenmengen. Hat Zugriff auf den Pi. | Betrieb im Auftrag der Feuerwehr schriftlich festhalten, Verpflichtung auf Vertraulichkeit. Ob die/der Datenschutzbeauftragte das als Tätigkeit innerhalb der Feuerwehr oder als Auftragsverarbeitung einordnet, klären. |
| Internetanbieter des Heimanschlusses | Verbindungsdaten wie bei jedem Anschluss, keine Inhalte | keine Auftragsverarbeitung (Telekommunikation) |
| deSEC e.V. | DNS-Abfragen der Resolver, in der Regel nicht die Handys selbst | voraussichtlich keine Auftragsverarbeitung |
| Let's Encrypt | nur den Hostnamen (öffentlich in den CT-Logs) | keine Auftragsverarbeitung |

Verantwortlich ist die Gemeinde als Trägerin der Feuerwehr. Sie muss dem Betrieb über einen Privatanschluss
zustimmen. Für die/den Datenschutzbeauftragten: Verzeichnis von Verarbeitungstätigkeiten und TOMs um den Fernzugriff
ergänzen. Für die IT-Sicherheit bietet sich „Wege in die Basisabsicherung Feuerwehr“ von DFV und BSI an (auf Basis von
WiBA).

## 8. Umsetzung in Schritten

Schritte 1 und 2 sind im [Umsetzungsplan](archiv/plan-zugang-zertifikat.md) ausgearbeitet.

1. **Zugang per QR-Code.** Läuft im ELW-WLAN und erledigt „Zugriff regeln“.
2. **Zertifikat über deSEC.** Handys im WLAN brauchen danach kein Zertifikat mehr.
3. **Erreichbarkeitstest** ohne Meldi: Portfreigabe 443/tcp und 51820/udp auf einen Testrechner, Aufruf vom Handy über
   Mobilfunk. Zeigt, ob der Anbieter eingehende Verbindungen durchlässt.
4. **Pilot Mobilfunk** mit Übungsdaten: `deploy/relay/` anlegen (Abschnitt 6.5), Pi damit einrichten (Abschnitt 6.2),
   DynDNS, Tunnel vom ELW-Rechner. Wartezeiten, Uploads und Verhalten bei LTE-Abrissen und IP-Wechsel mit Android und
   iPhone messen.
5. **Zustimmung der Gemeinde** und Abstimmung mit der/dem Datenschutzbeauftragten (Abschnitt 7).
6. **Einbindung:**
   - Betriebsart WLAN oder Mobilfunk im Startfenster, passende Adresse in den QR-Codes, `mobil.<name>` im Zertifikat.
   - Status des Tunnels im Startfenster. Der WireGuard-Dienst läuft dauerhaft, weil das Steuern Adminrechte braucht.
   - Caddy-Port mit PROXY protocol, geplante Aufgabe zum Neuauflösen des Endpunkts.
   - Firewall, Prüfliste in `betrieb.md`, Anleitung zum Neuaufbau des Relays.

## 9. Offene Fragen

- Lässt der Internetanbieter eingehend 443/tcp und 51820/udp durch? (Schritt 3)
- Wie hoch ist der Upload des Heimanschlusses, und reicht er für Fotos?
- Trennt der Anbieter zwangsweise, und lässt sich die Trennung auf die Nacht legen?
- Stimmt die Gemeinde dem Betrieb über einen Privatanschluss zu? Wie ordnet die/der Datenschutzbeauftragte den Betrieb
  durch ein Mitglied ein?
- Wer vertritt das Mitglied, wenn es nicht erreichbar ist oder der Pi ausfällt?

## 10. Quellen

- Relay: [nginx ssl_preread](https://nginx.org/en/docs/stream/ngx_stream_ssl_preread_module.html) ·
  [nginx limit_conn](https://nginx.org/en/docs/stream/ngx_stream_limit_conn_module.html) ·
  [WireGuard für Windows](https://github.com/WireGuard/wireguard-windows/blob/master/docs/enterprise.md) ·
  [reresolve-dns](https://git.zx2c4.com/wireguard-tools/tree/contrib/reresolve-dns) ·
  [Caddy proxy_protocol](https://caddyserver.com/docs/caddyfile/options)
- Zertifikat und DNS: [Let's Encrypt CAA](https://letsencrypt.org/docs/caa/) ·
  [deSEC RRsets](https://desec.readthedocs.io/en/latest/dns/rrsets.html) ·
  [deSEC DynDNS](https://desec.readthedocs.io/en/latest/dyndns/update-api.html) ·
  [deSEC Token-Richtlinien](https://desec.readthedocs.io/en/latest/auth/tokens.html)
- Datenschutz und Sicherheit: [DSK Kurzpapier Nr. 13](https://www.datenschutzkonferenz-online.de/media/kp/dsk_kpnr_13.pdf) ·
  [BSI WiBA](https://www.bsi.bund.de/dok/wiba)
