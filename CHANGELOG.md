# Änderungen

Neue Einträge kommen unter „Unveröffentlicht“. Beim Release macht `tools/paket.py setze-version` daraus einen
Abschnitt mit Version und Datum.

## Unveröffentlicht

- Zugang per QR-Code: Jeder Einsatz hat je einen Code für Melder, Beobachter und ELW. Ohne gültigen Code ist keine
  Anmeldung möglich. Das Startfenster zeigt den Melder-Code, die ELW-Ansicht unter „Zugang“ alle drei, und Melder geben
  ihren Code über „Weiteren Melder hinzufügen“ weiter. Das ELW kann jeden Code ersetzen, wer mit dem alten angemeldet
  ist, wird sofort abgemeldet. Nach dem Update sind alle bisherigen Anmeldungen beendet.
- Windows-Installationspaket mit Installer: installiert nach `C:\Meldi`, sichert bei Updates die Datenbanken und kann
  auf die vorige Version zurückgehen.
- Das Startfenster zeigt die installierte Version an.
