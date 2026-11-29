# Konzept: Fernzugriff über Mobilfunk mit Zugang per QR-Code

Stand: 29.11.2026 · Status: **Entwurf. Schritte 1 und 2 geplant, Transportweg für Mobilfunk offen (Abschnitt 6)** ·
Verwandt: [Umsetzungsplan Schritte 1 und 2](plan-zugang-zertifikat.md) · [Architektur](architecture.md) ·
[Betrieb](betrieb.md#netzwerk) · [Roadmap](../ROADMAP.md)

## 1. Ziel

Melder sollen den ELW auch außerhalb der WLAN-Reichweite über Mobilfunk erreichen. Dabei gilt:

- Auf den Privathandys wird nichts installiert, weder VPN-App noch Zertifikat.
- Die Inhalte (Nachrichten, Audio, Fotos) kommen nur auf dem ELW-Rechner und der NAS an. Kein Dienstleister kann sie
  lesen.
- Im ersten Betrieb entstehen **keine Kosten**.
- Nur wer den QR-Code des ELW gescannt hat, kommt hinein. Das gilt auch im ELW-WLAN und erledigt den Roadmap-Punkt
  „Zugriff regeln“.
- **Eine Betriebsart je Einsatz: entweder WLAN oder Mobilfunk.** Im WLAN-Betrieb braucht es kein Internet. Im
  Mobilfunk-Betrieb gehen alle Handys über LTE und den Einstieg, auch die in der Nähe des ELW.

## 2. Grundprinzip: ein Einstieg, der TLS nur durchleitet

```
Handy (Mobilfunk)              Einstieg mit öffentlicher Adresse      ELW-Rechner (hinter Carrier-NAT)
  │ https://meldi.<name>…            │                                   │
  │ TLS-Verbindung ─────────────────▶│ liest nur den Hostnamen (SNI),    │
  │                                  │ leitet den TCP-Strom unverändert ─▶│ Tunnel, vom ELW aus aufgebaut
  │                                  │ weiter, sieht keinen Klartext     │   └▶ Caddy: TLS endet hier
  │◀──────────── Ende-zu-Ende-TLS zwischen Handy und Caddy ──────────────│   └▶ uvicorn 127.0.0.1:8000

Betriebsart WLAN: Handy im ELW-WLAN ── direkt zum ELW-Rechner, ohne Internet ──▶ Caddy
```

Der LTE-Router im ELW hat keine öffentliche IP. Deshalb baut der ELW-Rechner selbst eine ausgehende Verbindung zu
einem Einstieg mit öffentlicher Adresse auf. Der Einstieg darf TLS **nicht** beenden. Er leitet die verschlüsselte
Verbindung anhand des Hostnamens weiter, TLS endet erst in Caddy. Der Betreiber des Einstiegs kann so weder mitlesen
noch die ausgelieferte App verändern. Eine Verschlüsselung in der App ist deshalb nicht nötig.

| Baustein | Anbieter | Kosten | Aufgabe |
|---|---|---|---|
| Zugangscode | Meldi | – | QR-Code je Einsatz und Rolle (Abschnitt 4) |
| DNS-Name und Zertifikat | deSEC e.V., Berlin (`dedyn.io`), Let's Encrypt | 0 € | Fester Name, Zertifikat per DNS-Challenge. Die Handys vertrauen ihm ohne Installation (Abschnitt 5). |
| Einstieg für Mobilfunk | offen: eigenes Relay, Tailscale Funnel oder NetBird (Abschnitt 6) | 0 € bis ca. 70 € im Jahr | Öffentlich erreichbar, leitet TLS nur durch |

Zugangscode und Zertifikat (Schritte 1 und 2) braucht jeder Transportweg. Sie lohnen sich auch für das ELW-WLAN allein
und werden zuerst umgesetzt.

## 3. Bedrohungsmodell

| Angreifer | Geschützt? | Begründung |
|---|---|---|
| Jemand im Internet, der die Adresse kennt | **Ja** | Ohne gültigen Zugangscode gibt der Server außer den statischen Dateien der App nichts heraus. Die Adresse ist nicht geheim: Zertifikate stehen in öffentlichen Certificate-Transparency-Logs, Scanner finden neue Namen binnen Minuten. Deshalb ein neutraler Name ohne Bezug zu Feuerwehr oder Ort und eine Begrenzung von Fehlversuchen. |
| Betreiber des Einstiegs liest mit oder protokolliert | **Inhalte ja, Metadaten nein** | Er sieht IP-Adressen der Handys, Hostnamen, Zeitpunkte, Dauer und Datenmengen, aber keine Inhalte und kein Sitzungs-Cookie. |
| Betreiber des Einstiegs schaltet sich aktiv dazwischen | **Mit CAA-Eintrag weitgehend** | Wer die Adresse kontrolliert, auf die der Name zeigt, könnte sich per `http-01` oder `tls-alpn-01` ein gültiges Zertifikat holen und dann mitlesen. Ein CAA-Eintrag, der nur Let's Encrypt, nur unser ACME-Konto und nur `dns-01` erlaubt, verhindert das. Bei Tailscale Funnel greift er nicht, weil dort Tailscale die Domain verwaltet. Fehlausstellungen stünden zudem in den CT-Logs. |
| deSEC (DNS) | Weitgehend | deSEC sieht keinen Verkehr, könnte aber als DNS-Betreiber ein Zertifikat per `dns-01` erwirken. Das stünde in den CT-Logs. |
| Hoster des Einstiegs (Hypervisor-Zugriff) | **Inhalte ja** | Er sieht nur verschlüsselten Verkehr. Er kommt an die Tunnel-Schlüssel der VM, nicht aber an den TLS-Schlüssel, der nur auf dem ELW-Rechner liegt. |
| Jemand mit dem QR-Code (Foto, Ausdruck, weitergeleitet) | **Nein, bis der Code wechselt** | Ein Code gilt nur für einen Einsatz und lässt sich im ELW sofort ersetzen (Abschnitt 4). |
| Lastangriffe auf die öffentliche Adresse | Teilweise | Ohne Code endet jede Anfrage früh. Die Spracherkennung, das teuerste Stück, erreicht nur, wer angemeldet ist. Bei eigenem Relay zusätzlich `limit_conn` dort. |

## 4. Zugang per QR-Code

Ausgearbeitet im [Umsetzungsplan, Teil A](plan-zugang-zertifikat.md#teil-a-zugang-per-qr-code). Kurzfassung:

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

1. Das Handy öffnet die Adresse. Das Fragment (`#z=…`) schickt der Browser nie mit. Es landet also weder beim Einstieg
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

Ausgearbeitet im [Umsetzungsplan, Teil B](plan-zugang-zertifikat.md#teil-b-zertifikat-über-desec). Kurzfassung:

- Ein Konto bei deSEC für die Feuerwehr, ein Name unter `dedyn.io`. Meldi nutzt die Subdomain `meldi.<name>.dedyn.io`,
  weil deSEC am Namen selbst keinen CNAME erlaubt. Den echten Namen nie ins Repository schreiben, er gehört in
  `.leak-begriffe.local`.
- Das Zertifikat holt `lego` (offizielles Release mit Prüfsumme, Provider `desec`) per DNS-Challenge beim Start des
  Startfensters. Caddy liest es als Datei. Der deSEC-Token ist auf die Challenge dieses einen Namens beschränkt.
- **CAA-Eintrag:** nur Let's Encrypt, nur das eigene ACME-Konto, nur `dns-01` (Abschnitt 3).
- **Verfall:** Namen, die sechs Monate lang nicht geändert werden, löscht deSEC nach Warnung per E-Mail. Jede
  Zertifikatserneuerung zählt als Änderung.
- **Ein Name je Betriebsart:** `meldi.<name>.dedyn.io` zeigt dauerhaft auf die feste WLAN-Adresse des ELW-Rechners,
  ein zweiter Name (z.B. `mobil.<name>.dedyn.io`) dauerhaft auf den Einstieg. Ein Zertifikat deckt beide ab. Das
  Startfenster kennt die Betriebsart und setzt die Adresse in den QR-Codes entsprechend. So braucht es weder einen
  lokalen DNS-Eintrag im Router noch ein Umschalten von DNS-Einträgen, das Internet bräuchte und von Handys und
  Resolvern zwischengespeichert würde. Der ELW-Rechner selbst nutzt in beiden Betriebsarten den lokalen Weg
  (`hosts`-Eintrag bzw. `localhost`).

## 6. Transportwege für den Mobilfunk

Drei Wege wurden am 29.11.2026 genauer recherchiert. Die vollständigen Berichte liegen nicht im Repository, die
wichtigsten Quellen stehen in Abschnitt 11.

### 6.1 Eigenes Relay bei einem deutschen Hoster

**Aufbau:**
- Ein kleiner Debian-Server mit öffentlicher IPv4 und IPv6.
- Der ELW-Rechner hält einen **WireGuard-Tunnel** dorthin. Er läuft als Windows-Dienst
  (`wireguard /installtunnelservice`) mit `PersistentKeepalive = 25` und `MTU = 1280`, Letzteres wegen des Mobilfunks.
  `AllowedIPs` enthält nur die Tunnel-Adresse des Servers, das Routing des Rechners ändert sich also nicht.
- Auf dem Server nimmt **nginx `stream` mit `ssl_preread`** Port 443 an. Es liest nur den Hostnamen und leitet unverändert
  durch, mit PROXY protocol, damit Meldi die echte Client-IP für die Begrenzung von Fehlversuchen sieht. Ziel ist ein
  eigener Port im Tunnel, z.B. `10.66.0.2:8443`.
- Caddy erwartet dort PROXY protocol nur vom Tunnel-Partner. Port 443 im WLAN bleibt unverändert, die Windows-Firewall
  lässt 8443 nur aus dem Tunnel zu.

```nginx
stream {
  access_log off;
  map $ssl_preread_server_name $ziel { meldi.<name>.dedyn.io 10.66.0.2:8443; default 127.0.0.1:9; }
  server { listen 443; listen [::]:443; ssl_preread on; proxy_pass $ziel;
           proxy_protocol on; proxy_timeout 1h; proxy_connect_timeout 5s; }
}
```

- **Warum dieses Muster:** Standardsoftware aus Debian, automatisch aktualisiert (`unattended-upgrades`). Ein signierter
  Windows-Client macht keinen Ärger mit dem Virenscanner. Roaming bei wechselnder LTE-IP ist eingebaut. Eigene Namen
  unter deSEC mit CAA-Schutz. Kein Anbieter mit eigenen Bedingungen für Notfalldienste dazwischen.
- **Verglichene Alternativen:**
  - **frp:** Leitet ebenfalls durch und kann PROXY protocol. Virenscanner melden `frpc.exe` aber als HackTool, auf
    einem Gemeinde-PC womöglich das Aus. Bleibt Rückfallebene, falls WireGuard keine Adminrechte bekommt oder UDP
    gesperrt ist.
  - **rathole:** letztes Release 2023, nicht gepflegt.
  - **Pangolin:** für reines Durchleiten überdimensioniert (Docker-Stack mit Traefik).
  - **caddy-l4:** experimentell, braucht einen Sonderbuild.
- **Hoster** (kleinster passender Tarif, Preise inkl. MwSt. und IPv4, Stand Ende 2026):

  | Anbieter | Preis | Bemerkung |
  |---|---|---|
  | netcup VPS pico/nano | ca. 27–45 € im Jahr | Nürnberg, ISO 27001, AV-Vertrag im Kundenportal, Lastschrift oder Rechnung. 6 bzw. 12 Monate Mindestlaufzeit. Sponsoring für Gemeinnützige (nur Verein mit IT-Beauftragtem in der Satzung). |
  | IONOS VPS S+ | 70 € im ersten Jahr, danach 60 € | monatlich kündbar, IPv4 und DDoS-Schutz inklusive, AV-Vertrag Teil der AGB. Rechenzentrum in Deutschland bei der Bestellung wählen. |
  | Strato VPS S | ab ca. 48 € im Jahr plus Einrichtung | ISO 27001, AV-Vertrag online |
  | Hetzner Cloud | ca. 86 € im Jahr | BSI C5, aber kleine Tarife 2026 zeitweise nicht bestellbar, starke Preiserhöhungen, Ausweisprüfung bei Neukunden |

  In den AGB von Hetzner, netcup und Contabo fand sich **kein Ausschluss** für Notfall- oder Hochrisikonutzung. Für
  IONOS und Strato noch prüfen.
- **Kostenlos** geht es nur über einen vorhandenen Anschluss, z.B. am Feuerwehrhaus: FritzBox mit **öffentlicher
  IPv4** und Portfreigabe auf einen Raspberry Pi als Relay, Name per deSEC-DynDNS. Dafür braucht es die Zustimmung der
  Gemeinde, eine Trennung vom übrigen Netz (Alarmierung, Sirenen) und Notstrom, sonst fällt das Relay genau bei
  Unwetter aus. Bei DS-Lite gibt es nur IPv6, dann bleiben Melder ohne IPv6 draußen. Kostenlose Server wie Oracle Always
  Free (Instanzen werden bei Leerlauf zurückgeholt) oder Shared Hosting wie Uberspace (kein Port 443) taugen nicht.
- **Pflege:** Einrichtung etwa einen halben bis ganzen Tag mit Linux-Grundkenntnissen, danach etwa eine Stunde im Monat
  Sichtkontrolle. SSH nur mit Schlüssel, Paketfilter nur für 443/tcp, 51820/udp und SSH. Protokolle datensparsam:
  `access_log off`, journald nur wenige Tage. Konto, Schlüssel und eine Anleitung zum Neuaufbau liegen bei der
  Gemeinde, nicht bei einer Einzelperson.
- **Ausfall:** Im Mobilfunk-Betrieb verlieren die Melder den Zugang. Rückfall ist der WLAN-Betrieb, dafür einen neuen
  QR-Code ausgeben. Einen kalten Ersatz bei einem zweiten Anbieter dokumentieren, umgeschaltet wird über den A-Record
  des Mobilfunk-Namens bei deSEC.

### 6.2 Tailscale Funnel

- **Rechtlich besser als NetBird:** In Terms, Nutzungsrichtlinie und Sonderbedingungen gibt es **keinen Ausschluss**
  von Notfalldiensten oder Hochrisiko-Nutzung.
- **Technisch tragfähig:** `tailscale funnel --tcp=443 tcp://127.0.0.1:<port>` leitet roh an Caddy durch, TLS endet auf
  dem ELW-Rechner. Das ist im Code nachvollzogen und von Nutzern mit Caddy bestätigt. Ohne `--bg` als Kindprozess
  gestartet, geht Funnel mit dem Prozess aus. Das passt zum Startfenster (E6). Läuft unter Windows. Für reine
  Portweiterleitung braucht es keine Adminrechte, wohl aber den Modus „Run unattended“.
- **Zuverlässigkeit mäßig:**
  - Seit 2023 Beta, keine SLA, mehrere Störungen 2026 und ein offener DNS-Fehler (zeitweise NXDOMAIN).
  - Reißt die Verbindung des Rechners zur Koordination ab, nimmt Tailscale ihn sofort als Ziel heraus. Funnel fehlt
    dann einige Minuten. Unter LTE ist das häufig.
  - Bandbreite nicht zugesagt. Ein offenes Issue meldet 20–40 KB/s, damit dauert ein Foto von 10 MB etwa vier Minuten.
- **Adresse:** nur `<gerät>.<tailnet>.ts.net`, öffentlich in den CT-Logs. Im Mobilfunk-Betrieb steht dieser Name im
  QR-Code statt des deSEC-Namens. Tailscale verwaltet die Domain und setzt die DNS-Challenge selbst, ein CAA-Schutz wie in
  Abschnitt 3 ist dort nicht möglich.
- **Recht und Datenschutz:**
  - New Yorker Recht, Haftung bis 100 $, für kostenlose Konten Schiedsverfahren. Für eine Gemeinde heikel.
  - Metadaten gehen an ein US-Unternehmen. Abgesichert über Standardvertragsklauseln, ohne Nachweis einer
    DPF-Zertifizierung und ohne EU-Speicherort.
  - Wie lange die Funnel-Server protokollieren, ist nicht dokumentiert.
- **Kosten:**
  - Der Personal-Plan ist „for individuals … at home“. Kostenlos geht es nur mit schriftlicher Freigabe durch
    Tailscale.
  - Sonst Standard mit einem Nutzer, denn Melder brauchen kein Konto: ca. 8 $ im Monat.
  - Für anerkannt gemeinnützige Organisationen gibt es 50 % Nachlass. Eine gemeindliche Feuerwehr ist das in der Regel
    nicht, ein Förderverein schon.
- **Einschätzung:** geeignet für einen **Pilot mit Übungsdaten**, nicht als einziger Weg im Einsatz.

### 6.3 NetBird (Cloud)

**Derzeit nicht tragfähig.**
- Die Nutzungsbedingungen (§ 3.1) schließen „Emergency services infrastructure“ aus.
- Die TLS-Durchleitung auf Port 443 ist in der Cloud defekt (GitHub-Issue #6068, seit Mai 2026 offen).

Dazu kommen:
- Beta, kein SLA, Kündigung mit 14 Tagen Frist.
- Der Text des Vertrags zur Auftragsverarbeitung ist nicht öffentlich.
- Protokolle mit Quell-IP und Ort werden 7 Tage aufbewahrt.

Technisch hätte der Ansatz gepasst: SNI-Routing, Zertifikat nur bei Caddy, CNAME unter `dedyn.io`, Länderfilter.

### 6.4 Vergleich

| | Eigenes Relay | Tailscale Funnel | NetBird Cloud |
|---|---|---|---|
| Notfalldienste in den Bedingungen ausgeschlossen | nein (Hetzner, netcup, Contabo geprüft) | nein | **ja** |
| TLS endet auf dem ELW-Rechner | ja | ja | defekt auf 443 |
| Schutz gegen fremdes Zertifikat (CAA) | ja | nein (Domain bei Tailscale) | ja |
| Eigener Name mit CAA-Schutz | ja | nein (`ts.net`) | ja, ggf. mit Port |
| Zuverlässigkeit unter LTE | WireGuard-Roaming, Hoster mit SLA | Ausfall bei jedem Abriss zur Koordination | Beta, Ausfälle |
| Recht, Vertragspartner | deutscher Hoster, deutsches Recht | US-Recht, Schiedsverfahren | deutsches Recht |
| Kosten | ca. 30–70 € im Jahr, 0 € über Feuerwehrhaus-Anschluss | 0 € nur mit Freigabe, sonst ca. 96 $ im Jahr | – |
| Pflege | eigener Server | gering | gering |

**Empfehlung:**
1. **Erster Betrieb:** nur ELW-WLAN, mit QR-Zugang und deSEC-Zertifikat. Keine Kosten. Melder außer Reichweite melden
   per Funk.
2. **Pilot Mobilfunk mit Übungsdaten:** Tailscale Funnel im Personal-Plan (Test, keine Einsatzdaten) oder ein
   Raspberry Pi am Feuerwehrhaus, falls dort eine öffentliche IPv4 vorhanden ist.
3. **Dauerbetrieb Mobilfunk:** eigenes Relay bei netcup oder IONOS für ca. 30–70 € im Jahr. Das entscheidet die
   Gemeinde (Haushalt, Vertragspartner, AV-Vertrag). Ein Anschluss am Feuerwehrhaus mit öffentlicher IPv4 wäre die
   kostenlose Variante desselben Aufbaus.

## 7. Datenschutz

| Beteiligter | Sieht | Vertrag |
|---|---|---|
| Hoster des eigenen Relays | IP-Adressen der Handys, Hostname, Zeitpunkte, Datenmengen. Hat Zugriff auf die VM. | Als Auftragsverarbeiter behandeln: Die DSK zählt Cloud-Outsourcing „ohne dass ein inhaltlicher Datenzugriff des Cloud-Betreibers erforderlich ist“ ausdrücklich zur Auftragsverarbeitung (Kurzpapier Nr. 13). Der AV-Vertrag ist bei den genannten Hostern online und kostenlos abschließbar. |
| Tailscale (falls Funnel) | wie oben, dazu Client-Logs, sofern nicht abgeschaltet | DPA mit Standardvertragsklauseln, Geltung im Personal-Plan unklar. Für Nutzungsdaten eigener Verantwortlicher. |
| deSEC e.V. | DNS-Abfragen der Resolver, in der Regel nicht die Handys selbst | voraussichtlich keine Auftragsverarbeitung |
| Let's Encrypt | nur den Hostnamen (öffentlich in den CT-Logs) | keine Auftragsverarbeitung |

Verantwortlich ist die Gemeinde als Trägerin der Feuerwehr, sie sollte auch Vertragspartner sein. Für die/den
Datenschutzbeauftragten: Verzeichnis von Verarbeitungstätigkeiten und TOMs um den Fernzugriff ergänzen. Für die
IT-Sicherheit bietet sich „Wege in die Basisabsicherung Feuerwehr“ von DFV und BSI an (auf Basis von WiBA).

## 8. Umsetzung in Schritten

Schritte 1 und 2 sind im [Umsetzungsplan](plan-zugang-zertifikat.md) ausgearbeitet.

1. **Zugang per QR-Code.** Läuft im ELW-WLAN und erledigt „Zugriff regeln“.
2. **Zertifikat über deSEC.** Handys im WLAN brauchen danach kein Zertifikat mehr.
3. **Pilot Mobilfunk** mit Übungsdaten (Abschnitt 6.4, Punkt 2). Wartezeiten, Uploads und Verhalten bei LTE-Abrissen
   mit Android und iPhone messen.
4. **Entscheidung der Gemeinde** über den Dauerbetrieb (Relay, Vertragspartner, Kosten) und Abstimmung mit der/dem
   Datenschutzbeauftragten.
5. **Einbindung:**
   - Betriebsart WLAN oder Mobilfunk im Startfenster, passende Adresse in den QR-Codes, zweiter Name im Zertifikat.
   - Status des Tunnels im Startfenster. Der WireGuard-Dienst läuft dauerhaft, weil das Steuern Adminrechte braucht.
   - Caddy-Port mit PROXY protocol.
   - Firewall, Prüfliste in `betrieb.md`, Anleitung zum Neuaufbau des Relays.

## 9. Verworfene Alternativen

| Variante | Warum nicht |
|---|---|
| Cloudflare Tunnel + Verschlüsselung in der App | Cloudflare beendet TLS und liefert die App selbst aus. Eine veränderte App könnte den Schlüssel abgreifen. Dazu viel eigener Krypto-Code. Kostenlos nur mit eigener Domain bei Cloudflare. |
| Cloudflare Quick Tunnel | laut Cloudflare nur für Tests, ohne Zusagen, ohne Konto und damit ohne Vertrag |
| NetBird Cloud | schließt Notfalldienste aus, Durchleitung defekt (Abschnitt 6.3) |
| VPN-App auf den Handys | Installation auf Privathandys |
| Direkt über IPv6 ins ELW | deutsche Mobilfunknetze blockieren eingehende Verbindungen außer in Geschäftstarifen |
| Meldi komplett auf einem gemieteten Server (ggf. mit GPU für Whisper) | Die Daten lägen im Klartext beim Hoster statt nur im ELW. Ohne Mobilfunk ginge auch im ELW nichts mehr. Laufende Kosten. Die GPU löst ein Problem, das laut Messung keins ist (ca. 3 s je Meldung auf der CPU). |
| Oracle Always Free, Uberspace | Leerlauf-Instanzen werden zurückgeholt bzw. kein Port 443 verfügbar |

## 10. Offene Fragen

**An die Gemeinde:**
- Gibt es am Feuerwehrhaus einen Anschluss mit öffentlicher IPv4 (kein DS-Lite), der für ein Relay genutzt werden darf,
  getrennt vom Alarmierungsnetz und mit Notstrom?
- Bietet der kommunale IT-Dienstleister (z.B. AKDB, ekom21, Komm.ONE) eine Weiterleitung in der DMZ der Gemeinde oder
  einen kleinen Server an?
- Wer schließt Verträge (Hoster, ggf. Tailscale) und AV-Verträge? Zahlungsweise (Lastschrift, Rechnung)?

**An Tailscale** (vor einem Pilot mit mehr als Übungsdaten):
1. Darf eine Freiwillige Feuerwehr (Teil einer Gemeinde, nicht kommerziell) den Personal-Plan mit Funnel nutzen?
   Bitte schriftlich.
2. Ist die Feuerwehr oder ihr Förderverein für den Nachlass berechtigt? Gibt es Konditionen für Notfalldienste oder die
   öffentliche Hand?
3. Gilt der DPA auch im Personal-Plan? Ist Tailscale nach dem EU-US Data Privacy Framework zertifiziert?
4. Was protokollieren die Funnel-Server, wie lange, bei welchem Unterauftragsverarbeiter? Lässt sich der Einstieg auf
   die EU beschränken?
5. Bandbreiten- und Verbindungsgrenzen, Leerlauf-Timeouts, Ende der Beta?

**An NetBird** (nur falls es wieder in Frage kommt): Ausnahme vom Ausschluss für Notfalldienste, Behebung von #6068,
Free-Plan-Umfang, DPA.

## 11. Wichtigste Quellen der Recherche

- NetBird: [Terms](https://netbird.io/terms) (§ 3.1, § 13) · [Reverse Proxy](https://docs.netbird.io/manage/reverse-proxy) ·
  [Issue #6068](https://github.com/netbirdio/netbird/issues/6068)
- Tailscale: [Terms](https://tailscale.com/terms) · [AUP](https://tailscale.com/tailscale-aup) ·
  [SLA](https://tailscale.com/sla) · [Funnel](https://tailscale.com/kb/1223/funnel) ·
  [Funnel-CLI](https://tailscale.com/kb/1311/tailscale-funnel) · [DPA](https://tailscale.com/dpa) ·
  [Unterauftragsverarbeiter](https://tailscale.com/dpa-subprocessors) ·
  [Nachlässe](https://tailscale.com/docs/account/manage-plans/free-plans-discounts) ·
  [Issue #20739](https://github.com/tailscale/tailscale/issues/20739) (Ausfall bei Abriss zur Koordination) ·
  [Issue #22486](https://github.com/tailscale/tailscale/issues/22486) (Bandbreite)
- Relay: [nginx ssl_preread](https://nginx.org/en/docs/stream/ngx_stream_ssl_preread_module.html) ·
  [WireGuard für Windows](https://github.com/WireGuard/wireguard-windows/blob/master/docs/enterprise.md) ·
  [Caddy proxy_protocol](https://caddyserver.com/docs/caddyfile/options) ·
  [netcup VPS](https://www.netcup.com/de/server/vps-lite) · [IONOS VPS](https://www.ionos.de/server/vps) ·
  [Hetzner AGB](https://www.hetzner.com/de/rechtliches/agb)
- Zertifikat und DNS: [Let's Encrypt CAA](https://letsencrypt.org/docs/caa/) ·
  [deSEC RRsets](https://desec.readthedocs.io/en/latest/dns/rrsets.html) ·
  [deSEC DynDNS](https://desec.readthedocs.io/en/latest/dyndns/update-api.html)
- Datenschutz und Sicherheit: [DSK Kurzpapier Nr. 13](https://www.datenschutzkonferenz-online.de/media/kp/dsk_kpnr_13.pdf) ·
  [BayLfD Orientierungshilfe Auftragsverarbeitung](https://www.datenschutz-bayern.de/technik/orient/oh_auftragsverarbeitung.pdf) ·
  [BSI WiBA](https://www.bsi.bund.de/dok/wiba)
