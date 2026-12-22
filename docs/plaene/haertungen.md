# Plan: Fünf Härtungen aus dem Sicherheitsreview (Paket 2)

Stand: 22.12.2026 · Heikel: ja (`api/deps.py`, `services/ablage.py`, `services/message_service.py`, `main.py`) · Prüfstufe: voll **und** mutation

## Ziel (Kontext)

Ein Sicherheitsreview der Sitzung „secur“ hat kleinere Lücken im bestehenden Code gefunden. Danach gilt:

1. Niemand kann über Zeilenumbrüche falsche Zeilen in `nachricht.txt` erzeugen (z. B. eine zweite Eingangszeit).
2. Nachrichten nur aus Leerzeichen bekommen keine laufende Nummer mehr.
3. Die API-Doku (`/api/docs`, `/redoc`, `/api/openapi.json`) gibt es nicht mehr. Sie war ohne Anmeldung offen und verwies auf CDNs.
4. Der Installer erkennt ein laufendes Meldi auch auf einem anderen Port als 8000 und sichert keine Datenbank im Betrieb.
5. Den Live-Kanal (WebSocket) können nur Seiten von Meldi selbst öffnen.

## Kein Ziel

- `api/speech.py`, `api/uploads.py`, `stt/`, Body-Limit, Obergrenze für vorläufige Uploads: Paket 1 bzw. Sitzung „planner“.
- Origin-Prüfung für POST und PUT: geht als Folgeaufgabe an „secur“.
- Änderungen am Frontend, Datenbankmigration, Umschreiben schon vorhandener Ablagen.
- PR #62 bleibt unberührt.

## Entscheidungen

- **Steuerzeichen in einzeiligen Feldern werden durch ein Leerzeichen ersetzt, nicht abgelehnt** (Nutzer): Die Nachricht soll
  ankommen, und ein unsichtbares Zeichen könnte der Melder nicht finden. Bleibt nichts übrig: 422.
- **Tabulatoren bleiben**: Sie lassen sich in ein Eingabefeld einfügen und erzeugen keine neue Zeile. Würde der Server sie ändern,
  meldete das Formular fälschlich „Bereits als Nr. … übermittelt“ (`MessageForm.vue`, Vergleich nach dem Senden).
- **`rohtext` und `modell` werden nie abgelehnt und unverändert gespeichert**, erst `nachricht.txt` macht sie einzeilig. Der Rohtext ist
  die „unveränderte STT-Ausgabe“, eine Ablehnung könnte der Melder nicht beheben.
- **`nachricht.txt` sichert sich zusätzlich selbst ab**: So sind auch alte Datenbankeinträge beim Neuaufbau und die
  Einsatzbezeichnung aus dem Startfenster abgedeckt.
- **Der Inhalt wird in `nachricht.txt` eingerückt** (zwei Leerzeichen): Nicht eingerückte Zeilen stammen damit immer von Meldi.
- **API-Doku ganz abschalten, ohne Schalter**: Unter der CSP läuft sie ohnehin nicht, und `create_app().openapi()` geht in der Entwicklung weiter.
- **Fehlender `Origin` ist erlaubt**: Browser senden ihn beim WebSocket immer, ohne ihn kommt nur ein Programm, das kein fremdes Cookie hat.
- **`Origin` gilt, wenn er zum `Host` oder zu `MELDI_ADRESSE` passt**: `Host` deckt localhost, `npm run dev` und LAN-Test ab,
  die Adresse einen Proxy, der den Port aus dem Host-Header streicht.
- **Installer prüft Prozesse und Port**: Der Prozess fällt auch auf, wenn der Port nach dem Start geändert wurde. Der Port deckt Prozesse
  anderer Benutzer ab, deren Pfad nicht lesbar ist.
- **Push, PR und Auto-Merge sind freigegeben** (Nutzer), Auto-Merge erst nach dem Merge von Paket 1. Das ist eine Ausnahme von `/umsetzen`.

## Umsetzung

1. **Neu: `backend/app/schemas/felder.py`** mit `einzeilig()` und den Feldtypen (siehe Schnittstellen).
2. **`schemas/message.py`**: `an: An`, `inhalt: Inhalt`. **`schemas/auth.py`**: `Name` und `FunktionName` ergänzen. `Code` bleibt.
3. **`services/message_service.py`**: die drei `.strip()` auf `data.an` und `data.inhalt` entfernen, das erledigt jetzt das Schema (sonst
   bleiben Mutanten übrig).
4. **`services/ablage.py`**, `nachricht_text()` und `_anhang_zeile()`: `einzeilig()` auf Einsatzbezeichnung, `von_funktion`,
   `von_name`, `an`, `modell` und jeden `rohtext` anwenden. `n.inhalt` mit `str.splitlines()` zerlegen (kennt auch U+0085 und
   U+2028), jede Zeile durch `einzeilig()` und mit zwei Leerzeichen einrücken. `nachricht.json` und `protokoll.jsonl` bleiben unverändert.
5. **`main.py`**: im Aufruf `FastAPI(...)` `docs_url=None, redoc_url=None, openapi_url=None`, mit kurzem Kommentar zum Warum.
6. **`api/deps.py`**: neue Funktion `eigene_herkunft()`. **`api/ws.py`**: in `elw_feed` als Erstes prüfen, noch vor der Datenbank. Bei
   Ablehnung `log.warning` mit Origin und Host (als `%r`, gegen gefälschte Logzeilen) und `ws.close(1008)` wie bei fehlenden Rechten.
7. **`tools/paket.py`, Rauchtest** (zuerst, eigener Commit). `_installiere` bekommt den Parameter `erwartet: int = 0` für den Exit-Code.
   Nach der Erstinstallation, vor dem Update:
   - Freien Port wählen, als `port` neben `adresse` in `einstellungen.json` schreiben und einen Listener darauf offen halten. Der
     Installer muss mit 1 enden, `aktiv` bleibt auf der alten Version, `versionen/<neu>` und `sicherung/<alt>` gibt es nicht.
   - Listener schließen, aus `aktiv\backend\.venv` `python.exe -c "input()"` mit `stdin=PIPE` starten. Der Installer muss wieder mit 1 enden.
     Danach stdin schließen und auf das Ende warten.
   - Während des normalen Updates einen Listener auf 8000 offen halten (ist 8000 schon belegt, genügt das). Das Update muss trotzdem
     gelingen: Ein fremdes Programm auf 8000 darf nicht blockieren, wenn Meldi anders eingestellt ist.
8. **`deploy/installieren.ps1`**:
   - `Eingestellter-Port`: liest `port` aus `$data\einstellungen.json` (UTF-8). Fehlt die Datei oder der Wert, ist das JSON kaputt oder der
     Wert keine ganze Zahl von 1 bis 65535: 8000. Vorbild: `lese_einstellungen` und `_port` in `backend/app/starter/`.
   - `Pruefe-Nicht-Laufend`: erst Prozesse suchen, deren Pfad unter `$Ziel\` liegt (`Get-Process`, Vergleich mit `StartsWith` ohne
     Groß-/Kleinschreibung, leere Pfade überspringen), dann den eingestellten Port prüfen.
   - In `Installieren` direkt vor `Sichere-Einsaetze` ein zweites Mal prüfen: Zwischen Start und Sicherung liegen Minuten.
9. **Doku**: `docs/architecture.md` (Abschnitt 5: Satz zu `/api/docs` streichen; Tabelle in Abschnitt 8, Zeile „Session“: Origin-Prüfung;
   8.6: Inhalt eingerückt), `docs/betrieb.md` und `site/doku/eigener-proxy.md` (unveränderter Host-Header ist auch für den Live-Kanal nötig),
   `docs/funktionen.md`, `CHANGELOG.md`.

## Schnittstellen

```python
# app/schemas/felder.py
def einzeilig(text: str) -> str: ...   # jede Folge aus Steuerzeichen (U+0000–U+001F ohne Tab, U+007F–U+009F, U+2028, U+2029) → ein Leerzeichen
An = ...            # 1 bis 120 Zeichen, Ränder entfernt, einzeilig
Inhalt = ...        # 1 bis 5000 Zeichen, Ränder entfernt, mehrzeilig erlaubt

# app/api/deps.py
def eigene_herkunft(ws: WebSocket) -> bool: ...
```

- Leeres `an` oder `inhalt` nach dem Entfernen der Ränder: `422`, keine Nachricht, die laufende Nummer wird nicht verbraucht.
- `eigene_herkunft`: ohne `Origin` → `True`. Sonst muss das Schema `http` oder `https` sein, und entweder stimmen Name und Port mit `Host`
  überein (ohne Groß-/Kleinschreibung, Standardport des Origin-Schemas auf beiden Seiten weggelassen), oder Schema, Name und
  Port stimmen mit `get_settings().adresse` überein. Alles andere, auch `null`, leer oder nicht lesbar → `False`, nie eine Ausnahme.
- Abgelehnter WebSocket: Schließen mit 1008 vor `accept()`, im Test `WebSocketDisconnect`.
- Logtext: `Live-Kanal abgelehnt: Origin %r passt nicht zu Host %r`
- Installer, Exit-Code 1, nur ASCII: `Meldi laeuft noch (<Prozessname>, PID <n>). Bitte zuerst das Startfenster schliessen.` bzw.
  `Meldi laeuft noch (Port <n> belegt). Bitte zuerst das Startfenster schliessen.`

## Akzeptanz

1. `an = "ELW\nEingang ELW:      01.01.2020 00:00:00"` ergibt 201. `nachricht.txt` hat genau eine Zeile, die mit `Eingang ELW:` beginnt, und
   sie enthält nicht 2020. Gespeichert ist `an` ohne Zeilenumbruch. Ebenso mit `\r\n`, `\u2028` und `\x85`.
2. Zeilenumbruch in Name und Funktion bei der Anmeldung: 200, `/api/auth/me` liefert beide einzeilig, `nachricht.txt` hat keine Zusatzzeile.
3. Zeilenumbruch in `eingabe.inhalt.rohtext` und `eingabe.inhalt.modell`: 201, `nachricht.txt` ohne nicht eingerückte Zusatzzeile,
   `nachricht.json` enthält den Rohtext unverändert.
4. `inhalt = "Zeile 1\nEingang ELW:      01.01.2020 00:00:00"`: 201, API und `nachricht.json` unverändert mehrzeilig, in `nachricht.txt` beide
   Zeilen eingerückt.
5. `an = "   "` oder `inhalt = " \n "` ergibt 422. Die nächste gültige Nachricht bekommt Nr. 1. `" ELW "` wird als `ELW` gespeichert.
6. Ein Tabulator in `an` bleibt erhalten.
7. `/api/docs`, `/api/openapi.json`, `/redoc` und `/docs/oauth2-redirect` ergeben 404, ohne Anmeldung und als ELW.
8. WebSocket als ELW **angenommen**: ohne Origin; Origin gleich Host; Host mit `:443` und Origin `https://` ohne Port;
   `localhost:5173`; andere Schreibweise; Host ohne Port, aber Origin gleich `MELDI_ADRESSE` mit Port.
9. WebSocket als ELW **abgelehnt**: andere Subdomain derselben Domain, anderer Port, `null`, leer, `http://[`, Host nur als Teil des
   Namens (`https://testserver.boese.example`), Schema `file`, `http://` statt `https://` gegenüber `MELDI_ADRESSE` bei abweichendem Host.
10. Bestehende UI-Tests mit echtem Browser zeigen weiter „● live“, auch `ui/test_verbindung.py::test_elw_ueber_localhost_mit_secure_cookie_und_websocket`.
11. Rauchtest unter Windows: die drei Fälle aus Schritt 7.

## Tests

### Integration und UI (schreibt der Tester)

- `backend/tests/test_ablage.py`: 1 (`nachricht.txt`), 2 (`nachricht.txt`), 3, 4
- `backend/tests/test_api.py`: 1 (gespeicherter Wert), 2 (`/me`), 5, 6
- `backend/tests/test_regeln.py`: 7
- `backend/tests/test_rechte.py`: 8, 9
- Kein neuer UI-Test: Es entsteht kein neuer Ablauf, Punkt 10 ist abgedeckt.

Schon vorher grün sind 6, der angenommene Teil von 8 und die Speicherung in 3 und 4. Das ist gewollt, sie schützen vor zu strengen Prüfungen.

### Unit (schreibt die Umsetzung)

- Neu `backend/tests/test_felder.py`: `einzeilig()` je Zeichenklasse, Folge wird zu einem Leerzeichen, Tab, Umlaute und Emoji bleiben.
- `backend/tests/test_ablage.py`: Einsatzbezeichnung und alter Datenbankeintrag mit Zeilenumbruch beim Neuaufbau.
- Was die Mutationstests in `deps.py` und `message_service.py` zusätzlich verlangen. Schwellen (90 und 87) nicht senken.

Kein bestehender Test wird geändert oder entfernt. Dass ein abgelehnter Eintrag im Offline-Puffer bleibt, sichert schon
`src/melder/MessageForm.test.ts › behält einen geöffneten Eintrag im Puffer, wenn der ELW ihn ablehnt (%i), …`.

## Funktionskatalog (`docs/funktionen.md`)

- Melden per Handy: „Empfänger und Inhalt dürfen nicht nur aus Leerzeichen bestehen, sonst wird die Nachricht nicht angenommen und verbraucht keine Nummer“
- Einsatzablage: „Zeilenumbrüche in Name, Funktion, Empfänger oder Rohtext können in `nachricht.txt` keine falschen Zeilen erzeugen, der Inhalt steht eingerückt“
- Rechte und Datenschutz: „Die technische API-Beschreibung ist abgeschaltet“ und „Den Live-Kanal können nur Seiten von Meldi selbst öffnen, nicht andere Dienste derselben Domain“
- Nicht automatisch geprüft, Eintrag „Windows-Installer“: Der Rauchtest prüft auch, dass der Installer bei laufendem Meldi abbricht.

## Reihenfolge, PR und Merge

- Eigener Worktree `.claude/worktrees/haertungen`, Branch `light/haertungen` von `origin/main`.
- Der Installer lässt sich nur in der CI prüfen. Deshalb kommt Schritt 8 als **letzter** Code-Commit: erst bis einschließlich Schritt 7
  pushen, PR als Entwurf anlegen und sehen, dass „Paket bauen und durchspielen“ am neuen Fall scheitert. Dann Schritt 8 pushen, der Job muss grün werden.
- Volle Läufe und Mutationstests vorher mit der Umsetzung von Paket 1 (`server-ueberlast`) abstimmen, sie sollen nicht gleichzeitig laufen.
- Ist Paket 1 gemergt: `origin/main` nachziehen, `voll` wiederholen, `gh pr merge --auto --squash`. Ist es noch offen: PR ohne
  Auto-Merge stehen lassen und dem Nutzer sagen.
- Konflikte sind in `main.py` zu erwarten (Paket 1 setzt in derselben Zeile `max_body_size`), außerdem in `docs/funktionen.md`. Beide Seiten behalten.

## Prüfung am Ende

- `python tools/regression.py voll`, `python tools/regression.py mutation`, `python tools/testschutz.py`
- Von Hand: `npm run dev` gegen ein lokales Backend, ELW-Ansicht auf `http://localhost:5173` zeigt „● live“.
- CI grün, einschließlich Rauchtest.

## Stolperfallen

- **Reihenfolge in Pydantic** (ausprobiert mit 2.14.3): `Annotated[str, StringConstraints(...), BeforeValidator(f)]` stimmt. Steht `BeforeValidator` vor
  `StringConstraints`, greift `min_length` vor dem Entfernen der Ränder, und `"   "` kommt als leerer Text durch. `f` muss Werte, die kein
  Text sind, unverändert durchreichen.
- `app.routes` listet eingebundene Router in dieser FastAPI-Version nicht mit Pfad auf. Punkt 7 deshalb über HTTP prüfen.
- Beim `TestClient` lässt sich der Host über `headers={"Host": …, "Origin": …}` setzen, das Cookie bleibt dabei erhalten. `MELDI_ADRESSE` über
  `monkeypatch.setenv` und `get_settings.cache_clear()`.
- PowerShell 5.1 mit `Set-StrictMode`: Fehlende JSON-Felder nur über `PSObject.Properties[...]` lesen, sonst bricht das Skript ab.
- Scheitert der Rauchtest, weil ein beendeter Prozess noch kurz lebt, im Rauchtest auf sein Ende warten, nicht die Prüfung im Installer lockern.
- Leak-Schutz: in Tests nur `*.beispiel.org`, `*.example` und private Adressen.

## Änderungen während der Umsetzung

- `MELDI_ADRESSE` wird beim Live-Kanal genauso verglichen wie der `Host` (Standardport, Groß-/Kleinschreibung). Der Plan
  nannte beides nur für den `Host`.
- `Name` und `FunktionName` liegen mit den anderen Feldtypen in `schemas/felder.py`, `schemas/auth.py` importiert sie.
- Zusätzliche Unit-Tests zur Herkunft am Ende von `backend/tests/test_rechte.py` (dort sieht sie auch mutmut).
- Installer: Die Markierung `.installiert` wird erst nach der Sicherung geschrieben. Sonst lehnte der nächste Aufruf nach
  einem Abbruch bei der zweiten Prüfung die Version als „schon vorhanden“ ab.
- Rauchtest: vierter Fall für die zweite Prüfung vor der Sicherung und die spätere Markierung (Befund aus dem Review).
- Offen, Folgeaufgabe: Steht in „An“ ein anderes Steuerzeichen als der Tabulator (z. B. U+2028 aus der Zwischenablage),
  speichert der Server es als Leerzeichen, und `MessageForm.vue` meldet danach fälschlich „Bereits als Nr. … übermittelt“.
  Das Formular sollte dieselben Zeichen vor dem Senden ersetzen.
