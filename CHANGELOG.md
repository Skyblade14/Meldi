# Änderungen

Neue Einträge kommen unter „Unveröffentlicht“. Beim Release macht `tools/paket.py setze-version` daraus einen
Abschnitt mit Version und Datum.

## Unveröffentlicht

- Das deSEC-Zertifikat holt und erneuert jetzt Caddy selbst, mit dem deSEC-Modul im eigenen Build, statt des Programms lego
  (das aus dem Paket verschwindet). Für den Betrieb ändert sich wenig: Erneuert Caddy im Betrieb, bleibt die Verbindung
  der Handys bestehen (kein Neustart mehr), und Caddy bedient ohne Internet mit dem vorhandenen Zertifikat weiter.
  Fehlt es beim Start, wartet das Startfenster wie bisher höchstens 180 s und fällt dann auf die lokale
  Zertifizierungsstelle zurück. Das Zertifikat liegt jetzt in `data/caddy/` statt in `data/zertifikat/`. Der alte Ordner
  wird nicht mehr gelesen und darf gelöscht werden. Caddy legt ein neues ACME-Konto an: Ein schon gesetzter CAA-Eintrag
  mit `accounturi` braucht die neue Konto-URI (Ort in `docs/betrieb.md`). Caddy läuft jetzt ohne Verwaltungsschnittstelle
  (`admin off`). Für Nutzer mit eigenem Caddy gibt es ein Beispiel mit deSEC (`deploy/beispiele/Caddyfile.desec-eigen`).
- Caddy im Paket ist jetzt Meldis eigener Build (offizielles Caddy v2.11.7 plus deSEC-Modul) statt des Downloads von
  caddyserver.com. Für Nutzer ändert sich nichts. Gebaut wird mit `python tools/caddy_bauen.py` (siehe `docs/entwicklung.md`).
- Alle QR-Codes an einer Stelle: Die ELW-Ansicht zeigt unter „Zugang“ jetzt auch den Code für das Zertifikat (nur mit
  der lokalen Zertifizierungsstelle), und jeder Code lässt sich mit „Drucken“ einzeln ausdrucken. Das Startfenster
  zeigt keine QR-Codes mehr und verweist auf „Zugang“.
- Meldi hat ein Logo: die Wortmarke „meldi“ mit sendendem i-Punkt. Das „i“ ist das Icon im Browser-Tab aller
  Seiten. Die README richtet sich jetzt an Feuerwehren, die Entwicklung steht in `docs/entwicklung.md`.
- HTTPS ohne Zertifikat auf den Handys: Mit einer `zertifikat.json` im Datenordner holt das Startfenster über deSEC
  ein Zertifikat von Let's Encrypt für einen eigenen Namen unter `dedyn.io`. Ohne die Datei bleibt alles wie bisher. Klappt das Holen nicht, nimmt Caddy die
  lokale Zertifizierungsstelle. Das Startfenster zeigt die Gültigkeit und warnt, wenn die Erneuerung fehlschlägt oder
  der Name nicht auf den Rechner zeigt. Einrichtung in `docs/betrieb.md`.
- Zugang per QR-Code: Jeder Einsatz hat je einen Code für Melder, Beobachter und ELW. Ohne gültigen Code ist keine
  Anmeldung möglich. Das Startfenster zeigt den Melder-Code, die ELW-Ansicht unter „Zugang“ alle drei, und Melder geben
  ihren Code über „Weiteren Melder hinzufügen“ weiter. Das ELW kann jeden Code ersetzen, wer mit dem alten angemeldet
  ist, wird sofort abgemeldet. Nach dem Update sind alle bisherigen Anmeldungen beendet.
- Windows-Installationspaket mit Installer: installiert nach `C:\Meldi`, sichert bei Updates die Datenbanken und kann
  auf die vorige Version zurückgehen.
- Das Startfenster zeigt die installierte Version an.
