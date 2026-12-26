# Plan: ELW-Zugang per Passwort, ELW-QR-Code entfällt

Stand: 26.12.2026, vom Nutzer freigegeben · Heikel: ja (`api/deps.py`, `auth_service.py`, `zugang_service.py`, Migration, `pyproject.toml`) ·
Prüfstufe: voll **und** mutation

## Ziel

Weitere ELW-Plätze melden sich unter `/elw/` mit einem ELW-Passwort an statt mit einem QR-Code. Das Passwort wird einmal am
Server gesetzt (Befehl `meldi passwort` oder Startfenster) und gilt für alle Einsätze. Melder und Beobachter
scannen weiter ihren QR-Code. Unter „Zugang“ stehen nur noch diese beiden Codes, damit niemand versehentlich ELW-Rechte
weitergibt.

Erster von drei Plänen, jeder ein eigener PR:

1. **Dieser Plan.**
2. `einsatzverwaltung-browser`: Einsatz im Browser anlegen, auflisten, fortsetzen und wechseln (Server startet dafür neu, die
   ELW-Anmeldung übersteht den Wechsel, fester Hauptordner mit „lokal anlegen“ bei NAS-Ausfall). Damit läuft Meldi auf einem Server im ELW ohne
   Startfenster.
3. `startfenster-schlank`: Einsatzliste und Ordnerwahl aus dem Startfenster entfernen.

## Kein Ziel

- Alles aus den Plänen 2 und 3. Die Anmeldung gilt weiter je Einsatz, 24 h.
- Passwort je Person, Passwort im Browser setzen oder ändern, Passwort zurücksetzen per Mail o. ä.
- Melder- und Beobachter-Anmeldung, Offline-Puffer, Service Worker.
- „Im Browser öffnen“ im Startfenster: geht weiter ohne Passwort.

## Entscheidungen

- **Ein gemeinsames Passwort, am Server gesetzt** (Nutzer, 26.12.): Im Browser könnte es setzen, wer im WLAN zuerst da ist.
- **Einmal setzen, nicht bei jedem Start** (Nutzer, 26.12.): Ein Server im ELW startet, ohne dass jemand davor sitzt.
- **Der ELW-Code bleibt intern für das Startfenster.** Er wird weiter je Einsatz erzeugt und geht nur an das Startfenster
  (`/api/zugang/starter`) und die Ausgabe von `meldi zugang` am Server. Kein Link, kein QR-Bild und kein Druck mehr im Browser. So bleibt
  „Im Browser öffnen“ unverändert.
- **`POST /api/zugang/elw/ersetzen` bleibt**, nur ohne Knopf: beendet Anmeldungen, die über das Startfenster entstanden sind.
- **Alte ELW-Codes enden mit dem Update** (Migration): Gedruckte oder fotografierte ELW-QR-Codes eines laufenden Einsatzes gälten sonst weiter.
- **Ein neues Passwort beendet alle Anmeldungen, die mit dem alten entstanden sind**, auch im Live-Kanal. Anmeldungen über das
  Startfenster bleiben. Umsetzung über eine zufällige Kennung (`stand`), die sich bei jedem Setzen ändert: Das Setzen läuft in einem
  anderen Prozess als der Server und kennt die Datenbank nicht.
- **Eigene Datei `<MELDI_DATA_DIR>/elw-passwort.json`**, nicht `einstellungen.json`: Die schreibt der Betreiber von Hand und gibt sie bei Fragen weiter.
- **scrypt aus der Standardbibliothek** (`n=2**14, r=8, p=5`, rund 0,6 s): keine neue Abhängigkeit, bleibt unter dem Speicherlimit von OpenSSL.
- **12 bis 128 Zeichen**, sonst keine Regeln. Unicode NFC, damit Umlaute von jedem Gerät gleich ankommen. Leerzeichen bleiben erhalten.
- **Sperre je Absenderadresse**: 5 Versuche in 60 s, danach 60 s gesperrt, **auch für das richtige Passwort**. Die Sperre für Codes
  (`Fehlversuche`) lässt Richtige durch und bremst Raten daher nicht. Je Adresse statt global, sonst könnte ein Handy das ELW aussperren.
  Die Adresse kommt aus `request.client.host`, uvicorn wertet `X-Forwarded-For` nur von `proxy_adressen` aus. Setzt der
  Proxy den Header nicht, teilen sich alle Geräte eine Sperre. Bestehende Anmeldungen und das Startfenster betrifft sie nie.
- **403 bei falschem Passwort, nicht 401**: 401 behandelt das Frontend als abgelaufene Sitzung.
- **Keine Funktionsliste vor der Passwort-Anmeldung**: Das Feld ist mit „ELW“ vorbelegt und frei änderbar.

## Umsetzung

Offene PRs #69, #70 und #71 berühren dieselben Dokumente. Von `origin/main` abzweigen, was dort gemergt ist, gilt.

1. **`backend/app/passwort.py`** (neu, nur Standardbibliothek, keine Importe aus `app`, damit Server, CLI und Startfenster es nutzen
   dürfen): Datei lesen und schreiben, prüfen, `Passwortbremse`. Schreiben atomar wie `starter/einstellungen.py::schreibe_einstellung`, unter
   Linux mit Rechten `0600` von Anfang an, `PermissionError` beim Ersetzen kurz wiederholen (Vorbild
   `services/ablage.py::_trotz_sperre`). Fehlende, unlesbare oder kaputte Datei heißt „kein Passwort“. Hash-Vergleich mit
   `hmac.compare_digest`. Die Berechnung läuft unter einem `threading.Lock`, damit viele Versuche höchstens einen Kern belegen.
2. **`backend/app/models/user.py`**, `Anmeldung`: Spalte `passwort_stand: Mapped[str | None]`, `String(32)`. Docstring von `User`
   anpassen („kein Passwort“ meint: keines je Person).
3. **`backend/alembic/versions/0009_elw_passwort.py`**, Revision `0009`, Vorgänger `0008`, Vorbild `0006_zugang.py`:
   - Spalte `anmeldung.passwort_stand` anlegen.
   - Offene Anmeldungen beenden (`abgemeldet_at`), deren `zugang_id` auf einen Zugang mit `rolle = 'elw'` zeigt.
   - Aktive Zugänge mit `rolle = 'elw'` ersetzen (`ersetzt_at`). Den neuen Code legt der Serverstart an (`zugang_service.sicherstellen`).
   - `downgrade`: nur die Spalte entfernen. `audit_event` nicht anfassen.
4. **`backend/app/services/auth_service.py`**:
   - Neu `gueltig()`: eine SQL-Bedingung für gültige Anmeldungen (nicht abgemeldet, nicht abgelaufen, `passwort_stand` leer oder gleich dem
     aktuellen Stand). Fehlt die Passwortdatei, gilt keine Anmeldung mit `passwort_stand`.
   - Benutzen in `resolve_session`, `aktive_anmeldungen`, `_raeume_beendete_auf` und `notifier.py::_noch_gueltig`, damit die Regel nur einmal dasteht.
   - `login(...)` bekommt `passwort_stand: str | None = None` und speichert ihn.
5. **`backend/app/schemas/auth.py`**, `LoginRequest`: `zugang` wird optional, neu `passwort`. Prüfung im Validator: genau eins von beiden, `passwort`
   nur mit `rolle = elw`, sonst 422.
6. **`backend/app/api/deps.py`**: neu `passwort_pruefen()` neben `zugang_pruefen()`. Reihenfolge: kein Passwort gesetzt → 403 (zählt nicht), Bremse → 429,
   falsch → 403, richtig → Bremse für die Adresse löschen, dann kein aktiver Einsatz → 403.
7. **`backend/app/api/auth.py`**, `login`: je nach Feld `passwort_pruefen` oder `zugang_pruefen`, beides vor dem Abmelden der bisherigen
   Anmeldung. **`main.py`**: `app.state.passwort_bremse = Passwortbremse()`.
8. **`backend/app/services/zugang_service.py`**: `WEITERGABE[Rolle.ELW] = (Rolle.MELDER, Rolle.BEOBACHTER)`, Kommentar dazu. `ROLLEN` bleibt.
   **`api/zugang.py`**, `qr`: für `rolle = elw` immer 403 mit eigenem Text, vor der Prüfung der Adresse.
9. **`backend/app/cli.py`**: Befehl `meldi passwort`. Fragt zweimal verdeckt (`getpass`), `--stdin` liest stattdessen die erste Zeile der
   Standardeingabe. In `main()` wie `cmd_modell_laden` von `init_engine()` und `upgrade_database()` ausnehmen.
10. **Startfenster**: neue Datei `backend/app/starter/passwort_dialog.py` (`CTkToplevel`, zwei verdeckte Felder, Fehlertext, „Speichern“,
    „Abbrechen“). Knopf „ELW-Passwort...“ in `fenster.py` auf der Startseite in Zeile 12, Spalte 0 (neben „Einsatz starten“) und in der
    Betriebsansicht im Rahmen `knoepfe` links. Keine neue Zeile, die Fenstergrößen bleiben. Texte nur Latin-1.
    `einstellungen.py::QR_HINWEIS`: „(Melder und Beobachter)“, dazu „Weitere ELW-Plätze melden sich mit dem ELW-Passwort an.“
11. **Frontend**:
    - `shared/api.ts`: neu `loginMitPasswort`, `login` bleibt.
    - `shared/LoginForm.vue`: Für `rolle = elw` gibt es immer das Formular, nie den Block `zugang-fehlt`. Mit Code und ohne `codeFehler` wie bisher
      ohne Passwortfeld (Startfenster). Sonst mit Passwortfeld, ein `codeFehler` steht darüber als Fehler. Ein 403 oder 429 der
      Passwort-Anmeldung landet in `fehler`, nicht in `codeFehler`. Danach das Passwortfeld leeren, Name und Funktion bleiben. Das Passwort nur
      im `ref` der Komponente halten. `WOHER.elw` entfällt.
    - `elw/Zugang.vue`: `ROLLEN` und `TEXTE` nur für Melder und Beobachter, darunter der Hinweis für weitere ELW-Plätze.
    - `start/App.vue`: Einleitungssatz.
12. **Mutationstests**: `app/passwort.py` in `only_mutate` und `tests/test_passwort.py` in `pytest_add_cli_args_test_selection`
    (`backend/pyproject.toml`). Schwelle mit `tools/mutation.py --schwellen-anheben` eintragen. Als Änderung der Testinfrastruktur im PR nennen.
13. **Doku**: `CLAUDE.md` (Regel „Rechte serverseitig prüfen“: ELW per Passwort, `passwort.py`, ELW-Code nur fürs Startfenster; Regel „Zugangscodes nie
    loggen“ auch für das Passwort; Befehl `uv run meldi passwort`), `docs/architecture.md` (4.1, Endpunkte und Fehlercodes in 5, `anmeldung` im
    Datenmodell, Tabelle in 8, E14 ergänzen, neue Entscheidung E18), `docs/betrieb.md` (Achtung-Kasten oben, „Aufrufen“, Tabelle und Liste unter „Zugang“:
    setzen, ändern, wer es kennt, kommt an alle Einsätze, nicht auf fremden Geräten im Browser speichern, nach dem Update alte ELW-Ausdrucke
    vernichten), `site/doku/eigener-proxy.md` (`X-Forwarded-For` ist für die Sperre wichtig), `README.md` und `site/index.html` (Satz „Zugang nur per
    QR-Code“), `CHANGELOG.md`, `docs/funktionen.md`.

## Schnittstellen

```python
# app/passwort.py
DATEI = "elw-passwort.json"          # {"salz": hex, "hash": hex, "stand": 32 Zeichen hex}
MIN_LAENGE, MAX_LAENGE = 12, 128
class PasswortFehler(ValueError): ...
def setze(data_dir: Path, passwort: str) -> None: ...            # PasswortFehler bei falscher Länge, Datei bleibt dann unverändert
def stand(data_dir: Path) -> str | None: ...                     # None: keins gesetzt
def pruefe(data_dir: Path, passwort: str) -> str | None: ...     # Stand, wenn es stimmt (aus demselben Lesen), sonst None
class Passwortbremse:
    def __init__(self, grenze=5, fenster=60, sperre=60, uhr=time.monotonic): ...
    def versuch(self, adresse: str) -> bool: ...   # zählt schon vor der Prüfung; False = gesperrt. Gesperrte verlängern nichts
    def erfolg(self, adresse: str) -> None: ...    # vergisst die Adresse

# app/api/deps.py
def passwort_pruefen(request: Request, db: Session, passwort: str) -> str: ...   # gibt den Stand zurück
# app/services/auth_service.py
def gueltig() -> ColumnElement[bool]: ...
```

Die Bremse merkt sich höchstens 1000 Adressen (Abgelaufene zuerst weg, dann die älteste). `request.client` ohne Wert zählt als `"unbekannt"`.

`POST /api/auth/login`: `{name, rolle, funktion, zugang}` wie bisher oder `{name, rolle: "elw", funktion, passwort}` (1 bis 128 Zeichen).

| Fall | Status | `detail` |
|---|---|---|
| beide Felder, keins, oder `passwort` mit anderer Rolle | 422 | – |
| kein Passwort gesetzt | 403 | `Es ist noch kein ELW-Passwort gesetzt. Am Server mit »meldi passwort« oder im Startfenster setzen.` |
| falsch | 403 | `Das ELW-Passwort ist falsch.` |
| gesperrt | 429 | `Zu viele Versuche. Bitte in einer Minute erneut versuchen.` |
| kein aktiver Einsatz (nur nach richtigem Passwort) | 403 | `Kein aktiver Einsatz – bitte im ELW das Startfenster prüfen` |

`GET /api/zugang` als ELW: genau `melder` und `beobachter`. `GET /api/zugang/elw/qr.svg`: für alle Angemeldeten 403,
`Für das ELW gibt es keinen QR-Code. Weitere Plätze melden sich mit dem ELW-Passwort an.`

`meldi passwort`, Ausgabe: `ELW-Passwort gesetzt. Wer mit einem früheren Passwort angemeldet war, ist abgemeldet.` Fehler über `sys.exit`:
`Das ELW-Passwort braucht 12 bis 128 Zeichen.` (auch Text von `PasswortFehler`), `Die Eingaben stimmen nicht überein.`

Log: `Falsches ELW-Passwort` und `Zu viele Versuche mit dem ELW-Passwort, Absender gesperrt` als Warnung, ohne Passwort und ohne Adresse.

Oberfläche: Feld „ELW-Passwort“ (`type="password"`, `autocomplete="off"`, `data-testid="elw-passwort"`), Überschrift weiter „ELW – Anmeldung“. Unter dem Feld:
„Am ELW-Rechner geht es ohne Passwort: im Startfenster „Im Browser öffnen“ wählen.“ In „Zugang“ `data-testid="zugang-elw-hinweis"`:
„Weiterer ELW-Platz: dort die Startseite von Meldi öffnen, „ELW“ wählen und mit dem ELW-Passwort anmelden.“ Startseite:
„Bitte die Ansicht wählen. Melder und Beobachter brauchen den QR-Code des ELW, das ELW sein Passwort.“

```ts
loginMitPasswort: (name: string, funktion: string, passwort: string) => Promise<Me>   // Body {name, rolle: "elw", funktion, passwort}
```

## Akzeptanz

1. Passwort gesetzt, `/elw/` ohne Code öffnen: Formular mit Passwortfeld. Mit dem richtigen Passwort erscheint der Eingang, `me.rolle` ist `elw`.
2. Falsches Passwort: „Das ELW-Passwort ist falsch.“, Passwortfeld leer, Name bleibt, eine bestehende Sitzung im selben Browser bleibt.
3. Kein Passwort gesetzt: 403 mit dem Hinweis, wo man es setzt. Auch nach 10 Versuchen nie 429.
4. Fünf falsche Versuche einer Adresse, dann auch mit dem richtigen Passwort 429. Nach 60 s geht es wieder. Eine andere Adresse und die Anmeldung mit
   Melder-Code gehen währenddessen.
5. 422: `passwort` mit `rolle = melder` oder `beobachter`, beide Felder, keins, 129 Zeichen.
6. Neues Passwort setzen, während der Server läuft: Anmeldungen mit dem alten bekommen 401, fehlen unter „Angemeldet“ und erhalten im Live-Kanal keine
   Nachricht mehr. Anmeldungen per Startfenster, Melder und Beobachter bleiben.
7. Als ELW zeigt „Zugang“ genau zwei Codes und den Hinweis für weitere ELW-Plätze. `GET /api/zugang` enthält den ELW-Code nirgends, das QR-Bild für `elw` ist 403
   (auch ohne öffentliche Adresse).
8. Link des Startfensters (`/elw/#z=<ELW-Code>`): Anmeldung ohne Passwortfeld wie bisher.
9. Melder-Code an `/elw/`: „gilt nicht für diese Ansicht“, dazu das Passwortfeld. Mit dem richtigen Passwort geht es dort weiter.
10. ELW mit Passwort angemeldet öffnet „Nachricht erfassen“: Melder-Ansicht ohne weitere Anmeldung.
11. Datenbank mit Stand 0008, aktivem ELW-Code und ELW-Anmeldung: Nach dem Serverstart gilt der alte ELW-Code nicht mehr, die Anmeldung ist beendet, es gibt
    einen neuen ELW-Code. Melder-Code und Melder-Anmeldung bleiben.
12. Das Passwort steht nie in Log, Ablage, Datenbank oder Browser-Speicher, in `elw-passwort.json` nur als Hash.
13. `meldi passwort --stdin` setzt es ohne Datenbank. Zu kurz oder ungleich: Meldung, Exitcode ungleich 0, das alte Passwort gilt weiter.
14. Startfenster: Dialog speichert ein gültiges Passwort und schließt. Bei ungleichen oder zu kurzen Eingaben bleibt er mit Fehlertext offen.

## Tests

### Integration und UI

- `backend/tests/test_elw_passwort.py` (neu): 1 bis 6, 11, 12 (Log, Ablage, Datenbank). Passwort setzen mit
  `passwort.setze(get_settings().data_dir, ...)`. Für 4 eine Bremse mit eigener Uhr in `app.state.passwort_bremse`, zweite Adresse über
  `TestClient(app, client=("192.168.8.51", 1))`. Für 11 das Vorgehen aus `test_migrations.py`.
- `backend/tests/ui/test_elw_passwort.py` (neu): 1, 2, 7, 8, 9, 10 und 12 (Browser-Speicher prüft `waechter`). 403 mit
  `waechter.erlaube(r"status of 403 .*/api/auth/login")`.
- **Bestehende Tests, die sich ändern** (vom Nutzer am 26.12.2026 freigegeben, nur diese und nur so):

| Test | Änderung |
|---|---|
| `test_zugang.py::test_elw_sieht_alle_links_melder_nur_den_eigenen` | ELW sieht `{"melder", "beobachter"}` statt aller drei |
| `test_zugang.py::test_ohne_oeffentliche_adresse_gibt_es_weder_links_noch_qr_codes` | QR-Bild `beobachter` statt `elw` |
| `test_rechte.py::test_melder_zeigt_nur_den_melder_code` | Fall `elw`: für das ELW 403 statt 200, Fall `beobachter` unverändert |
| `ui/test_zugang.py::test_elw_zeigt_alle_drei_codes` | **umbenannt** in `test_elw_zeigt_melder_und_beobachter_code`, zwei Codes sichtbar, `zugang-elw` fehlt |
| `ui/test_anmeldung.py::test_melder_kommt_nicht_in_die_elw_ansicht` | an `/elw/` das Passwortfeld statt `zugang-fehlt`, der Text „gilt nicht für diese Ansicht“ bleibt geprüft |
| `src/elw/Zugang.test.ts`, die ersten beiden Tests | zweiter Eintrag `beobachter` statt `elw`, zwei statt drei „Code ersetzen“ |

Kein Test verliert Prüfungen. Die Umbenennung meldet der Test-Schutz: **Das Label `tests-entfernt-ok` setzt der Nutzer im PR.**

### Unit

- `backend/tests/test_passwort.py`: Länge an den Grenzen (11, 12, 128, 129), NFC, neuer Stand bei gleichem Passwort, kaputte Datei, Rechte `0600` (nur
  Linux), keine Temp-Datei übrig, Bremse mit eigener Uhr (Grenze, Fenster, Sperre endet, Sperre verlängert sich nicht, Erfolg löscht, 1000 Adressen).
- `backend/tests/test_cli.py`: 13. `backend/tests/test_starter.py`: 14 (Muster `_fenster`), Dialog-Texte Latin-1.
- `backend/tests/test_migrations.py`: 0009 hin und zurück.
- `frontend/src/shared/api.test.ts`: Body von `loginMitPasswort`. `frontend/src/shared/LoginForm.test.ts` (neu): Passwortfeld nur in den Fällen aus
  Schritt 11, Fehler leert nur das Passwort, Melder und Beobachter unverändert.

## Funktionskatalog

„Startseite und Anmeldung“: „Weitere ELW-Plätze melden sich mit dem ELW-Passwort an, das am Server gesetzt wird. Ein neues Passwort meldet alle ab, die mit dem alten
angemeldet waren. Nach fünf falschen Versuchen ist ein Gerät eine Minute gesperrt, ohne das ELW auszusperren.“

„QR-Codes und Zugang“, erster Eintrag: „Das ELW zeigt die QR-Codes für Melder und Beobachter. Für das ELW selbst gibt es keinen, damit niemand ELW-Rechte per
Foto weitergibt.“ Beim Zertifikats-Eintrag „die drei Codes“ in „die Codes“ ändern. „Startfenster und Einsatzverwaltung“: „Das ELW-Passwort lässt sich im Startfenster setzen und ändern.“

## Stolperfallen

- `get_by_label("Name")` und `get_by_label("Funktion")` in den UI-Tests suchen Teiltexte: Die neue Beschriftung darf keines der Wörter enthalten.
- `tests/conftest.py::code("elw")` und `anmelden(page, "elw", …)` nutzen weiter den internen ELW-Code. Nicht auf das Passwort umstellen, sonst rechnet jeder Test scrypt.
- `data_dir` ist der gemeinsame Datenordner, nicht `lokal_dir` (je Einsatz).
- `api.ts` meldet bei 401 die Sitzung als abgelaufen. Alle Fehler der Passwort-Anmeldung sind deshalb 403, 422 oder 429.
- `test_modelle_und_migrationen_stimmen_ueberein` vergleicht Modell und Migration, Länge und Nullbarkeit müssen passen.
- Im Startfenster dürfen `app.services`, `app.api` und `app.db` nicht importiert werden (`test_abhaengigkeitsrichtung`).

## Änderungen während der Umsetzung

- `ui/test_anmeldung.py::test_kachel_ohne_code_zeigt_nur_den_hinweis` fehlte in der Liste der Teständerungen. Der Fall `ELW` prüft jetzt
  das Passwortfeld und das Formular statt des QR-Hinweises, vom Nutzer während der Umsetzung freigegeben (26.12.2026).
- Der Hinweis für weitere ELW-Plätze steht in „Zugang“ auch ohne öffentliche Adresse, das Passwort hängt nicht an ihr.
- Die Sperre beginnt mit dem fünften Versuch (60 s ab dann) und steht je Sperre einmal im Log, beim ersten abgewiesenen Versuch.
- Nach dem Review: kurz gesperrte Passwortdatei beim Lesen wiederholen und Lesefehler einmal loggen, `--stdin` liest UTF-8, das
  Login-Schema prüft die Länge nach dem Normalisieren. `test_elw_passwort.py`, `test_schema_auth.py` und
  `test_passwort_absender.py` stehen zusätzlich in der Testauswahl von mutmut.
