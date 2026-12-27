# Änderungen

Neue Einträge kommen unter „Unveröffentlicht“. Beim Release macht `tools/paket.py setze-version` daraus einen
Abschnitt mit Version und Datum.

## Unveröffentlicht

- Meldi läuft auch ohne Startfenster, z. B. auf einem Server im ELW: `meldi server`. Einsätze legt das ELW dann im Browser
  unter „Einsätze“ an, setzt sie fort, wechselt und beendet sie. ELW-Plätze bleiben beim Wechsel angemeldet, Melder und
  Beobachter scannen den neuen QR-Code. Nach dem Hochfahren läuft der letzte Einsatz weiter. Neue Einsätze liegen im
  `hauptordner` aus `einstellungen.json`. Am Startfenster ändert sich nichts.
- Weitere ELW-Plätze melden sich mit einem ELW-Passwort an, einen ELW-QR-Code gibt es nicht mehr. Das Passwort wird einmal im
  Startfenster („ELW-Passwort...“) oder mit `meldi passwort` gesetzt und gilt für alle Einsätze. „Im Browser öffnen“ geht
  weiter ohne Passwort. **Nach dem Update** gelten bisherige ELW-Codes nicht mehr, damit Angemeldete sind abgemeldet. Alte
  Ausdrucke bitte vernichten.
- Ändern (Senden, Hochladen, Status, Code ersetzen, An- und Abmelden) geht nur noch von Meldi selbst, nicht von anderen
  Diensten derselben Domain. Ein Reverse Proxy darf die Header `Sec-Fetch-Site` und `Origin` nicht entfernen oder ändern.
- Vorläufige Uploads können den ELW-Rechner nicht mehr füllen: höchstens 500 MB und 300 Fotos und Aufnahmen je
  Anmeldung, und 1 GB bleibt immer frei. Darüber lehnt der ELW Anhänge ab, sie bleiben auf dem Handy, Textnachrichten
  gehen weiter. Uploads abgelaufener Anmeldungen löscht die nächste Anmeldung.
- Härtungen: Zeilenumbrüche in Name, Funktion, Empfänger oder Rohtext erzeugen keine falschen Zeilen mehr in
  `nachricht.txt`, der Inhalt steht dort eingerückt. Nachrichten nur aus Leerzeichen werden abgelehnt. Die API-Doku
  (`/api/docs`) ist abgeschaltet. Den Live-Kanal öffnen nur Seiten von Meldi selbst: Ein Reverse Proxy muss den
  Host-Header unverändert weitergeben. Der Installer erkennt ein laufendes Meldi auch auf einem anderen Port.
- Ein einzelnes Gerät kann den Server nicht mehr lahmlegen: Auf die Spracherkennung warten höchstens 12 Aufnahmen,
  3 je Anmeldung. Weitere werden abgelehnt, ein gesprochener Inhalt bleibt auf dem Handy und wird später erkannt. Zu
  lange Aufnahmen werden schon beim Einlesen abgebrochen. Zu große Anfragen lehnt der Server ab, bevor er sie ganz
  annimmt, auch ohne Anmeldung.
- Meldi spricht nur HTTP, HTTPS für die Handys macht ein Reverse Proxy, den der Betreiber selbst einrichtet (Anforderungen
  unter „Eigener Reverse Proxy“ in der Doku). Seine Adresse steht im Startfenster im Feld „Adresse für Handys“, sie
  bestimmt die Links in den QR-Codes und wird für den nächsten Start gespeichert. Der ELW-Rechner öffnet Meldi über
  `http://localhost:8000`.
- Sprachmodell im Startfenster wählen und herunterladen: Unter der Adresse für Handys steht der Abschnitt „Spracherkennung“
  mit Cohere Transcribe 2.0 Nano (neue Vorgabe), Cohere Transcribe 2.0 und Whisper large-v3-turbo. Fehlt das Modell,
  lädt „Herunterladen“ es mit Fortschritt (nur auf Klick, von huggingface.co, mit Prüfsumme), „Abbrechen“ hält es
  an. Ein gelber Hinweis warnt bei zu wenig Arbeitsspeicher, beim Start ohne Modell fragt das Fenster nach. Im Betrieb
  zeigt es „bereit (Modellname)“, die Technik-Ansicht und `/api/health` den Namen statt des Hub-Namens. Wer bisher
  `large-v3-turbo` nutzte, wählt es einmal im Startfenster aus.
- Sprachmodelle laden und prüfen: `meldi modell laden <kennung>` holt ein Modell in der gepinnten Revision und prüft die
  SHA-256-Prüfsumme der Gewichte (bei Abweichung werden sie gelöscht). Der Installer lädt kein Modell mehr, installiert
  aber immer die Pakete für alle Modelle (Extra `cohere`) und weist darauf hin, wenn die Microsoft Visual C++ Runtime
  fehlt.
- Alle QR-Codes an einer Stelle: Die ELW-Ansicht zeigt sie unter „Zugang“, jeder Code lässt sich mit „Drucken“ einzeln
  ausdrucken. Das Startfenster zeigt keine QR-Codes und verweist auf „Zugang“.
- Meldi hat ein Logo: die Wortmarke „meldi“ mit sendendem i-Punkt. Das „i“ ist das Icon im Browser-Tab aller
  Seiten. Die README richtet sich jetzt an Feuerwehren, die Entwicklung steht in `docs/entwicklung.md`.
- Zugang per QR-Code: Jeder Einsatz hat je einen Code für Melder, Beobachter und ELW. Ohne gültigen Code ist keine
  Anmeldung möglich. Die ELW-Ansicht zeigt unter „Zugang“ die für Melder und Beobachter, und Melder geben
  ihren Code über „Weiteren Melder hinzufügen“ weiter. Das ELW kann jeden Code ersetzen, wer mit dem alten angemeldet
  ist, wird sofort abgemeldet. Nach dem Update sind alle bisherigen Anmeldungen beendet.
- Windows-Installationspaket mit Installer: installiert nach `C:\Meldi`, sichert bei Updates die Datenbanken und kann
  auf die vorige Version zurückgehen.
- Das Startfenster zeigt die installierte Version an.
