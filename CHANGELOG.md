# Änderungen

Neue Einträge kommen unter „Unveröffentlicht“. Beim Release macht `tools/paket.py setze-version` daraus einen
Abschnitt mit Version und Datum.

## Unveröffentlicht

- Meldi spricht nur noch HTTP, HTTPS macht ein Reverse Proxy, den der Betreiber selbst einrichtet (Anforderungen unter
  „Eigener Reverse Proxy“ in der Doku). Entfallen sind Meldis eigener Caddy, die Verbindungsart „Lokal“ oder „deSEC“,
  `zertifikat.json` samt lego, die lokale Zertifizierungsstelle, die Seite `/zertifikat` mit dem QR-Code dafür und die
  Umgebungsvariable `MELDI_HOST`. Der Installer fragt nicht mehr nach einer Firewall-Regel. Neu ist im Startfenster das
  Feld „Adresse für Handys“: Dort steht die HTTPS-Adresse des Proxys, sie bestimmt die Links in den QR-Codes und wird
  für den nächsten Start gespeichert. Der ELW-Rechner öffnet Meldi weiter über `http://localhost:8000`. Die älteren
  Einträge unten zu Caddy, deSEC und Zertifikat sind damit überholt.
- Sicherheitsupdate für Caddy: Die Bibliotheken der lokalen Zertifizierungsstelle (smallstep/certificates v0.31.0)
  brauchen go-jose v3 nicht mehr, für das es gegen drei DoS-Lücken keinen Fix gibt. Für Nutzer ändert sich nichts.
- Sprachmodell im Startfenster wählen und herunterladen: Unter der Verbindungsart steht der Abschnitt „Spracherkennung“
  mit Cohere Transcribe 2.0 Nano (neue Vorgabe), Cohere Transcribe 2.0 und Whisper large-v3-turbo. Fehlt das Modell,
  lädt „Herunterladen“ es mit Fortschritt (nur auf Klick, von huggingface.co, mit Prüfsumme), „Abbrechen“ hält es
  an. Ein gelber Hinweis warnt bei zu wenig Arbeitsspeicher, beim Start ohne Modell fragt das Fenster nach. Im Betrieb
  zeigt es „bereit (Modellname)“, die Technik-Ansicht und `/api/health` den Namen statt des Hub-Namens. Wer bisher
  `large-v3-turbo` nutzte, wählt es einmal im Startfenster aus.
- Sprachmodelle laden und prüfen: `meldi modell laden <kennung>` holt ein Modell in der gepinnten Revision und prüft die
  SHA-256-Prüfsumme der Gewichte (bei Abweichung werden sie gelöscht). Der Installer lädt kein Modell mehr, installiert
  aber immer die Pakete für alle Modelle (Extra `cohere`) und weist darauf hin, wenn die Microsoft Visual C++ Runtime
  fehlt.
- Caddy im Paket ist jetzt Meldis eigener Build (offizielles Caddy v2.11.7 plus deSEC-Modul) statt des Downloads von
  caddyserver.com. Für Nutzer ändert sich nichts. Gebaut wird mit `python tools/caddy_bauen.py` (siehe `docs/entwicklung.md`).
- Alle QR-Codes an einer Stelle: Die ELW-Ansicht zeigt unter „Zugang“ jetzt auch den Code für das Zertifikat (nur mit
  der lokalen Zertifizierungsstelle), und jeder Code lässt sich mit „Drucken“ einzeln ausdrucken. Das Startfenster
  zeigt keine QR-Codes mehr und verweist auf „Zugang“.
- Meldi hat ein Logo: die Wortmarke „meldi“ mit sendendem i-Punkt. Das „i“ ist das Icon im Browser-Tab aller
  Seiten. Die README richtet sich jetzt an Feuerwehren, die Entwicklung steht in `docs/entwicklung.md`.
- HTTPS ohne Zertifikat auf den Handys: Mit einer `zertifikat.json` im Datenordner holt das Startfenster über deSEC
  ein Zertifikat von Let's Encrypt für einen eigenen Namen unter `dedyn.io` und erneuert es beim Start, wenn es fällig
  ist. Das Paket enthält dafür lego. Ohne die Datei bleibt alles wie bisher. Klappt das Holen nicht, nimmt Caddy die
  lokale Zertifizierungsstelle. Das Startfenster zeigt die Gültigkeit und warnt, wenn die Erneuerung fehlschlägt oder
  der Name nicht auf den Rechner zeigt. Einrichtung in `docs/betrieb.md`.
- Zugang per QR-Code: Jeder Einsatz hat je einen Code für Melder, Beobachter und ELW. Ohne gültigen Code ist keine
  Anmeldung möglich. Das Startfenster zeigt den Melder-Code, die ELW-Ansicht unter „Zugang“ alle drei, und Melder geben
  ihren Code über „Weiteren Melder hinzufügen“ weiter. Das ELW kann jeden Code ersetzen, wer mit dem alten angemeldet
  ist, wird sofort abgemeldet. Nach dem Update sind alle bisherigen Anmeldungen beendet.
- Windows-Installationspaket mit Installer: installiert nach `C:\Meldi`, sichert bei Updates die Datenbanken und kann
  auf die vorige Version zurückgehen.
- Das Startfenster zeigt die installierte Version an.
