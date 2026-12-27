# Plan: Einsätze im Browser verwalten, Meldi ohne Startfenster betreiben

Stand: 27.12.2026, vom Nutzer freigegeben · Heikel: ja (`api/deps.py`, `auth_service.py`, `zugang_service.py`, `shared/api.ts`, `pyproject.toml`) · Prüfstufe: voll **und** mutation

## Ziel

Der neue Befehl `meldi server` betreibt Meldi ohne Bildschirm, z. B. auf einem Server im ELW. Einsätze legt das ELW unter `/verwaltung/`
im Browser an, setzt sie fort, wechselt und beendet sie. Für jeden Wechsel startet der Server neu, die ELW-Plätze bleiben dabei angemeldet.

Zweiter von drei Plänen: `elw-passwort` (gemergt, #73), **dieser**, danach `startfenster-schlank`.

## Kein Ziel

- Änderungen an der Bedienung des Startfensters. Mit ihm bleibt alles wie bisher, die Verwaltung im Browser ist dann abgeschaltet.
- Hauptordner, Passwort, Adresse oder Sprachmodell im Browser einstellen. Einsätze löschen oder umbenennen.
- Installation als Windows-Dienst, Docker-Image. Es gibt nur ein Beispiel für systemd.
- Melder- und Beobachter-Anmeldung sowie der Offline-Puffer. Beide verhalten sich beim Wechsel wie heute beim Wechsel über das Startfenster.

## Entscheidungen

- **Wechsel per Neustart des Serverprozesses** (Nutzer, 26.12.): Datenbank, Ablage und Einstellungen gelten je Prozess, sonst mischen sich Einsätze.
- **`meldi server` ist eine Aufsicht**, der Server läuft als Kindprozess. Es nutzt `Kind`, `server_umgebung` und `StarterSperre` aus
  `starter/prozesse.py`, läuft also unter Linux und Windows und nie gleichzeitig mit dem Startfenster.
- **Nach dem Hochfahren läuft der letzte Einsatz weiter** (Nutzer, 27.12.). Ist sein Ordner nicht erreichbar (NAS startet langsamer), wartet Meldi und
  setzt ihn von selbst fort, sobald der Ordner da ist.
- **„Einsatz beenden“ gibt es, mit Rückfrage** (Nutzer, 27.12.). Danach läuft Meldi ohne Einsatz, die QR-Codes öffnen nichts. In der Datenbank ändert
  sich nichts (`einsatz.ende` bleibt leer, sonst legte der nächste Start einen neuen an). Nach dem Fortsetzen gelten die alten Codes wieder.
- **Zum Wechseln genügt eine ELW-Anmeldung und die Rückfrage** (Nutzer, 27.12.), kein erneutes Passwort.
- **Eigenes Präfix** (Nutzer, 27.12.): Seite `/verwaltung/`, API `/api/verwaltung/`. Ein Proxy sperrt die Verwaltung nach außen, indem er
  `/api/verwaltung/` sperrt, die Seite allein zeigt nichts.
- **ELW-Anmeldungen stehen zusätzlich in `<MELDI_DATA_DIR>/elw-sitzungen.json`**, nur im Serverbetrieb und nur Anmeldungen per Passwort. Ohne Einsatz gibt es
  keine Datenbank, in der sie stehen könnten. Beim Start gleicht der Server die Datenbank des Einsatzes damit ab. Gespeichert wird nur der Hash des Tokens.
- **Anfragen nennen ihren Einsatz** (Header `X-Meldi-Einsatz`): Weil dasselbe Cookie nach dem Wechsel weiter gilt, könnte ein offener Tab („Nachricht erfassen“)
  sonst eine Nachricht des alten Einsatzes in den neuen senden. Passt er nicht, antwortet der Server mit 412 und die Seite lädt neu. 412 statt 409, weil
  `sendeNachricht` bei 409 Anhänge neu hochlädt und erneut sendet.
- **`hauptordner` steht in `einstellungen.json`**, am Server gesetzt: Über den Browser ließe sich sonst in beliebige Ordner schreiben. Meldi legt ihn nie selbst an.
  Unter Linux ist ein nicht eingehängtes Laufwerk ein leerer Ordner, deshalb gehört in der Doku ein Unterordner der Freigabe hinein.
- **Lokal anlegen nur auf ausdrücklichen Klick** (Nutzer, 26.12.), unter `<MELDI_DATA_DIR>/akten/`. Ohne `hauptordner` immer dort, mit Hinweis.
- **Ein Start, der scheitert, sperrt niemanden aus**: Die Aufsicht startet dann ohne Einsatz, und die Seite nennt den Grund.
- **`starter/ordner.py` bleibt, wo es ist.** `services` darf es importieren (nur Standardbibliothek). Umziehen kann es Plan 3.

## Umsetzung

1. **`backend/app/elw_sitzungen.py`** (neu, Standardbibliothek und `app.passwort`): Schreiben atomar mit Rechten `0600` und Wiederholung bei `PermissionError` wie
   `passwort.py::setze`, alles unter einem `threading.Lock`. Beim Schreiben Abgelaufene entfernen. Fehlende oder kaputte Datei heißt „keine Sitzungen“.
   Gültig ist eine Sitzung nur, wenn sie nicht abgelaufen ist und ihr `stand` dem aktuellen `passwort.stand()` entspricht.
2. **`backend/app/config.py`**: `verwaltung: bool = False` und `verwaltung_hinweis: str = ""`. `lokal_dir` ist bei `verwaltung` ohne `einsatz_kennung`
   `data_dir / "ohne-einsatz"`, damit nie die Entwicklungsdatenbank `data/meldi.db` geöffnet wird.
3. **`backend/app/services/auth_service.py`**:
   - `kein_einsatz()` liefert den bisherigen Text `KEIN_EINSATZ`, bei `verwaltung` den neuen (siehe Schnittstellen). Benutzen in `login`, `deps.py` und
     `zugang_service.py`. Die Konstante `KEIN_EINSATZ` bleibt.
   - `logout` entfernt bei `verwaltung` auch den Eintrag aus `elw_sitzungen`.
   - `gleiche_elw_sitzungen_ab(db, einsatz)`: legt für jede gültige Sitzung ohne Zeile in dieser Datenbank eine `Anmeldung` an (Rolle ELW, gleicher
     `token_hash`, `gueltig_bis`, `passwort_stand`) und beendet offene Passwort-Anmeldungen, deren Token nicht mehr in der Datei steht. Letzteres ist nötig: Wer sich in
     Einsatz B abmeldet, wäre nach der Rückkehr zu A sonst dort noch angemeldet.
4. **`backend/app/api/deps.py`**:
   - `current_anmeldung`: Bei `verwaltung_hinweis == "ordner_fehlt"` immer 503 statt 401, sonst flögen beim Warten auf die NAS alle Handys zum Login. Danach wie
     bisher 401, danach 412, wenn `X-Meldi-Einsatz` gesetzt ist und nicht `anmeldung.einsatz.uid` entspricht.
   - `passwort_pruefen(..., einsatz_noetig: bool = True)`: Mit `False` entfällt nur die letzte Prüfung auf einen aktiven Einsatz.
   - `require_verwaltung` → `VerwaltungAnmeldung`: gültige Sitzung aus `elw_sitzungen` zum Cookie, sonst Anmeldung aus der Datenbank mit Rolle ELW. Keine → 401, andere
     Rolle → 403. Die Prüfung aus `current_anmeldung` (503, 412) gilt hier nicht.
5. **`backend/app/api/auth.py`**: Abmelden der bisherigen Anmeldung und Setzen des Cookies in Hilfsfunktionen ziehen, die `verwaltung.py` mitnutzt. Nach einer
   Passwort-Anmeldung bei `verwaltung` die Sitzung merken.
6. **`backend/app/starter/serverstand.py`** (neu): liest und schreibt `<MELDI_DATA_DIR>/server.json`, atomar wie `ordner.py::_schreibe_atomar`. Verbindet Aufsicht und Server.
7. **`backend/app/starter/ordner.py`**: `bekannter_einsatz()` neu (Schleifenrumpf von `bekannte_einsaetze` herausziehen), `bekannte_einsaetze` bekommt
   `ordner_da` als Parameter, damit ein toter Hauptordner nicht je Einsatz einzeln in den Timeout läuft.
8. **`backend/app/services/einsatz_service.py`** (neu): Liste, Anlegen, Fortsetzen, Beenden. Schreibt am Ende `serverstand`. Neuer Ordner:
   `<hauptordner oder data_dir/akten>/<JJJJ-MM-TT_HHMM>_<ablage.ordnername(bezeichnung)>` in Ortszeit, bei Kollision `_2`, `_3` … angehängt. Die Erreichbarkeit des
   Hauptordners (`is_dir()`) prüft ein Daemon-Thread mit 5 s Frist. Anlegen über `ordner.neuer_einsatz`, Fortsetzen über `analysiere` und `einsatz_fortsetzen`, bei
   fehlendem Ordner über `in_neuem_ordner_fortsetzen`. Liegt der Ordner entgegen der Anfrage doch vor, wird normal fortgesetzt.
9. **`backend/app/schemas/verwaltung.py`, `backend/app/api/verwaltung.py`** (neu), Router in `main.py`. Endpunkte synchron (`def`), sie können auf der NAS hängen.
   Reihenfolge: Rechte, dann Serverbetrieb (409), dann `app.state.wechsel_sperre` (nicht blockierend, sonst 409). Nach Erfolg bleibt sie belegt, bei Fehlern wird sie
   frei. Nach der Antwort ruft eine `BackgroundTask` `app.state.neustart()` auf. Log als Warnung: Aktion, Name und Funktion, ohne Bezeichnung.
10. **`backend/app/main.py`**: `app.state.neustart` (Vorgabe: tut nichts), `app.state.wechsel_sperre`, `app.state.start_id = secrets.token_hex(8)`. In
    `_einsatz_vorbereiten` bei `verwaltung` nach `einsatz_oeffnen` `gleiche_elw_sitzungen_ab` aufrufen.
11. **`backend/app/serverlauf.py`** (neu, Kindprozess, `python -m app.serverlauf --host … --port … --forwarded-allow-ips …`): baut die App und `uvicorn.Server` mit
    `timeout_graceful_shutdown=10`. `app.state.neustart` setzt `should_exit`. War es ein Wechsel, nach `run()` `logging.shutdown()` und `os._exit(75)`: Eine laufende
    Spracherkennung im Thread hielte das Ende sonst minutenlang auf. Ohne Wechsel endet der Prozess normal, bei gescheitertem Start mit Code ungleich 0.
12. **`backend/app/starter/aufsicht.py`** (neu), Ablauf:
    - Vorab, sonst Meldung und Exitcode 1: `StarterSperre`, `eigener_proxy()`, brauchbarer `hauptordner`, auf der eigenen Adresse antwortet noch kein Server.
    - Auftrag bestimmen aus `serverstand`: kein Einsatz → ohne Einsatz. Letzter Start mit demselben Stand gescheitert → ohne Einsatz, Hinweis `start_fehlgeschlagen`. Ordner
      nicht da oder nicht beschreibbar (Daemon-Thread, 5 s; zuerst `kennung_vorhanden`, denn `pruefe_beschreibbar` legt Ordner an) → ohne Einsatz, Hinweis `ordner_fehlt`.
    - Kind starten. Umgebung aus `server_umgebung` (Token leer) plus `MELDI_VERWALTUNG=true` und `MELDI_VERWALTUNG_HINWEIS`. Ohne Einsatz: Kennung und Bezeichnung leer,
      Ablage `data_dir/ohne-einsatz/ablage`, `MELDI_STT_ENABLED=false` (das Modell lüde sonst umsonst).
    - Alle 0,5 s prüfen: „bereit“ ist der Server, sobald `health` antwortet und das Kind noch lebt. Dann `neu_aufbauen` im Stand löschen, nicht vorher, der Neuaufbau ist wiederholbar.
    - Kind zu Ende: Code 75 → neu bestimmen. War bereit → nach 2 s neu starten. Nie bereit mit Einsatz → gescheitert, neu bestimmen. Nie bereit ohne Einsatz → Exitcode 1.
      Nach 120 s nicht bereit gilt als gescheitert, außer bei `neu_aufbauen`.
    - Bei `ordner_fehlt` alle 10 s den Ordner prüfen. Ist er da: Kind stoppen, neu bestimmen. Den Stand immer erst nach dem Ende des Kinds lesen.
    - `SIGTERM` und `SIGINT`: Kind stoppen, Exitcode 0. Fehlt das ELW-Passwort, beim Start auf `meldi passwort` hinweisen.
13. **`backend/app/starter/prozesse.py::server_umgebung`**: `MELDI_VERWALTUNG` und `MELDI_VERWALTUNG_HINWEIS` aus der geerbten Umgebung entfernen, wie `MELDI_ABLAGE_NEU_AUFBAUEN`.
14. **`backend/app/cli.py`**: `meldi server`, in `main()` von `init_engine()` und `upgrade_database()` ausnehmen.
15. **Frontend**:
    - `shared/api.ts`: merkt sich `einsatz_uid` aus `me`, `login` und `loginMitPasswort` und schickt sie als `X-Meldi-Einsatz` bei allen Anfragen außer `me`, den Anmeldungen,
      `health` und `/api/verwaltung/`. Liefert `me` eine andere als die gemerkte, oder kommt 412: Handler `beiEinsatzwechsel` (Vorgabe `location.reload()`) und
      `ApiError(412)`. Anmeldungen überschreiben ohne Vergleich. Dazu die Aufrufe der Verwaltung mit `ZEIT_UPLOAD_MS`.
    - `verwaltung/index.html`, `src/verwaltung/{main.ts,App.vue,Anmeldung.vue,useVerwaltung.ts}` (neu), Eintrag in `vite.config.ts`. Vorbild `elw/`.
    - `start/App.vue`: vierte Kachel, `elw/Eingang.vue`: Link in der Kopfzeile, beide nur, wenn `status.aktiv`. Scheitert die Abfrage, fehlen sie einfach.
    - `shared/LoginForm.vue`: neue Eigenschaft `verwaltung?: boolean`, gesetzt von `elw/App.vue` aus `status.aktiv`. Dann statt des Startfenster-Hinweises der Link zur Verwaltung.
16. **Mutationstests**: `app/elw_sitzungen.py` in `only_mutate`, `tests/test_elw_sitzungen.py` und `tests/test_verwaltung.py` in die Testauswahl (`backend/pyproject.toml`),
    Schwelle mit `tools/mutation.py --schwellen-anheben`. Im PR als Änderung der Testinfrastruktur nennen.
17. **Doku**: `docs/betrieb.md` (neuer Abschnitt „Ohne Startfenster (Server)“: Befehl, `hauptordner`, `meldi passwort` und `meldi modell laden` vorab, HTTPS nötig, weil die
    `localhost`-Ausnahme nicht gilt, Sperren über den Proxy), `deploy/beispiele/meldi.service` (neu), `deploy/beispiele/nginx.conf` (auskommentierter Block für
    `/api/verwaltung/`), `site/doku/eigener-proxy.md`, `docs/architecture.md` (3.2, 3.3, 4.1, 5, 8.2, 8.4, E6 ergänzen, neu E19), `CLAUDE.md` (Befehl, Struktur,
    `elw-sitzungen.json`, Header `X-Meldi-Einsatz`), `CHANGELOG.md`, `docs/funktionen.md`.

## Schnittstellen

```python
# app/elw_sitzungen.py
DATEI = "elw-sitzungen.json"     # Liste von {"token_hash", "name", "funktion", "stand", "gueltig_bis" (ISO, UTC)}
@dataclass(frozen=True)
class ElwSitzung: token_hash: str; name: str; funktion: str; stand: str; gueltig_bis: datetime
def merke(data_dir: Path, sitzung: ElwSitzung) -> None: ...            # ersetzt einen Eintrag mit gleichem Hash
def finde(data_dir: Path, token_hash: str) -> ElwSitzung | None: ...   # nur gültige
def gueltige(data_dir: Path) -> list[ElwSitzung]: ...
def entferne(data_dir: Path, token_hash: str) -> None: ...

# app/starter/serverstand.py
DATEI = "server.json"            # {"kennung": str | null, "neu_aufbauen": bool}
@dataclass(frozen=True)
class Serverstand: kennung: str | None = None; neu_aufbauen: bool = False
def lese(data_dir: Path) -> Serverstand: ...      # fehlend, kaputt oder ungültige Kennung: Serverstand()
def schreibe(data_dir: Path, stand: Serverstand) -> None: ...

# app/starter/ordner.py
def bekannter_einsatz(data_dir: Path, kennung: str) -> EinsatzInfo | None: ...   # ordner_fehlt immer False, prüft den Ordner nicht
def bekannte_einsaetze(data_dir: Path, ordner_da: Callable[[Path, str], bool] = kennung_vorhanden) -> list[EinsatzInfo]: ...

# app/starter/aufsicht.py
WECHSEL = 75
class Aufsicht:
    def __init__(self, data_dir: Path) -> None: ...
    def lauf(self) -> int: ...        # Exitcode
    def beenden(self) -> None: ...    # aus dem Signal-Handler
```

`einstellungen.json`: `"hauptordner": "<absoluter Pfad>"`, optional. Umgebung: `MELDI_VERWALTUNG` (`false`), `MELDI_VERWALTUNG_HINWEIS` (leer, `ordner_fehlt`, `start_fehlgeschlagen`).

| Endpunkt | Rechte | Body → Antwort |
|---|---|---|
| `GET /api/verwaltung/status` | alle | `{aktiv, einsatz_laeuft, angemeldet, start_id}`, nichts über den Einsatz. Ohne Serverbetrieb `aktiv: false`, die übrigen Felder `false` und `""` |
| `POST /api/verwaltung/anmelden` | alle | `{name, funktion, passwort}` → `{name, funktion}` und Cookie `meldi_session`. Läuft ein Einsatz, zugleich Anmeldung als ELW in ihm |
| `POST /api/verwaltung/abmelden` | elw | – → 204, Cookie gelöscht, Anmeldung im laufenden Einsatz beendet |
| `GET /api/verwaltung/einsaetze` | elw | `{start_id, aktiv: kennung \| null, hinweis, hauptordner: {pfad \| null, erreichbar}, einsaetze: [{kennung, bezeichnung, beginn, nachrichten, ordner, ordner_fehlt, zuletzt}]}` |
| `POST /api/verwaltung/einsaetze` | elw | `{bezeichnung (einzeilig, 1–200), lokal: bool = false}` → 202 `{kennung, start_id}` |
| `POST /api/verwaltung/einsaetze/{kennung}/fortsetzen` | elw | `{neuer_ordner: bool = false, lokal: bool = false}` → 202 `{kennung, start_id}` |
| `POST /api/verwaltung/beenden` | elw | – → 202 `{kennung: null, start_id}` |

`start_id` in den Antworten ist die des noch laufenden Servers. `hinweis`: `""`, `ordner_fehlt` oder `start_fehlgeschlagen`. In der `MATRIX`: `status` und `anmelden` `ALLE`, die übrigen `ELW`.

| Fall | Status | `detail` |
|---|---|---|
| kein Serverbetrieb (alle außer `status`, nach der Rechteprüfung) | 409 | `Die Einsätze verwaltet auf diesem Rechner das Startfenster.` |
| ein Wechsel läuft schon | 409 | `Es läuft schon ein Einsatzwechsel. Bitte kurz warten.` |
| Einsatz läuft bereits | 409 | `Dieser Einsatz läuft schon.` |
| Beenden ohne laufenden Einsatz | 409 | `Es läuft kein Einsatz.` |
| unbekannte Kennung | 404 | `Einsatz nicht gefunden` |
| Ordner fehlt, `neuer_ordner` nicht gesetzt | 409 | `Der Ordner dieses Einsatzes ist nicht erreichbar.` |
| lokale Datenbank fehlt, im Ordner liegen Nachrichten | 409 | `Die Datenbank dieses Einsatzes fehlt auf diesem Rechner.` |
| Hauptordner nicht erreichbar, `lokal` nicht gesetzt | 503 | `Der Hauptordner ist nicht erreichbar. NAS prüfen oder lokal anlegen.` |
| Ordner nicht beschreibbar (`OSError`) | 503 | `Der Ordner lässt sich nicht anlegen oder beschreiben.` |
| falsches, fehlendes, gesperrtes Passwort | 403/429 | wie bei `POST /api/auth/login` |
| `X-Meldi-Einsatz` passt nicht | 412 | `Der Einsatz wurde gewechselt. Die Seite lädt neu.` |
| Warten auf den Ordner (`current_anmeldung`) | 503 | `Meldi wartet auf den Einsatzordner. Bitte kurz warten oder im ELW prüfen.` |
| `kein_einsatz()` im Serverbetrieb | 403 | `Es läuft kein Einsatz. Das ELW startet ihn unter »Einsätze«.` |

`meldi server`, Fehler (Exitcode 1): `Meldi läuft auf diesem Rechner schon (Startfenster oder »meldi server«).` · `Auf <url> antwortet schon ein Server.` ·
`einstellungen.json im Datenordner: hauptordner: Erwartet wird ein vollständiger Pfad.` · bei `ProxyFehler` dessen Text.

Oberfläche `/verwaltung/`, Titel „Meldi – Einsätze“, Überschrift „Einsätze“:

- **Nicht angemeldet:** Formular „Name“, „Funktion“ (vorbelegt „ELW“), „ELW-Passwort“ (`data-testid="elw-passwort"`), Knopf „Anmelden“.
- **Kopf:** `data-testid="laufender-einsatz"` mit der Bezeichnung oder „Es läuft kein Einsatz.“, Link „Zur ELW-Ansicht“ und Knopf „Einsatz beenden“ nur bei laufendem Einsatz, Knopf „Abmelden“.
- **Hinweise** (`role="alert"`, `data-testid="verwaltung-hinweis"`): `ordner_fehlt` „Der Ordner des letzten Einsatzes ist nicht erreichbar. Meldi setzt ihn fort, sobald er wieder da ist.“,
  `start_fehlgeschlagen` „Der Einsatz ließ sich nicht starten. Ursache im Log des Servers (server.log).“
- **Neu:** Feld „Einsatzname“, Knopf „Einsatz starten“. Hauptordner nicht erreichbar: `data-testid="hauptordner-hinweis"` „Der Hauptordner ist nicht erreichbar.“ und stattdessen der
  Knopf „Lokal anlegen“ (schickt `lokal: true`). Ohne Hauptordner: „Kein Hauptordner eingestellt, Einsätze liegen nur auf diesem Rechner.“ und „Einsatz starten“.
- **Liste** (`data-testid="einsatz-zeile"`, zuletzt verwendete zuerst): Bezeichnung, Beginn, Anzahl Nachrichten, Ordner, Knopf „Fortsetzen“, beim laufenden stattdessen „läuft“. Fehlt der
  Ordner: „Ordner nicht erreichbar“ und Knopf „In neuem Ordner fortsetzen“, immer mit Rückfrage „Nachrichten und Protokoll werden neu geschrieben. Aufnahmen und Fotos aus dem alten Ordner
  fehlen und werden vermerkt.“ Ist der Hauptordner nicht erreichbar, schickt er `lokal: true`.
- **Rückfrage** (`role="dialog"`, `data-testid="rueckfrage"`), nur wenn ein Einsatz läuft: „»<Bezeichnung>« läuft gerade. Danach sind alle Melder und Beobachter abgemeldet und müssen den neuen QR-Code
  scannen. Nicht übermittelte Nachrichten auf den Handys verfallen. ELW-Plätze bleiben angemeldet.“ Knöpfe „Jetzt wechseln“ und „Abbrechen“. Beim Beenden: „»<Bezeichnung>« beenden? Alle Melder
  und Beobachter sind dann abgemeldet, und die QR-Codes gelten nicht, bis der Einsatz fortgesetzt wird.“ mit „Einsatz beenden“ und „Abbrechen“.
- **Während des Wechsels** (`data-testid="wechsel-laeuft"`): „Meldi startet neu …“, alle Knöpfe weg. Jede Sekunde `status` abfragen, bis `start_id` eine andere ist, dann `einsaetze` laden. Ist der
  gewünschte Einsatz aktiv: weiter nach `/elw/`. Nach dem Beenden oder bei einem Hinweis: die Seite zeigen. Fehler beim Abfragen zählen als „noch nicht da“. Nach 120 s: „Der Server
  antwortet nicht. Bitte am Server prüfen (server.log).“
- **Startseite:** Kachel „Einsätze“, „Einsatz starten, wechseln oder beenden“. **ELW-Kopfzeile:** Link „Einsätze“. **LoginForm** mit `verwaltung`: „Läuft noch kein Einsatz? Unter
  „Einsätze“ starten.“, „Einsätze“ ist der Link auf `/verwaltung/`.

## Akzeptanz

1. `meldi server` in einem leeren Datenordner mit gesetztem Passwort: `/verwaltung/` zeigt nach der Anmeldung „Es läuft kein Einsatz.“ Einsatz anlegen: Der Server startet neu, `/elw/` öffnet sich ohne weitere
   Anmeldung mit dem Einsatznamen in der Kopfzeile. Unter dem Hauptordner liegt der neue Ordner mit `meldi-einsatz.json`.
2. Von A zu B wechseln: Rückfrage nennt A. „Abbrechen“ ändert nichts. Nach „Jetzt wechseln“ sieht das ELW nur Nachrichten aus B. Zurück zu A: Die Nachrichten von A sind vollständig da, keine aus B.
3. Ein zweiter ELW-Platz mit Passwort bleibt beim Wechsel angemeldet und zeigt von selbst den neuen Einsatz. Melder und Beobachter bekommen 401, der Code von A ergibt in B 403.
4. Offener Tab „Nachricht erfassen“ aus A, danach Wechsel zu B: Absenden legt in B keine Nachricht an (412), die Seite lädt neu.
5. Einsatz beenden: danach „Es läuft kein Einsatz.“, der Melder-Code ergibt 403, `/api/auth/me` 401, die Verwaltung bleibt angemeldet. Fortsetzen: derselbe Code gilt wieder.
6. `meldi server` beenden und neu starten: Der letzte Einsatz läuft weiter, Melder und ELW sind noch angemeldet. Nach „Einsatz beenden“ startet Meldi ohne Einsatz.
7. Ordner des letzten Einsatzes fehlt beim Start: Der Server läuft ohne Einsatz mit Hinweis `ordner_fehlt`, Handys bekommen 503 statt 401. Kommt der Ordner zurück, läuft der Einsatz ohne Klick
   weiter, die Anmeldungen gelten noch.
8. Der Einsatz lässt sich nicht starten (Datenbank beschädigt): Hinweis `start_fehlgeschlagen`, ein anderer Einsatz lässt sich starten.
9. Hauptordner fehlt: Anlegen ohne `lokal` ergibt 503 und legt nichts an, auch nicht den Hauptordner. „Lokal anlegen“ legt unter `data_dir/akten/` an.
10. Fehlender Ordner eines alten Einsatzes: „In neuem Ordner fortsetzen“ schreibt Nachrichten und Protokoll neu. Ohne `neuer_ordner` 409.
11. Neues Passwort setzen: Die Verwaltung ergibt 401, auch ohne Einsatz. Abmelden in B gilt auch nach der Rückkehr zu A.
12. Melder und Beobachter bekommen auf der ganzen Verwaltung 403, ohne Anmeldung 401. `status` nennt weder Einsatz noch Personen.
13. Mit dem Startfenster (kein Serverbetrieb): keine Kachel, kein Link, 409 auf den Endpunkten, keine `elw-sitzungen.json`, der Hinweis im Anmeldeformular wie bisher.
14. Zwei Wechsel gleichzeitig: Einer bekommt 202, der andere 409.
15. Zweiter Start von `meldi server` oder unbrauchbarer `hauptordner`: Meldung und Exitcode 1. `SIGTERM` beendet auch den Server (nur Linux prüfen).
16. Weder Passwort noch Token im Klartext stehen in `elw-sitzungen.json`, `server.json` oder im Log.

## Tests

Kein bestehender Test ändert sich oder entfällt. Schlägt einer fehl, ist der Code verdächtig.

### Integration und UI

- `backend/tests/test_verwaltung.py` (neu, `TestClient`, `MELDI_VERWALTUNG=true` vor `create_app`, `app.state.neustart` durch einen Zähler ersetzt): 5 (Endpunkt), 9, 10 (409), 11, 12, 13, 14, 16 und die
  Fehlertabelle, dazu 412 und 503 aus `current_anmeldung`. Den nächsten Start mit `get_settings.cache_clear()` und neuer App nachstellen, für 3 und 11.
- `backend/tests/test_rechte.py`: Einträge in `MATRIX`.
- `backend/tests/test_server_modus.py` (neu, echter Prozess `python -m app.cli server`, freier Port über `einstellungen.json`, `MELDI_STT_ENABLED=false`): 1, 2, 6, 7, 8, 10, 15. Warten auf Bedingungen
  mit Frist, nie mit festem `sleep`.
- `backend/tests/ui/test_verwaltung.py` (neu): 1, 2, 3, 4, 5, 9 mit echtem `meldi server`. Dafür in dieser Datei ein eigenes Fixture `server` mit `.url`, das das aus `ui/conftest.py` überschreibt, `conftest.py` bleibt unverändert.
  Den Melder-Link liefert `GET /api/zugang` mit der ELW-Sitzung. 13 mit dem normalen Server. Verbindungsfehler während des Neustarts mit `waechter.erlaube(...)`.

### Unit

- `backend/tests/test_elw_sitzungen.py`: Ablauf, anderer Stand, kaputte Datei, Rechte `0600` (nur Linux), keine Temp-Datei übrig, Abgelaufene verschwinden, gleichzeitiges Merken.
- `backend/tests/test_starter.py`: `serverstand`, `bekannter_einsatz`, `ordner_da`, `server_umgebung` ohne geerbtes `MELDI_VERWALTUNG`. `backend/tests/test_aufsicht.py` (neu) mit unechtem Kind: Code 75, Absturz nach
  „bereit“, nie bereit mit und ohne Einsatz, Frist 120 s, `neu_aufbauen` erst nach „bereit“ gelöscht, Rückkehr des Ordners.
- `frontend/src/shared/api.test.ts`: Header gesetzt und ausgenommen, 412 und anderes `me` lösen den Handler aus, Anmeldungen nicht. `LoginForm.test.ts`: Hinweis mit und ohne `verwaltung`.
  `src/verwaltung/useVerwaltung.test.ts` (neu): Warten auf eine neue `start_id`, Ziel aktiv, Hinweis, Frist.

## Funktionskatalog

Neuer Abschnitt „Einsätze im Browser (Betrieb ohne Startfenster)“, je Eintrag mit den Tests von oben:

- Mit `meldi server` läuft Meldi ohne Startfenster. Das ELW legt Einsätze unter „Einsätze“ an, setzt sie fort und wechselt, nach einer Rückfrage, die den laufenden Einsatz und die Folgen nennt.
- Beim Wechsel bleiben ELW-Plätze angemeldet, Melder und Beobachter scannen den neuen Code. Nachrichten landen nie im falschen Einsatz, auch nicht aus einem noch offenen Tab.
- Das ELW beendet einen Einsatz. Danach öffnen die QR-Codes nichts, bis er fortgesetzt wird.
- Nach dem Hochfahren läuft der letzte Einsatz weiter. Fehlt sein Ordner noch, wartet Meldi darauf, ohne Handys abzumelden. Lässt er sich nicht starten, bleibt die Verwaltung erreichbar.
- Neue Einsätze liegen im Hauptordner. Ist er nicht erreichbar, lassen sie sich auf Klick lokal anlegen. Fehlt der Ordner eines alten Einsatzes, geht es in einem neuen weiter.
- Die Verwaltung steht nur ELW-Personal offen und hat eigene Adressen, die ein Proxy nach außen sperren kann.

## Stolperfallen

- Alle Texte in `backend/app/starter/` nur Latin-1 (`»x«`, `-`, `...`), das prüft `test_texte_des_startfensters_nur_latin1` auch für die neuen Dateien. Dort weder FastAPI noch `app.db` importieren.
- `get_settings()` ist gecacht: Im Kindprozess steht alles schon beim Start in der Umgebung. `MELDI_DATA_DIR` kann aus `backend/.env` kommen, Aufsicht und Kind lesen es gleich.
- `data_dir` ist der gemeinsame Datenordner, `lokal_dir` der des Einsatzes. `elw-sitzungen.json` und `server.json` liegen in `data_dir`.
- `api.ts` meldet jedes 401 als abgelaufene Sitzung. Die Verwaltungsseite fragt deshalb zuerst `status` und lädt `einsaetze` nur mit `angemeldet: true`.
- Die Melder-Seite startet ohne Verbindung mit der Anmeldung aus dem Puffer. Die gehört nicht als gemerkter Einsatz in `api.ts`, sonst lüde die Seite nach der Rückkehr neu, statt wie bisher aufzuräumen.
- `uvicorn.Server.run()` löst ein empfangenes Signal am Ende erneut aus. Das ist kein Absturz: Die Aufsicht hat dann selbst gestoppt.
- `Kind.stoppe()` beendet unter Windows hart, Wechsel laufen deshalb immer über den Code 75. Der Server liefert ihn auch bei offenem Live-Kanal.
- `get_by_label("Name")` sucht Teiltexte und trifft auch „Einsatzname“. Beide Felder sind nie gleichzeitig sichtbar, das muss so bleiben.
- `tests/conftest.py::code("elw")` erzeugt Anmeldungen per Code. Die stehen nicht in `elw-sitzungen.json` und überstehen keinen Wechsel, Tests dafür brauchen die Anmeldung per Passwort.

## Änderungen während der Umsetzung

- `passwort.py`: `lese_text` und `schreibe_privat` sind jetzt öffentlich, `elw_sitzungen.py` nutzt sie mit.
- `hauptordner.erreichbar` ist ohne Hauptordner `true` (`pfad: null`). `false` mit `pfad: null` heißt, der Wert wurde im Betrieb
  unbrauchbar: Dann bietet die Seite nur „Lokal anlegen“ an, statt still lokal abzulegen.
- `status.angemeldet` ist nur mit Rechten für die Verwaltung `true`, mit einem Melder-Cookie also `false`.
- Rückfrage „In neuem Ordner fortsetzen“: Läuft ein Einsatz, stehen beide Texte in einer Rückfrage mit „Jetzt wechseln“, sonst heißt der
  Knopf „In neuem Ordner fortsetzen“.
- Wählt das ELW einen gescheiterten Einsatz erneut, versucht die Aufsicht es noch einmal (Code 75 löscht den Vermerk).
- `status` fragt das Frontend mit 5 s statt 60 s Frist ab, sonst hinge das Warten auf den neuen Server an einer Anfrage. Nach 120 s zeigt
  die Seite die Meldung und fragt weiter.
- Die Aufsicht gibt dem Server `MELDI_ADRESSE` wie das Startfenster mit (`adresse` aus `einstellungen.json`, sonst `MELDI_ADRESSE_FEHLT`).

Nach dem Review:

- `serverlauf.py` beendet den Prozess schon in `Server.serve()`: `asyncio.run` wartete sonst bis zu 300 s auf hängende Threads.
- Ein offener Neuaufbau steht zusätzlich je Einsatz als `einsaetze/<kennung>/neuaufbau-offen`, bis der Server mit ihm bereit war. In
  `server.json` allein ging er verloren, sobald das ELW den Einsatz normal fortsetzte oder dazwischen einen anderen wählte.
- `useSitzung.ts` behandelt 502, 503 und 504 beim Start wie „noch keine Antwort“: Melder nehmen die Anmeldung aus dem Puffer oder sehen
  „Neu laden“. Bei ELW und Beobachtern steht die Meldung da, und die Seite fragt alle 5 s erneut, statt den Login zu zeigen.
- Eine Abmeldung am Handy gilt nur nach Erfolg oder 401 als erledigt, sonst wird sie wiederholt.
- Die Verwaltungsseite lädt vor jeder Aktion den Stand neu und fragt bei `ordner_fehlt` regelmäßig nach. Ist der
  Hauptordner seit der Anzeige ausgefallen, bricht sie ab und zeigt erst „Lokal anlegen“.
