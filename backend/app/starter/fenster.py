"""Das Startfenster. Nur Anzeige: Fachliches liegt in ordner.py, Prozesse in prozesse.py.

Alles, was auf der NAS oder am Netz hängen kann, läuft in Hintergrund-Threads. Tk selbst wird nur im Hauptthread
angefasst, Ergebnisse kommen über eine Queue zurück.
"""

import io
import logging
import queue
import threading
import tkinter as tk
import webbrowser
from collections.abc import Callable
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import customtkinter as ctk
import segno
from PIL import Image

from app.config import Settings, installierte_version
from app.starter import farben, prozesse, zertifikat
from app.starter import ordner as ordner_modul
from app.starter import verbindung as verb
from app.starter.ordner import Analyse, EinsatzInfo, Startauftrag
from app.starter.verbindung import Verbindung

log = logging.getLogger("meldi.starter")

_TAKT_MS = 2000
_KENNUNG_TAKT_MS = 5000
_KEIN_ORDNER = "Bitte einen Ordner wählen."
_FELD_HOEHE = 40
_TEXTBREITE = 680
_GROESSE_START = "780x650"
_GROESSE_BETRIEB = "780x850"
_GROESSE_BETRIEB_ZERTIFIKAT = "780x910"
_FORTSCHRITT_MS = 200
_QR_PIXEL = 220
_QR_ABSTAND = 24
_QR_SPALTE = (_TEXTBREITE - _QR_ABSTAND) // 2  # zwei Spalten nebeneinander


class _QrSpalte:
    """Titel, QR-Code und Erklärung. Das Bild wird nur neu gebaut, wenn sich der Link ändert (das kostet)."""

    def __init__(self, eltern: ctk.CTkFrame, titel: str, leer: ctk.CTkImage, schrift: ctk.CTkFont) -> None:
        self.rahmen = ctk.CTkFrame(eltern, fg_color="transparent", border_width=0, width=_QR_SPALTE)
        ctk.CTkLabel(self.rahmen, text=titel, font=schrift, anchor="w").pack(anchor="w", pady=(0, 6))
        self._leer = self._bild = leer
        self.link: str | None = None
        self.bild = ctk.CTkLabel(
            self.rahmen, text="", image=leer, width=_QR_PIXEL, height=_QR_PIXEL, fg_color="white",
            text_color="black", corner_radius=0,
        )
        self.bild.pack(anchor="w")
        self.text = ctk.CTkLabel(self.rahmen, text="", justify="left", anchor="w", wraplength=_QR_SPALTE - 8)
        self.text.pack(anchor="w", pady=(8, 0))

    def zeige(self, ansicht: verb.QrAnsicht) -> None:
        if self.text.cget("text") != ansicht.text:
            self.text.configure(text=ansicht.text)
        if ansicht.link is None:
            if self.link is not None or self.bild.cget("text") != ansicht.platzhalter:
                self.link = None
                self._bild = self._leer
                self.bild.configure(image=self._leer, text=ansicht.platzhalter)
            return
        if ansicht.link == self.link:
            return
        self.link = ansicht.link
        # Am Objekt halten, sonst räumt Python das Bild weg und das Feld bleibt leer.
        self._bild = ctk.CTkImage(qr_bild(ansicht.link), size=(_QR_PIXEL, _QR_PIXEL))
        self.bild.configure(image=self._bild, text="")


class Fenster:
    def __init__(self, root: ctk.CTk, data_dir: Path) -> None:
        self.root = root
        self.data_dir = data_dir
        self.dienste: prozesse.Dienste | None = None
        self.auftrag: Startauftrag | None = None
        self.analyse: Analyse | None = None
        self.umzug: EinsatzInfo | None = None
        self.bekannte: dict[str, EinsatzInfo] = {}
        self._generation = 0  # Ergebnisse älterer Ordnerprüfungen verwerfen
        self._startet = False
        self._wird_beendet = False
        self._health: dict | None = None
        self._health_laeuft = False
        self._zugang: dict[str, str] | None = None
        self._zugang_laeuft = False
        self._kennung_laeuft = False
        self._fortschritt: str | None = None  # aus dem Start-Thread, angezeigt im Hauptthread
        self._hinweis_vor_fortschritt: str | None = None
        self._start_abbruch = threading.Event()  # beendet lego vor dem Start
        self._schliessen_nach_start = False
        self._erneuerung_laeuft = False
        self._titel_schrift = ctk.CTkFont(size=22, weight="bold")
        self._feld_schrift = ctk.CTkFont(weight="bold")

        root.title(f"Meldi {installierte_version() or '(Entwicklungsstand)'}")
        root.minsize(680, 460)
        root.protocol("WM_DELETE_WINDOW", self.schliessen)
        root.report_callback_exception = self._unerwartet
        farben.liste_faerben(root, ctk.get_appearance_mode())
        ctk.AppearanceModeTracker.add(lambda modus: farben.liste_faerben(root, modus), root)
        karte = ctk.CTkFrame(root, border_width=1)
        karte.pack(fill="both", expand=True, padx=16, pady=16)
        self.rahmen = ctk.CTkFrame(karte, fg_color="transparent", border_width=0)
        self.rahmen.pack(fill="both", expand=True, padx=20, pady=20)
        self.zeige_start()

    def _unerwartet(self, typ, wert, spur) -> None:
        log.error("Fehler im Startfenster", exc_info=(typ, wert, spur))
        messagebox.showerror("Meldi", f"Unerwarteter Fehler: {farben.darstellbar(str(wert))}", parent=self.root)

    def _im_hintergrund(
        self, arbeit: Callable[[], object], fertig: Callable[[object], None], fehler: Callable[[Exception], None]
    ) -> None:
        ergebnisse: queue.SimpleQueue = queue.SimpleQueue()

        def lauf() -> None:
            try:
                ergebnisse.put((True, arbeit()))
            except Exception as exc:
                log.exception("Hintergrundarbeit fehlgeschlagen")
                ergebnisse.put((False, exc))

        def abholen() -> None:
            try:
                ok, wert = ergebnisse.get_nowait()
            except queue.Empty:
                self.root.after(50, abholen)
                return
            (fertig if ok else fehler)(wert)

        threading.Thread(target=lauf, daemon=True).start()
        self.root.after(50, abholen)

    def _leeren(self) -> None:
        for kind in self.rahmen.winfo_children():
            kind.destroy()

    def _feld_titel(self, eltern: ctk.CTkFrame, text: str) -> ctk.CTkLabel:
        return ctk.CTkLabel(eltern, text=text, font=self._feld_schrift)

    def _knopf(self, eltern: ctk.CTkFrame, text: str, befehl: Callable[[], None]) -> ctk.CTkButton:
        return ctk.CTkButton(eltern, text=text, command=befehl, height=_FELD_HOEHE)

    # --- Vor dem Start --------------------------------------------------------------------------------------

    def zeige_start(self) -> None:
        self._leeren()
        self.root.geometry(_GROESSE_START)
        rahmen = self.rahmen
        rahmen.columnconfigure(1, weight=1)
        ctk.CTkLabel(rahmen, text="Meldi starten", font=self._titel_schrift).grid(
            row=0, column=0, columnspan=3, sticky="w", pady=(0, 12)
        )

        self._feld_titel(rahmen, "Bekannte Einsätze").grid(row=1, column=0, columnspan=3, sticky="w")
        spalten = {"einsatz": "Einsatz", "beginn": "Beginn", "nachrichten": "Nachr.", "ordner": "Ordner"}
        self.liste = ttk.Treeview(rahmen, columns=tuple(spalten), show="headings", height=5, selectmode="browse")
        for schluessel, titel in spalten.items():
            self.liste.heading(schluessel, text=titel, anchor="w")
        # Aus der Schrift berechnet: Feste Pixel schneiden bei hoher Bildschirmskalierung ab.
        schrift = farben.listen_schrift(self.root)
        self.liste.column("nachrichten", width=schrift.measure("Nachr.") + 24, stretch=False)
        self.liste.column("beginn", width=schrift.measure("00.00.0000 00:00") + 24, stretch=False)
        self.liste.grid(row=2, column=0, columnspan=3, sticky="nsew", pady=(2, 4))
        self.liste.bind("<<TreeviewSelect>>", lambda _: self._einsatz_gewaehlt())
        self._knopf(rahmen, "Auswahl aufheben", self._auswahl_aufheben).grid(
            row=3, column=2, sticky="e", pady=(0, 12)
        )

        self.ordner_var = tk.StringVar()
        self._feld_titel(rahmen, "Datenpfad").grid(row=4, column=0, sticky="w", padx=(0, 12))
        eingabe = ctk.CTkEntry(rahmen, textvariable=self.ordner_var, height=_FELD_HOEHE)
        eingabe.grid(row=4, column=1, sticky="ew")
        eingabe.bind("<FocusOut>", lambda _: self._pruefe_ordner())
        eingabe.bind("<Return>", lambda _: self._pruefe_ordner())
        self._knopf(rahmen, "Wählen...", self._ordner_waehlen).grid(row=4, column=2, padx=(8, 0))

        self.name_var = tk.StringVar()
        self._feld_titel(rahmen, "Einsatzname").grid(row=5, column=0, sticky="w", padx=(0, 12), pady=(8, 0))
        self.name_eingabe = ctk.CTkEntry(rahmen, textvariable=self.name_var, height=_FELD_HOEHE)
        self.name_eingabe.grid(row=5, column=1, columnspan=2, sticky="ew", pady=(8, 0))

        wahl = verb.auswahl(self.data_dir)
        self._desec_gesperrt = wahl.desec_gesperrt
        self._feld_titel(rahmen, "Verbindung").grid(row=6, column=0, sticky="w", padx=(0, 12), pady=(8, 0))
        self.verbindung_wahl = ctk.CTkSegmentedButton(
            rahmen, values=[art.titel for art in Verbindung], command=lambda _: self._verbindung_gewaehlt(),
            height=_FELD_HOEHE,
        )
        self.verbindung_wahl.grid(row=6, column=1, columnspan=2, sticky="w", pady=(8, 0))
        self.verbindung_wahl.set(wahl.gewaehlt.titel)
        self.verbindung_var = tk.StringVar()
        ctk.CTkLabel(
            rahmen, textvariable=self.verbindung_var, wraplength=_TEXTBREITE, justify="left", text_color=farben.MUTED
        ).grid(row=7, column=0, columnspan=3, sticky="w", pady=(4, 0))
        self._verbindung_gewaehlt()

        self.hinweis_var = tk.StringVar(value=_KEIN_ORDNER)
        ctk.CTkLabel(
            rahmen, textvariable=self.hinweis_var, wraplength=_TEXTBREITE, justify="left", text_color=farben.MUTED
        ).grid(row=8, column=0, columnspan=3, sticky="w", pady=(12, 12))
        self.start_knopf = farben.HauptKnopf(
            rahmen, text="Einsatz starten", command=self._starten_klick, state="disabled"
        )
        self.start_knopf.grid(row=9, column=1, columnspan=2, sticky="e")
        # Nur sichtbar, solange vor dem Start lego läuft.
        self.ohne_zertifikat_knopf = self._knopf(rahmen, "Ohne Zertifikat starten", self._ohne_zertifikat)
        self.ohne_zertifikat_knopf.grid(row=9, column=0, columnspan=2, sticky="w")
        self.ohne_zertifikat_knopf.grid_remove()
        self._im_hintergrund(
            lambda: ordner_modul.bekannte_einsaetze(self.data_dir), self._zeige_bekannte, lambda _: None
        )

    def _gewaehlte_verbindung(self) -> Verbindung:
        return Verbindung.DESEC if self.verbindung_wahl.get() == Verbindung.DESEC.titel else Verbindung.LOKAL

    def _verbindung_gewaehlt(self) -> None:
        # Bei jeder Wahl neu prüfen: zertifikat.json kann bei offenem Fenster entstehen. CTkSegmentedButton kann
        # einzelne Segmente nur über ein privates Attribut sperren, deshalb wird deSEC verweigert statt ausgegraut.
        self._desec_gesperrt = verb.desec_sperre(self.data_dir)
        art = self._gewaehlte_verbindung()
        if art is Verbindung.DESEC and self._desec_gesperrt:
            self.verbindung_wahl.set(Verbindung.LOKAL.titel)
            art = Verbindung.LOKAL
        self.verbindung_var.set(verb.erklaerung(art, self._desec_gesperrt))

    def _zeige_bekannte(self, einsaetze: object) -> None:
        self.bekannte = {e.kennung: e for e in einsaetze}  # type: ignore[attr-defined]
        for e in self.bekannte.values():
            beginn = f"{e.beginn.astimezone():%d.%m.%Y %H:%M}" if e.beginn else "-"
            ordner = "Ordner fehlt" if e.ordner_fehlt else str(e.ordner)
            self.liste.insert("", "end", iid=e.kennung, values=(farben.darstellbar(e.bezeichnung), beginn, e.nachrichten, ordner))

    def _auswahl_aufheben(self) -> None:
        self.liste.selection_set(())
        self._setze_name(False, "" if self.umzug else None)
        self.umzug = None
        self._pruefe_ordner()

    def _einsatz_gewaehlt(self) -> None:
        auswahl = self.liste.selection()
        if not auswahl:
            return
        einsatz = self.bekannte[auswahl[0]]
        if einsatz.ordner_fehlt:
            self.umzug = einsatz
            self.ordner_var.set("")
            self._setze_name(True, einsatz.bezeichnung)
            self.start_knopf.configure(text="In neuem Ordner fortsetzen", state="disabled")
            self.hinweis_var.set("Der Ordner dieses Einsatzes fehlt. Bitte einen neuen Ordner wählen.")
            return
        self.umzug = None
        self.ordner_var.set(str(einsatz.ordner))
        self._pruefe_ordner()

    def _ordner_waehlen(self) -> None:
        gewaehlt = filedialog.askdirectory(parent=self.root, title="Datenpfad wählen", mustexist=False)
        if gewaehlt:
            self.ordner_var.set(gewaehlt)
            self._pruefe_ordner()

    def _setze_name(self, gesperrt: bool, bezeichnung: str | None = None) -> None:
        self.name_eingabe.configure(state="normal")
        if bezeichnung is not None:
            # Nur gesperrt ist es ein fremder Name: Was jemand selbst eintippt, bleibt, wie es ist.
            self.name_var.set(farben.darstellbar(bezeichnung) if gesperrt else bezeichnung)
        elif gesperrt is False and self.analyse is not None and self.analyse.einsatz is not None:
            self.name_var.set("")  # Name des zuvor angezeigten Einsatzes nicht übernehmen
        self.name_eingabe.configure(
            state="disabled" if gesperrt else "normal", text_color=farben.MUTED if gesperrt else farben.TEXT
        )

    def _pruefe_ordner(self) -> None:
        text = self.ordner_var.get().strip()
        self._generation += 1
        if not text:
            self.analyse = None
            if self.umzug is None:
                self.hinweis_var.set(_KEIN_ORDNER)
                self.start_knopf.configure(text="Einsatz starten", state="disabled")
            return
        generation = self._generation
        pfad = Path(text)

        def fertig(analyse: object) -> None:
            if generation == self._generation:
                self._zeige_analyse(analyse)  # type: ignore[arg-type]

        self._im_hintergrund(
            lambda: ordner_modul.analysiere(self.data_dir, pfad), fertig, lambda exc: self.hinweis_var.set(farben.darstellbar(str(exc)))
        )

    def _zeige_analyse(self, analyse: Analyse) -> ordner_modul.Vorschlag:
        vorschlag = ordner_modul.vorschlag(analyse, self.umzug)
        self._setze_name(vorschlag.name_gesperrt, vorschlag.bezeichnung)
        self.analyse = analyse
        self.hinweis_var.set(farben.darstellbar(vorschlag.hinweis))
        self.start_knopf.configure(text=vorschlag.knopf, state="normal" if vorschlag.erlaubt else "disabled")
        return vorschlag

    def _start_abbrechen(self) -> None:
        self._startet = False
        self._fortschritt_zuruecksetzen()
        self.start_knopf.configure(state="normal")

    def _start_fehler(self, exc: Exception) -> None:
        self.dienste = None
        self._start_abbrechen()
        if self._schliessen_nach_start:
            self.root.destroy()
            return
        messagebox.showerror("Meldi", farben.darstellbar(str(exc)), parent=self.root)

    def _fortschritt_zuruecksetzen(self) -> None:
        self._fortschritt = None
        if self._hinweis_vor_fortschritt is not None:
            self.hinweis_var.set(self._hinweis_vor_fortschritt)
            self._hinweis_vor_fortschritt = None
        self.ohne_zertifikat_knopf.grid_remove()

    def _ohne_zertifikat(self) -> None:
        self._start_abbruch.set()
        self.ohne_zertifikat_knopf.configure(state="disabled")

    def _starten_klick(self) -> None:
        text = self.ordner_var.get().strip()
        if not text:
            messagebox.showwarning("Meldi", _KEIN_ORDNER, parent=self.root)
            return
        self._startet = True
        self._start_abbruch = threading.Event()
        self.start_knopf.configure(state="disabled")
        self._generation += 1
        pfad = Path(text)
        # Frisch prüfen: Das Feld kann seit der Anzeige getippt worden sein, der Ordner sich geändert haben.
        self._im_hintergrund(
            lambda: ordner_modul.analysiere(self.data_dir, pfad), self._nach_analyse, self._start_fehler
        )

    def _nach_analyse(self, ergebnis: object) -> None:
        if self._schliessen_nach_start:
            self.root.destroy()
            return
        analyse: Analyse = ergebnis  # type: ignore[assignment]
        vorschlag = self._zeige_analyse(analyse)
        if not vorschlag.erlaubt:
            self._startet = False
            return
        if vorschlag.rueckfrage and not messagebox.askyesno(
            "Meldi", farben.darstellbar(vorschlag.rueckfrage), parent=self.root):
            self._start_abbrechen()
            return
        umzug, bezeichnung, abbruch = self.umzug, self.name_var.get(), self._start_abbruch
        art = self._gewaehlte_verbindung()

        def melde(text: str) -> None:
            self._fortschritt = text  # Tk nur im Hauptthread anfassen, siehe _zeige_fortschritt

        def arbeit() -> tuple[Startauftrag, prozesse.Dienste]:
            auftrag = ordner_modul.vorbereiten(self.data_dir, analyse, umzug, bezeichnung)
            try:
                verb.speichere_wahl(self.data_dir, art)  # gemerkt für den nächsten Start
            except OSError:
                log.exception("Verbindungsart nicht gespeichert")
            dienste = prozesse.dienste_fuer(self.data_dir, auftrag, melde=melde, abbruch=abbruch, verbindung=art)
            if not self._schliessen_nach_start:  # Fenster wurde während lego geschlossen
                dienste.starten()
            return auftrag, dienste

        self._im_hintergrund(arbeit, self._gestartet, self._start_fehler)
        self._zeige_fortschritt()

    def _zeige_fortschritt(self) -> None:
        if not self._startet:
            return
        text, self._fortschritt = self._fortschritt, None
        if text:
            if self._hinweis_vor_fortschritt is None:
                self._hinweis_vor_fortschritt = self.hinweis_var.get()
            self.hinweis_var.set(text)
            if not self._start_abbruch.is_set():
                self.ohne_zertifikat_knopf.configure(state="normal")
                self.ohne_zertifikat_knopf.grid()
        self.root.after(_FORTSCHRITT_MS, self._zeige_fortschritt)

    def _gestartet(self, ergebnis: object) -> None:
        self.auftrag, self.dienste = ergebnis  # type: ignore[misc]
        self._startet = False
        self._fortschritt_zuruecksetzen()
        if self._schliessen_nach_start:
            self._wird_beendet = True
            self._im_hintergrund(self.dienste.stoppen, lambda _: self._beendet(), lambda _: self._beendet())
            return
        prozesse.standby_verhindern()  # Hauptthread: Der Zustand gilt nur für den aufrufenden Thread
        self.zeige_betrieb()

    # --- Laufender Betrieb ----------------------------------------------------------------------------------

    def zeige_betrieb(self) -> None:
        assert self.auftrag is not None and self.dienste is not None
        self._leeren()
        mit_zertifikat = self.dienste.zertifikat is not None
        self.root.geometry(_GROESSE_BETRIEB_ZERTIFIKAT if mit_zertifikat else _GROESSE_BETRIEB)
        rahmen = self.rahmen
        rahmen.columnconfigure(1, weight=1)
        ctk.CTkLabel(rahmen, text=farben.darstellbar(self.auftrag.bezeichnung), font=self._titel_schrift).grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 12)
        )
        # Die Handys kommen über die QR-Codes, nur der ELW-Rechner braucht diesen Knopf.
        farben.HauptKnopf(rahmen, text="Im Browser öffnen", command=self._browser_oeffnen, width=170).grid(
            row=0, column=2, sticky="e", padx=(8, 0), pady=(0, 12)
        )
        self.server_var, self.stt_var, self.caddy_var = tk.StringVar(), tk.StringVar(), tk.StringVar()
        # Am Objekt halten: Tk hält keine Referenz, eine eingesammelte StringVar leert ihr Feld.
        self.datenpfad_var = tk.StringVar(value=str(self.auftrag.ordner))
        self.zertifikat_var = tk.StringVar()
        zeilen: list[tuple[str, tk.StringVar]] = [
            ("Datenpfad", self.datenpfad_var), ("Server", self.server_var),
            ("Spracherkennung", self.stt_var), ("HTTPS (Caddy)", self.caddy_var),
        ]
        if mit_zertifikat:  # ohne zertifikat.json bleibt das Fenster wie bisher
            zeilen.append(("Zertifikat", self.zertifikat_var))
        for i, (titel, variable) in enumerate(zeilen, start=1):
            self._feld_titel(rahmen, titel).grid(row=i, column=0, sticky="w", padx=(0, 12), pady=4)
            # Schreibgeschützte Felder, damit der Pfad markiert und kopiert werden kann.
            feld = ctk.CTkEntry(rahmen, textvariable=variable, state="readonly", height=_FELD_HOEHE)
            if variable is self.caddy_var:
                self._caddy_feld = feld
            feld.grid(row=i, column=1, columnspan=2, sticky="ew", pady=4)

        zeile = len(zeilen) + 1
        qr_rahmen = ctk.CTkFrame(rahmen, fg_color="transparent", border_width=0)
        qr_rahmen.grid(row=zeile, column=0, columnspan=3, sticky="w", pady=(12, 0))
        # Weiß wie auf Papier: Kameras lesen den Code auch im dunklen Modus des Fensters.
        # Auch der Platzhalter ist ein Bild: Ein einmal gesetztes Bild lässt sich in CTkLabel nicht wieder entfernen.
        leer = ctk.CTkImage(Image.new("RGB", (8, 8), "white"), size=(_QR_PIXEL, _QR_PIXEL))
        # Nur mit der lokalen CA: Mit dem deSEC-Zertifikat brauchen die Handys nichts zu installieren.
        self.zertifikat_qr = (
            _QrSpalte(qr_rahmen, verb.QR_ZERTIFIKAT_TITEL, leer, self._feld_schrift)
            if self.dienste.ca_root is not None else None
        )
        if self.zertifikat_qr is not None:
            self.zertifikat_qr.rahmen.pack(side="left", anchor="n", padx=(0, _QR_ABSTAND))
        self.melder_qr = _QrSpalte(
            qr_rahmen, verb.QR_MELDER_TITEL_NUMMER if self.zertifikat_qr else verb.QR_MELDER_TITEL, leer,
            self._feld_schrift,
        )
        self.melder_qr.rahmen.pack(side="left", anchor="n")

        # Gelbe Hinweise nur bei Bedarf eingeblendet, damit das Fenster ohne sie aussieht wie bisher.
        self.hinweis = ctk.CTkLabel(
            rahmen, text="", text_color=farben.WARN, font=self._feld_schrift, wraplength=_TEXTBREITE, justify="left"
        )
        self.hinweis.grid(row=zeile + 1, column=0, columnspan=3, sticky="w", pady=(12, 0))
        self.hinweis.grid_remove()
        self.warnung = ctk.CTkLabel(
            rahmen, text="", text_color=farben.DANGER, font=self._feld_schrift, wraplength=_TEXTBREITE, justify="left"
        )
        self.warnung.grid(row=zeile + 2, column=0, columnspan=3, sticky="w", pady=(12, 12))
        knoepfe = ctk.CTkFrame(rahmen, fg_color="transparent", border_width=0)
        knoepfe.grid(row=zeile + 3, column=0, columnspan=3, sticky="e")
        self.neu_knopf = self._knopf(knoepfe, "Neu starten", self._neu_starten)
        self.beenden_knopf = self._knopf(knoepfe, "Server beenden", self.schliessen)
        self.beenden_knopf.pack(side="right")
        self._ordner_fehlt = False
        self._takt()
        self._kennung_takt()

    def _browser_oeffnen(self) -> None:
        """Öffnet die ELW-Ansicht gleich mit dem ELW-Code, ohne den nur die Startseite käme."""
        # Immer über localhost, auch wenn Caddy läuft: Dort braucht der ELW-Rechner kein Zertifikat.
        ziel = prozesse.oeffnen_ziel(self._zugang["elw"] if self._zugang is not None else None)
        if not webbrowser.open(ziel):
            messagebox.showerror("Meldi", "Der Browser konnte nicht geöffnet werden.", parent=self.root)

    def _takt(self) -> None:
        if self._wird_beendet or self.dienste is None:
            return
        self._hole_health()
        self._hole_zugang()
        self._zertifikat_erneuern()
        self._aktualisiere()
        self.root.after(_TAKT_MS, self._takt)

    def _hole_health(self) -> None:
        if self._health_laeuft or self.dienste is None or not self.dienste.server.laeuft:
            return
        self._health_laeuft = True

        def fertig(wert: object) -> None:
            self._health_laeuft = False
            self._health = wert  # type: ignore[assignment]

        def fehler(_: Exception) -> None:
            self._health_laeuft = False
            self._health = None

        self._im_hintergrund(prozesse.health, fertig, fehler)

    def _hole_zugang(self) -> None:
        """Im Takt nachholen: Ersetzt das ELW den Melder-Code, zeigt das Fenster kurz darauf den neuen."""
        if self._zugang_laeuft or self.dienste is None or not self._health:
            return
        self._zugang_laeuft = True
        token = self.dienste.token

        def fertig(wert: object) -> None:
            self._zugang_laeuft = False
            if wert is not None:
                self._zugang = wert  # type: ignore[assignment]

        def fehler(_: Exception) -> None:
            self._zugang_laeuft = False

        self._im_hintergrund(lambda: prozesse.zugang(token), fertig, fehler)

    def _zeige_qr(self) -> None:
        assert self.dienste is not None
        self.melder_qr.zeige(verb.melder_qr_ansicht(self._zugang["melder"] if self._zugang else None))
        if self.zertifikat_qr is not None and self.dienste.ca_root is not None:
            self.zertifikat_qr.zeige(verb.zertifikat_qr_ansicht(self.dienste.host, self.dienste.ca_root))

    def _aktualisiere(self) -> None:
        dienste = self.dienste
        assert dienste is not None
        server = dienste.server
        if server.laeuft:
            self.server_var.set("läuft" if self._health else "startet...")
        else:
            self._health = None
            self.server_var.set(f"abgestürzt (Code {server.exitcode}), Log: {server.logdatei}")
        if self._health is None:
            self.stt_var.set("-" if not server.laeuft else "wartet auf Server...")
        elif self._health.get("stt_bereit"):  # bereit hat Vorrang vor einem früheren Ladefehler
            self.stt_var.set("bereit")
        elif self._health.get("stt_fehler"):
            self.stt_var.set(f"Modell konnte nicht geladen werden, Log: {dienste.server.logdatei}")
        else:
            self.stt_var.set("Modell lädt...")
        abgestuerzt = None
        if dienste.caddy is not None and not dienste.caddy_laeuft:
            abgestuerzt = f"abgestürzt (Code {dienste.caddy.exitcode}), Log: {dienste.caddy.logdatei}"
        caddy = verb.caddy_zeile(
            dienste.verbindung, dienste.ca_root is None, dienste.caddy_fehler, abgestuerzt
        )
        self.caddy_var.set(caddy.text)
        self._caddy_feld.configure(text_color=farben.WARN if caddy.gelb else farben.TEXT)

        self._zeige_qr()
        warnungen, hinweise = [], []
        if self._ordner_fehlt:
            warnungen.append("Einsatzordner fehlt oder ist nicht erreichbar! Neue Nachrichten sind gefährdet.")
        if dienste.abgestuerzt:
            warnungen.append("Ein Dienst ist abgestürzt.")
        host_problem = verb.host_warnung(dienste.host)
        if host_problem:
            warnungen.append(host_problem)
        if dienste.zertifikat is not None:
            anzeige = dienste.zertifikat.anzeige()
            if self.zertifikat_var.get() != anzeige.zeile:
                self.zertifikat_var.set(anzeige.zeile)
            for meldung in anzeige.meldungen:
                (warnungen if meldung.stufe == zertifikat.Stufe.FEHLER else hinweise).append(meldung.text)
        self.warnung.configure(text="\n".join(warnungen))
        self.hinweis.configure(text="\n".join(hinweise))
        if hinweise:
            self.hinweis.grid()
        else:
            self.hinweis.grid_remove()
        if dienste.abgestuerzt:
            self.neu_knopf.pack(side="right", padx=(0, 8))
        else:
            self.neu_knopf.pack_forget()

    def _zertifikat_erneuern(self) -> None:
        """Im Takt. Ob nötig, entscheidet `Stand.erneuern_noetig`: nach dem Start, im Einsatz nur im Notfall."""
        dienste = self.dienste
        if self._erneuerung_laeuft or dienste is None or not dienste.erneuerung_noetig():
            return
        self._erneuerung_laeuft = True

        def fertig(_: object) -> None:
            self._erneuerung_laeuft = False
            if not self._wird_beendet:
                self._aktualisiere()

        self._im_hintergrund(dienste.zertifikat_erneuern, fertig, fertig)

    def _kennung_takt(self) -> None:
        if self._wird_beendet or self.auftrag is None:
            return
        self.root.after(_KENNUNG_TAKT_MS, self._kennung_takt)
        if self._kennung_laeuft:  # hängende NAS: keine Threads aufstauen
            return
        self._kennung_laeuft = True
        auftrag = self.auftrag

        def fertig(vorhanden: object) -> None:
            self._kennung_laeuft = False
            self._ordner_fehlt = not vorhanden
            self._aktualisiere()

        def fehler(_: Exception) -> None:
            self._kennung_laeuft = False
            self._ordner_fehlt = True

        self._im_hintergrund(lambda: ordner_modul.kennung_vorhanden(auftrag.ordner, auftrag.kennung), fertig, fehler)

    def _neu_starten(self) -> None:
        assert self.dienste is not None
        self.neu_knopf.configure(state="disabled")

        def fertig(_: object) -> None:
            self.neu_knopf.configure(state="normal")
            self._aktualisiere()

        def fehler(exc: Exception) -> None:
            self.neu_knopf.configure(state="normal")
            messagebox.showerror("Meldi", farben.darstellbar(f"Neustart fehlgeschlagen: {exc}"), parent=self.root)

        self._im_hintergrund(self.dienste.neu_starten, fertig, fehler)

    def schliessen(self) -> None:
        if self._wird_beendet:
            return
        if self._startet:
            # Bricht ein laufendes lego ab. Der Start-Thread endet dann rasch, danach schließt das Fenster.
            self._schliessen_nach_start = True
            self._start_abbruch.set()
            self.hinweis_var.set("Wird beendet...")
            self.ohne_zertifikat_knopf.grid_remove()
            return
        if self.dienste is None:
            self.root.destroy()
            return
        if not messagebox.askyesno(
            "Server beenden?",
            "Server wirklich beenden?\n\nDie Handys verlieren die Verbindung. Der Einsatz bleibt offen und kann "
            "später mit demselben Datenpfad fortgesetzt werden.",
            icon="warning",
            default="no",
            parent=self.root,
        ):
            return
        self._wird_beendet = True
        self.beenden_knopf.configure(state="disabled", text="Wird beendet...")
        self.neu_knopf.pack_forget()
        self._im_hintergrund(self.dienste.stoppen, lambda _: self._beendet(), lambda _: self._beendet())

    def _beendet(self) -> None:
        prozesse.standby_erlauben()
        self.root.destroy()


def qr_bild(link: str) -> Image.Image:
    """Lokal mit segno, wie die QR-Codes der ELW-Ansicht. Kein externer Dienst."""
    puffer = io.BytesIO()
    segno.make(link, error="m").save(puffer, kind="png", scale=8, border=4)
    puffer.seek(0)
    return Image.open(puffer).convert("RGB")


def starte() -> None:
    data_dir = Settings().data_dir
    (data_dir / "logs").mkdir(parents=True, exist_ok=True)
    # Unter pythonw.exe gibt es keine Konsole, Fehler wären sonst unsichtbar.
    logging.basicConfig(
        filename=data_dir / "logs" / "starter.log",
        encoding="utf-8",
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    farben.anwenden()
    root = ctk.CTk()
    sperre = prozesse.StarterSperre(data_dir)
    if not sperre.erwerben():
        root.withdraw()
        messagebox.showerror("Meldi", "Meldi läuft auf diesem Rechner bereits.", parent=root)
        root.destroy()
        return
    try:
        Fenster(root, data_dir)
        root.mainloop()
    finally:
        sperre.freigeben()
