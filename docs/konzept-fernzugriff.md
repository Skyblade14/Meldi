# Konzept: Fernzugriff über NetBird mit Zugang per QR-Code

Stand: 29.11.2026 · Status: **Entwurf. NetBird derzeit nicht tragfähig (Abschnitt 10), Schritte 1 und 2 geplant** · Verwandt: [Architektur](architecture.md) ·
[Betrieb](betrieb.md#netzwerk) · [Roadmap](../ROADMAP.md)

## 1. Ziel

Melder sollen den ELW auch außerhalb der WLAN-Reichweite über Mobilfunk erreichen. Dabei gilt:

- Auf den Privathandys wird nichts installiert, weder VPN-App noch Zertifikat.
- Die Inhalte (Nachrichten, Audio, Fotos) kommen nur auf dem ELW-Rechner und der NAS an. Kein Dienstleister kann sie
  lesen.
- Im ersten Betrieb entstehen **keine Kosten**.
- Nur wer den QR-Code des ELW gescannt hat, kommt hinein. Das gilt auch im ELW-WLAN und erledigt den Roadmap-Punkt
  „Zugriff regeln“.

## 2. Überblick

```
Handy (Mobilfunk)                   NetBird-Proxy (EU)          ELW-Rechner
  │ https://<name>.dedyn.io:<port>     │                           │
  │ TLS-Verbindung ───────────────────▶│ leitet verschlüsselt      │
  │                                    │ weiter (SNI-Routing) ────▶│ NetBird-Client (WireGuard)
  │                                    │ sieht keinen Klartext     │   └▶ Caddy: TLS endet hier,
  │                                    │                           │      Zertifikat von Let's Encrypt
  │◀──────────────── Ende-zu-Ende-TLS zwischen Handy und Caddy ────│   └▶ uvicorn 127.0.0.1:8000

Handy (ELW-WLAN)
  │ dieselbe Adresse, der ELW-Router löst sie lokal auf ──────────▶ Caddy (ohne Internet)
```

| Baustein | Anbieter | Kosten | Aufgabe |
|---|---|---|---|
| Reverse Proxy im **TLS-Durchleitungsmodus** | NetBird GmbH, Berlin | Free-Plan (zu bestätigen, Abschnitt 10) | Öffentlich erreichbarer Einstieg ohne offenen Port am LTE-Router. Leitet die TLS-Verbindung unverändert an den ELW-Rechner weiter. |
| DNS-Name und Zertifikat | deSEC e.V., Berlin (`dedyn.io`) und Let's Encrypt | 0 € | Fester Name, Zertifikat per DNS-Challenge in Caddy. Die Handys vertrauen ihm ohne Installation. |
| Zugangscode | Meldi | – | QR-Code je Einsatz und Rolle, Abschnitt 4 |

**Warum der Durchleitungsmodus:** Im normalen HTTP-Modus beendet der NetBird-Proxy TLS und sähe alle Inhalte, wie
Cloudflare. Im Durchleitungsmodus („TLS passthrough with SNI-based routing“) endet TLS erst in Caddy auf dem
ELW-Rechner. NetBird kann dann weder mitlesen noch die ausgelieferte App verändern. Eine Verschlüsselung in der App
ist deshalb nicht nötig. Der Preis: NetBird bietet im Durchleitungsmodus keine eigene Anmeldung (SSO, PIN) an. Den
Zugriff regelt Meldi selbst.

**Eine Adresse für alles:** Caddy lauscht auf 443 und zusätzlich auf dem Port des NetBird-Dienstes. Mit einem
lokalen DNS-Eintrag im ELW-Router erreichen die Handys im WLAN dieselbe Adresse direkt, auch ohne Internet. Ein
QR-Code funktioniert so im WLAN und über Mobilfunk.

## 3. Bedrohungsmodell

| Angreifer | Geschützt? | Begründung |
|---|---|---|
| Jemand im Internet, der die Adresse kennt | **Ja** | Ohne gültigen Zugangscode gibt der Server außer den statischen Dateien der App nichts heraus. Die Adresse ist nicht geheim: Zertifikate stehen in öffentlichen Certificate-Transparency-Logs. Zusätzlich lassen sich bei NetBird Länderfilter (nur Deutschland) und CrowdSec setzen, falls im Free-Plan verfügbar. |
| NetBird liest mit oder protokolliert | **Inhalte ja, Metadaten nein** | NetBird sieht die IP-Adressen der Handys, den Hostnamen (SNI), Zeitpunkte und Datenmengen, aber keine Inhalte und kein Sitzungs-Cookie. |
| NetBird schaltet sich aktiv dazwischen | **Mit CAA-Eintrag weitgehend** | Dafür bräuchte NetBird ein Zertifikat für unseren Namen. Weil der Verkehr per CNAME zu NetBird läuft, ginge das ohne Gegenmaßnahme per `http-01`/`tls-alpn-01`. Ein CAA-Eintrag, der nur unser ACME-Konto und `dns-01` erlaubt, verhindert das (Abschnitt 10.3). Ein falsch ausgestelltes Zertifikat stünde zudem öffentlich in den CT-Logs. |
| deSEC (DNS) | Wie NetBird | deSEC könnte theoretisch ein Zertifikat ausstellen lassen, sieht aber keinen Verkehr. Auch das stünde in den CT-Logs. |
| Hosting bei AWS (Unterauftragnehmer von NetBird, US-Konzern) | **Inhalte ja** | Durch die Durchleitung sieht auch AWS nur verschlüsselten Verkehr. Metadaten wie bei NetBird. |
| Jemand mit dem QR-Code (Foto, Ausdruck, weitergeleitet) | **Nein, bis der Code wechselt** | Ein Code gilt nur für einen Einsatz und lässt sich im ELW sofort ersetzen (Abschnitt 4). |
| Lastangriffe auf die öffentliche Adresse | Teilweise | Ohne Code endet jede Anfrage früh. Die Spracherkennung, das teuerste Stück, erreicht nur, wer angemeldet ist. Ggf. Ratenbegrenzung in Caddy. |

**Folgerung:** NetBird und deSEC sind reine Transporteure bzw. Namensdienste ohne Zugriff auf Inhalte. Ob für den
Proxy trotzdem ein Vertrag zur Auftragsverarbeitung nötig ist (IP-Adressen der Melder sind personenbezogen),
entscheidet die/der Datenschutzbeauftragte. NetBird bietet ihn in den Nutzungsbedingungen an (§ 13).

## 4. Zugang per QR-Code

### 4.1 Codes

- **Je Einsatz und Rolle ein Code:** 128 Bit aus `secrets.token_bytes()`, als base64url 22 Zeichen. Er entsteht beim
  Anlegen des Einsatzes und liegt in der Einsatz-Datenbank (lokal, BitLocker, nie auf der NAS). Ein Absturz oder
  Neustart ändert nichts, kein Melder muss neu scannen. Nach dem Einsatz ist der Code wertlos.
- **Rechte je Code:** Der Melder-Code erlaubt nur die Melder-Anmeldung, der Beobachter-Code nur die
  Beobachter-Anmeldung, der ELW-Code alle drei. Die Rollenwahl schützt damit nicht mehr nur vor Fehlbedienung.
- **Klartext in der Datenbank:** Anders als das Sitzungs-Token wird der Code nicht nur gehasht gespeichert, weil das
  ELW den QR-Code jederzeit wieder anzeigen muss. Er liegt auf demselben Rechner wie die Nachrichten selbst.
- **Code ersetzen:** In der ELW-Ansicht je Rolle. Alle Anmeldungen dieser Rolle enden, die Handys zeigen „Bitte
  QR-Code neu scannen“. Der Wechsel steht im Protokoll.
- **Raten ist aussichtslos** (128 Bit). Fehlversuche werden trotzdem begrenzt (global, weil die Client-IP hinter dem
  Proxy nicht verlässlich ist) und protokolliert, damit Angriffe im Log auffallen.

### 4.2 Ablauf

```
https://<name>.dedyn.io:<port>/melder/#z=<Code>
```

1. Das Handy öffnet die Adresse. Das Fragment (`#z=…`) schickt der Browser nie mit. Es landet also weder bei NetBird
   noch in einem Server-Log.
2. Die App liest den Code und entfernt das Fragment sofort aus der Adressleiste (`history.replaceState`).
3. Die Anmeldung schickt den Code mit: `POST /api/auth/login {name, rolle, funktion, zugang}`. Der Server prüft, ob
   der Code zur Rolle passt, und setzt das Sitzungs-Cookie wie bisher.
4. Die Sitzung läuft danach über das Cookie (24 h). Den Code hält die App nur im Arbeitsspeicher der Seite, damit
   eine Neuanmeldung nach Ablauf der Sitzung ohne neuen Scan gelingt und der eingegebene Text erhalten bleibt. Nie in
   `localStorage`, `sessionStorage` oder IndexedDB. Neuladen ohne gültige Sitzung heißt: neu scannen.

Die Adresse mit Fragment kann im Browserverlauf stehen. Das ist in Kauf genommen, weil der Code mit dem Einsatz
verfällt.

**Endpunkte ohne Anmeldung:** `GET /api/auth/funktionen` liefert heute jedem die Funktionen des Einsatzes. Künftig nur
noch mit gültigem Code (Header, nicht in der URL, damit er in keinem Zugriffslog landet) oder bestehender Sitzung.
`GET /api/health` bleibt offen. Die Antwort verrät nichts über den Einsatz, und hinter Caddy kämen ohnehin alle
Anfragen von `127.0.0.1`.
Ohne Code zeigt die Startseite nur „Bitte QR-Code im ELW scannen“.

### 4.3 Verteilung

- **Anzeige:** im Startfenster (für den ersten Melder) und in der ELW-Ansicht unter „Zugang“, je Rolle ein Code. Der
  Melder-Code lässt sich groß auf einem zweiten Bildschirm oder ausgedruckt am Fahrzeug zeigen. Ein Ausdruck wird nach
  dem Einsatz vernichtet.
- **Weitergeben von Handy zu Handy:** Ein angemeldeter Melder kann den Melder-Code anzeigen, damit später eintreffende
  Melder nicht erst zum ELW laufen müssen. Der Beobachter- und der ELW-Code erscheinen nur in der ELW-Ansicht.
- **Nicht per Messenger:** Ein Foto des Codes gibt den Zugang an Dritte. Das gehört in die Kurzanleitung.
- **QR-Erzeugung lokal:** im Backend mit `segno` (reines Python, ohne Abhängigkeiten) als SVG für die App und als
  PNG für das Startfenster. Das Frontend braucht keine eigene Bibliothek. Zu prüfen: Scanner-Apps mit eigenem Verlauf oder Cloud-Erkennung (z.B. Google Lens) gegenüber der
  eingebauten Kamera-App.
- **ELW-Rechner selbst:** Das Startfenster öffnet die ELW-Ansicht im Browser gleich mit dem ELW-Code. Es holt die
  Links über ein Token, das es je Start nur dem Server-Prozess mitgibt.

## 5. Zertifikat und Name (deSEC)

- Ein Konto bei deSEC für die Feuerwehr, ein Name unter `dedyn.io`. Den genauen Namen nie ins Repository schreiben,
  er gehört in `.leak-begriffe.local`.
- Das Zertifikat holt **`lego`** (offizielles Release mit Prüfsumme, Provider `desec`) per DNS-Challenge beim Start
  des Startfensters. Caddy liest es als Datei. Ein Caddy-Sonderbuild mit DNS-Modul wäre mit fester Prüfsumme im Paket
  schwer zu halten. Der deSEC-Token wird auf die Challenge dieses einen Namens beschränkt und liegt lokal im
  Datenordner (`zertifikat.json`), nie im Repository.
- Meldi nutzt eine Subdomain wie `meldi.<name>.dedyn.io`. Am Namen selbst erlaubt deSEC keinen CNAME, an der Subdomain
  schon. So bleibt die Adresse gleich, wenn sie später per CNAME auf einen Proxy zeigt (Abschnitt 10.2).
- Ein CAA-Eintrag erlaubt nur Let's Encrypt, nur das eigene ACME-Konto und nur `dns-01` (Abschnitt 10.3).
- Die Erneuerung alle ~60 Tage braucht kurz Internet. Ohne Internet im Einsatz braucht der ELW-Router einen lokalen
  DNS-Eintrag. Router mit DNS-Rebind-Schutz (z.B. FritzBox) brauchen eine Ausnahme.

Dieser Schritt lohnt sich auch ohne NetBird: Er löst „HTTPS ohne Zertifikatsinstallation“ im ELW-WLAN.

## 6. NetBird im Betrieb

- **Konto der Feuerwehr,** nicht privat, an eine Funktion gebunden (z.B. ein Postfach der Feuerwehr). Im Free-Plan bis
  5 Nutzer. Die Handys der Melder sind keine NetBird-Nutzer, sie greifen nur über den Proxy zu.
- **Client auf dem ELW-Rechner:** der NetBird-Client für Windows. Er läuft vermutlich als Dienst und damit
  unabhängig vom Startfenster. Das Startfenster fragt seinen Status ab und zeigt „Fernzugriff verbunden“ bzw. „nur
  WLAN“. Ob sich der Proxy-Dienst wie Caddy an das Startfenster koppeln lässt (z.B. über `netbird expose` als
  Kindprozess), klärt die Recherche (Abschnitt 10). Grundsatz wie bei E6: Fernzugriff nur, solange das Startfenster
  offen ist.
- **Proxy-Dienst:** TLS-Durchleitung auf `ELW-Rechner:<port>`, ohne NetBird-Anmeldung, mit Länderfilter Deutschland,
  falls verfügbar. Die Einrichtung wird in `betrieb.md` als Prüfliste festgehalten.
- **Firewall:** Caddy muss auf der NetBird-Schnittstelle lauschen, nicht nur auf `127.0.0.1`. Der NetBird-Client
  öffnet in der Windows-Firewall alle Ports auf seiner IP. Was ankommt, regeln die NetBird-Richtlinien, die
  Standardrichtlinie „All“ deshalb einschränken.
- **Installer und Paket:** Ob der NetBird-Client ins Release-Paket kommt oder einmalig von Hand installiert wird, hängt
  von seiner Installationsart ab. Seine Version pflegt Dependabot nicht.
- **Ohne Internet** läuft Meldi im ELW-WLAN weiter, nur der Fernzugriff fehlt.

## 7. Datenschutz

| Beteiligter | Sieht | Vertrag |
|---|---|---|
| NetBird GmbH (Berlin, deutsches Recht) | IP-Adressen der Handys, Hostname, Zeitpunkte, Datenmengen | DPA laut Nutzungsbedingungen § 13. Ob er im Free-Plan gilt und wie er abgeschlossen wird, ist zu klären. |
| AWS (Hosting von NetBird, EU/EWR) | wie NetBird | Unterauftragnehmer von NetBird |
| deSEC e.V. (Berlin) | DNS-Abfragen der Resolver, keine Inhalte und in der Regel nicht die Handys selbst | voraussichtlich keine Auftragsverarbeitung |
| Let's Encrypt | nur den Hostnamen (öffentlich in den CT-Logs) | keine Auftragsverarbeitung |

Für die/den Datenschutzbeauftragten: Verzeichnis von Verarbeitungstätigkeiten und TOMs um den Fernzugriff ergänzen.
Argument für eine schlanke Bewertung: Der Proxy transportiert nur verschlüsselten Verkehr, ähnlich einem
Telekommunikationsanbieter.

## 8. Umsetzung in Schritten

Schritte 1 und 2 sind im [Umsetzungsplan](plan-zugang-zertifikat.md) ausgearbeitet.

1. **Zugang per QR-Code:** Migration für die Codes, Prüfung beim Login, `funktionen` nur mit Code, Fragment lesen und
   entfernen, Anzeige im Startfenster und in der ELW-Ansicht, Code ersetzen, Weitergeben vom Melder-Handy. Läuft im
   ELW-WLAN und erledigt „Zugriff regeln“.
2. **Zertifikat über deSEC:** `lego` im Paket, zweites Caddyfile mit Datei-Zertifikat, lokaler DNS-Eintrag. Handys im WLAN brauchen
   danach kein Zertifikat mehr.
3. **NetBird-Test mit Übungsdaten:** Proxy im Durchleitungsmodus von Hand einrichten, über Mobilfunk mit Android und
   iPhone testen, Wartezeiten und Uploads messen.
4. **Einbindung:** Status im Startfenster, Kopplung an das Startfenster, Prüfliste in `betrieb.md`, Firewall,
   Rauchtest.
5. **Abstimmung** mit der/dem Datenschutzbeauftragten, danach Freigabe für echte Einsätze.

**Tests** (nach den Konventionen in `CLAUDE.md`):

- `test_rechte.py`: Die `MATRIX` bekommt die Dimension „Zugangscode“: kein Code, falscher Code, Code einer anderen
  Rolle, ersetzter Code. Ein Melder-Code mit Rolle `elw` ergibt `403`.
- `test_api.py`: Login mit und ohne Code, `funktionen` ohne Code, Code ersetzen beendet die Sitzungen, die mit dem
  alten Code entstanden sind, Begrenzung von Fehlversuchen.
- `test_regeln.py`: Der Code landet nie in Logs, in der Einsatzablage oder in API-Antworten an Rollen, die ihn nicht
  sehen dürfen.
- UI-Test: QR-Adresse öffnen, Fragment ist danach aus der Adressleiste verschwunden, anmelden, Nachricht senden, ELW
  sieht sie. Der `waechter` prüft, dass der Code nicht in `localStorage` oder `sessionStorage` steht.

## 9. Verworfene und zurückgestellte Alternativen

| Variante | Warum nicht (jetzt) |
|---|---|
| Cloudflare Tunnel + Verschlüsselung in der App | Cloudflare beendet TLS und liefert die App selbst aus. Eine veränderte App könnte den Schlüssel abgreifen. Dazu viel eigener Krypto-Code (Umschlag-Middleware, `blob:`-Anhänge, WebSocket). Kostenlos nur mit eigener Domain bei Cloudflare. |
| Cloudflare Quick Tunnel | Laut Cloudflare nur für Tests, ohne Zusagen, ohne Konto und damit ohne Vertrag |
| Tailscale Funnel | Technisch passend (TLS endet auf dem Rechner). Der kostenlose Tarif gilt aber nur für Privatleute „at home“, der Vertrag zur Auftragsverarbeitung nur bei geschäftlicher Nutzung, US-Anbieter. Bleibt Rückfallebene. |
| VPN-App auf den Handys (WireGuard, NetBird-Client) | Installation auf Privathandys |
| Eigener Server mit frp, Pangolin oder selbst betriebenem NetBird | Ein Server mit öffentlicher IP kostet (ab ca. 4 € im Monat). Ausweg, falls die NetBird Cloud wegfällt. |
| Direkt über IPv6 ins ELW | Deutsche Mobilfunknetze blockieren eingehende Verbindungen außer in Geschäftstarifen |

## 10. Ergebnis der Recherche (29.11.2026)

**NetBird ist für den Einsatz derzeit nicht tragfähig.** Für einen Test mit Übungsdaten wäre es denkbar. Die Schritte 1
und 2 (Zugang per QR-Code, Zertifikat über deSEC) sind davon nicht betroffen und werden umgesetzt.

### 10.1 Blocker

1. **Nutzungsbedingungen schließen Notfalldienste aus.** ToS § 3.1: „Reverse Proxy is not designed or intended for:
   … Emergency services infrastructure; … Customer agree not to use Reverse Proxy in such high-risk activities.“ Eine
   Melder-Software für Einsätze fällt sehr wahrscheinlich darunter. Ohne schriftliche Ausnahme kein Betrieb.
2. **TLS-Durchleitung auf Port 443 ist in der NetBird Cloud defekt.** GitHub-Issue #6068 ist seit 04.05.2026 offen,
   zuletzt bestätigt am 04.11.2026 für `eu1.netbird.services`. Der Fix (PR #6803) ist seit Juli nicht gemergt. Auf
   anderen Ports (z.B. 10443) gemischte Berichte. Der Port stünde dann in der Adresse.

### 10.2 Weitere Ergebnisse

| Thema | Ergebnis |
|---|---|
| Free-Plan | Reverse Proxy, eigene Domains und TLS-Modus stehen nicht auf der Preisseite. Ein Nutzer berichtet vom Betrieb im Free-Plan. Ausdrücklich bestätigt ist nichts. |
| Reife | Beta, in der Cloud erst seit Frühjahr 2026. Kein SLA, „best-effort“, Kündigung mit 14 Tagen Frist. Die Statusseite überwacht den Proxy nicht und zeigt seit Dezember 2025 mehrere Ausfälle des Managements von mehreren Stunden. Weitere offene Issues zu 502-Fehlern und TLS-Fehlern in der Cloud. |
| Grenzen | „Shared, best-effort basis“, Bandbreite und Verbindungen dürfen begrenzt werden, „usage-based pricing“ möglich. Keine Zahlen. Leerlauf-Timeout 5 min, der Live-Kanal pingt alle 20 s. |
| `netbird expose` | Kann TLS durchleiten, öffentlich ohne Anmeldung, lebt nur so lange wie der Prozess. Das passt grundsätzlich zum Startfenster. Fällt aber das NetBird-Management aus, endet die Freigabe. Keine Zugriffsbeschränkungen (Länder, IP). |
| Windows-Client | Dienst als LocalSystem, Installation mit Adminrechten, unbeaufsichtigt per Setup-Key. Status per `netbird status --json`. Mindestens v0.76.0 (Sicherheitsfix). Caddy muss auf der NetBird-Schnittstelle lauschen. Der Client öffnet in der Windows-Firewall alle Ports auf der NetBird-IP, den Rest regeln die NetBird-Richtlinien. |
| Standort | Proxy-Knoten `eu1.netbird.services` bei OVH (Deutschland), Relay und Management bei UpCloud (Frankfurt), Management zusätzlich mit Adressen außerhalb der EU. Unterauftragsverarbeiter-Liste nicht öffentlich lesbar. |
| Protokolle | Je Verbindung: Zeit, Hostname, Dauer, Datenmengen, Quell-IP und daraus abgeleiteter Ort. In der Cloud 7 Tage aufbewahrt. |
| DPA | In den ToS erwähnt (§ 13), Text nicht öffentlich, Geltung im Free-Plan unklar. Die ToS gelten für Unternehmer im Sinne des BGB. Vertragspartner wäre die Gemeinde. |
| deSEC | Kein CNAME am Namen selbst (Apex), wohl aber an einer Subdomain: `meldi.<name>.dedyn.io CNAME eu1.netbird.services.`. Einzelne CNAMEs statt Wildcard, sonst greift er neben dem `_acme-challenge`-Eintrag nicht. Namen ohne Änderung über sechs Monate löscht deSEC nach Warnung per E-Mail. |

### 10.3 Korrektur am Bedrohungsmodell

Zeigt der Name per CNAME auf NetBird, läuft der Verkehr dorthin. NetBird könnte sich dann per `http-01` oder
`tls-alpn-01` selbst ein Zertifikat für unseren Namen ausstellen lassen. Die Aussage in Abschnitt 3, dass dafür die
DNS-Hoheit nötig wäre, stimmt so nicht. Abhilfe: ein **CAA-Eintrag** am Namen, der nur Let's Encrypt, nur unser
ACME-Konto und nur `dns-01` erlaubt (`0 issue "letsencrypt.org; accounturi=…; validationmethods=dns-01"`). Das schützt
auch ohne NetBird und ist deshalb in Schritt 2 eingeplant.

### 10.4 Wie es weitergeht

- **Fragen an NetBird** (per E-Mail, erst wenn der Fernzugriff wieder Thema ist):
  1. Gilt der Ausschluss „Emergency services infrastructure“ auch für die Melder-Software einer Freiwilligen Feuerwehr?
     Gibt es eine schriftliche Ausnahme?
  2. Wann ist die TLS-Durchleitung auf Port 443 behoben (#6068, #6803)? Welche Ports gehen heute verlässlich?
  3. Sind Reverse Proxy, eigene Domains, TLS-Modus und Zugriffsbeschränkungen im Free-Plan dauerhaft enthalten?
     Geplante Preise und konkrete Grenzen?
  4. DPA: Text, Abschluss, Geltung im Free-Plan, Unterauftragsverarbeiter (OVH?), Protokollierung über die 7 Tage
     Access Logs hinaus
  5. Konditionen für öffentliche Träger oder Gemeinnützige, Gemeinde als Vertragspartner
- **Gleiche Frage an Tailscale stellen:** Die Bedingungen für Funnel auf Notfalldienste prüfen, bevor es zur
  Rückfallebene wird.
- **Bis dahin:** Betrieb nur im ELW-WLAN, mit QR-Zugang und deSEC-Zertifikat. Melder außer Reichweite melden per Funk.
- **Alternative mit Kosten**, falls eine Freigabe ausbleibt: eigener Proxy-Knoten auf einem Server mit öffentlicher IP
  (NetBird „Bring your own proxy“ oder frp). Damit liegen Standort, Protokolle und Bedingungen in eigener Hand.
