<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/logo/meldi-dunkel.svg">
    <img src="docs/logo/meldi.svg" alt="Meldi" width="300">
  </picture>
</h1>

<p align="center">
  <strong>Der digitale Meldeblock für den Einsatzleitwagen.</strong><br>
  Sprechen statt schreiben. Live im ELW statt zu Fuß. Alles bleibt im Fahrzeug.
</p>

---

## Warum Meldi?

Im Einsatz schreiben Melder ihre Nachrichten auf Papier, laufen damit zum ELW, und dort wird alles noch
einmal abgetippt. Das kostet Zeit, und Handschrift im Regen ist schwer zu lesen.

Mit Meldi spricht der Melder die Nachricht ins **eigene Smartphone**. Meldi schreibt sie mit, und sie erscheint
**sofort im ELW**, mit Uhrzeit, Absender und laufender Nummer. Fotos von der Einsatzstelle kommen gleich mit.

## So läuft ein Einsatz mit Meldi

1. **ELW-Rechner starten.** Ein Klick auf „Meldi“, Einsatzordner auf der NAS wählen, Einsatznamen eintragen. Fertig.
2. **QR-Code scannen.** Die Melder scannen den Code vom Bildschirm im ELW und tragen Name und Funktion ein.
   Keine App, kein Konto, kein Passwort. Es reicht der Browser auf dem Handy.
3. **Nachricht einsprechen.** Mikrofon-Taste drücken, „An Einsatzleitung …“ sagen, Inhalt sprechen, absenden.
   Jedes Feld lässt sich auch tippen oder korrigieren.
4. **Im ELW mitlesen.** Neue Nachrichten erscheinen live. Das ELW-Personal liest sie, hakt sie ab und überträgt
   Text und Fotos mit wenigen Klicks nach EDP Web.

Meldi kümmert sich nur um diesen Weg von der Einsatzstelle ins ELW. Für Stabsarbeit, Einsatztagebuch und Lage bleibt die
Einsatzleitsoftware zuständig.

## Drei Ansichten

| | Für wen | Was man sieht und tut |
|---|---|---|
| **Melder** | Handy | Nachricht per Sprache erfassen: An, Inhalt, Fotos. Weitere Melder per QR-Code vom eigenen Bildschirm einladen. |
| **ELW** | Rechner im ELW | Eingang aller Nachrichten mit Status *neu → erledigt*, Filter, Suche, Protokoll, Übernahme nach EDP Web per Kopierknopf je Feld. |
| **Beobachter** | Handy | Alle Nachrichten live mitlesen und durchsuchen, ohne etwas zu ändern. |

## Ihre Daten bleiben im Einsatz

Meldi ist für sensible Einsatzdaten gebaut. Deshalb gilt ohne Ausnahme:

- 🔒 **Keine Cloud.** Meldi läuft auf dem Rechner im ELW, die Ablage liegt auf der NAS daneben. Im Einsatz braucht
  Meldi kein Internet.
- 🎙️ **Spracherkennung vor Ort.** Die Aufnahmen werden auf dem ELW-Rechner in Text umgewandelt, nicht bei Google,
  Apple oder einem anderen Anbieter.
- 📵 **Kaum etwas bleibt auf dem Handy.** Nur Nachrichten, die gerade nicht übertragen werden können, warten auf dem
  Gerät. Sie werden gelöscht, sobald das ELW sie bestätigt hat, beim Abmelden oder spätestens nach 48 Stunden.
- 🎫 **Zugang nur mit QR-Code oder Passwort.** Jeder Einsatz hat eigene Codes für Melder und Beobachter. Das ELW kann sie
  jederzeit ersetzen und damit alle Geräte abmelden. Weitere ELW-Plätze melden sich mit einem Passwort an.
- 📜 **Lückenlos nachvollziehbar.** Jede Änderung an einer Nachricht wird protokolliert und lässt sich nicht löschen.
  Maßgeblich ist die Uhrzeit des ELW-Rechners.

## Auch im Funkloch

Reißt die Verbindung zum ELW ab, sammelt das Handy die Nachrichten. Gesprochenes wird als Aufnahme aufgehoben und
erst im ELW in Text umgewandelt. Die Nachrichten stehen unter „Nicht übermittelt“. Sobald das Handy wieder Verbindung
hat, öffnet der Melder sie, prüft den erkannten Text und tippt selbst auf „Absenden“: Es geht nie etwas von selbst raus.
Als Zeit der Meldung gilt, wann sie aufgenommen wurde, nicht wann sie ankam. Die Melder-Seite startet sogar ohne Verbindung, wenn sie vorher einmal im ELW-WLAN geöffnet
und neu geladen wurde, nicht im privaten Tab (siehe [Hinweise für die Melder](docs/betrieb.md#hinweise-für-die-melder-kurzanleitung)).

## Was man braucht

- **Einen Windows-Rechner** (Windows 10 oder 11, 64 Bit) im ELW. Ein normaler Büro-PC genügt, eine Grafikkarte ist nicht
  nötig.
- **Eine NAS** im selben Netz für Aufnahmen, Fotos und Protokolle.
- **WLAN im Fahrzeug**, in das sich die Handys einbuchen.
- **Smartphones** mit aktuellem Browser (Chrome unter Android, Safari auf dem iPhone).

Internet braucht nur die Einrichtung: die Installation und der Download des Sprachmodells (0,9 bis 4,3 GB) im Startfenster, nur auf Klick.

## Installation

1. Unter [Releases](https://github.com/Skyblade14/Meldi/releases) das aktuelle Paket `meldi-<Version>-windows-x64.zip`
   laden und entpacken.
2. `installieren.cmd` doppelklicken. Der Installer richtet alles ein und legt die Verknüpfung „Meldi“ auf den Desktop.
3. NAS und HTTPS einrichten.

Die ausführliche Anleitung mit Update, Rückweg zur vorigen Version, NAS und Reverse Proxy (HTTPS) steht in
**[docs/betrieb.md](docs/betrieb.md)**.

## Stand

> [!IMPORTANT]
> Meldi ist in der **Erprobung**. Bitte nur für Übungen und Tests mit Übungsdaten verwenden. Was vor dem ersten echten
> Einsatz noch fehlt, etwa die Abstimmung mit der/dem Datenschutzbeauftragten, steht in der [Roadmap](ROADMAP.md).

## Mehr lesen

| | |
|---|---|
| [Betrieb und Installation](docs/betrieb.md) | Einrichtung, Einsatz starten, Zugang, NAS, Reverse Proxy, Datenschutz im Betrieb |
| [Änderungen](CHANGELOG.md) | Was sich mit jeder Version geändert hat |
| [Roadmap](ROADMAP.md) | Was als Nächstes kommt |
| [Entwicklung](docs/entwicklung.md) | Für alle, die am Code mitarbeiten wollen |

## Mitmachen

⭐ Gefällt dir Meldi? Ein Stern auf GitHub hilft anderen Feuerwehren, THW-Ortsverbänden und Rettungsdiensten, es zu
finden. Fragen, Ideen und Fehlerberichte gern als [Issue](https://github.com/Skyblade14/Meldi/issues).

## Lizenz

Meldi ist freie Software unter der [GNU Affero General Public License v3.0](LICENSE).
