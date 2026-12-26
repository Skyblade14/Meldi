"""Dialog »ELW-Passwort« im Startfenster. Schreibt nur die Datei, ein laufender Server liest sie von selbst."""

import tkinter as tk
from pathlib import Path

import customtkinter as ctk

from app import passwort
from app.starter import farben

_BREITE = 420
_FELD_HOEHE = 40
HINWEIS = (
    "Damit melden sich weitere ELW-Plätze an, 12 bis 128 Zeichen. Es gilt für alle Einsätze. "
    "Ein neues Passwort meldet alle ab, die mit dem alten angemeldet sind."
)
UNGLEICH = "Die Eingaben stimmen nicht überein."


class PasswortDialog(ctk.CTkToplevel):
    def __init__(self, root: tk.Misc, data_dir: Path) -> None:
        super().__init__(root)
        self._data_dir = data_dir
        self.title("ELW-Passwort")
        self.resizable(False, False)
        self.transient(root)
        rahmen = ctk.CTkFrame(self, fg_color="transparent", border_width=0)
        rahmen.pack(fill="both", expand=True, padx=20, pady=20)
        gesetzt = passwort.stand(data_dir) is not None
        titel = "Es ist schon ein Passwort gesetzt." if gesetzt else "Es ist noch kein Passwort gesetzt."
        ctk.CTkLabel(rahmen, text=titel, font=ctk.CTkFont(weight="bold")).pack(anchor="w")
        ctk.CTkLabel(
            rahmen, text=HINWEIS, wraplength=_BREITE, justify="left", text_color=farben.MUTED
        ).pack(anchor="w", pady=(4, 8))
        self.eingabe = self._feld(rahmen, "Neues Passwort")
        self.wiederholung = self._feld(rahmen, "Wiederholen")
        self.fehler = ctk.CTkLabel(rahmen, text="", text_color=farben.DANGER, wraplength=_BREITE, justify="left")
        self.fehler.pack(anchor="w", pady=(8, 8))
        self.speichern_knopf = farben.HauptKnopf(rahmen, text="Speichern", command=self.speichern)
        self.speichern_knopf.pack(side="right")
        self.abbrechen_knopf = ctk.CTkButton(rahmen, text="Abbrechen", command=self.destroy, height=_FELD_HOEHE)
        self.abbrechen_knopf.pack(side="right", padx=(0, 8))
        self.bind("<Return>", lambda _: self.speichern())
        self.bind("<Escape>", lambda _: self.destroy())
        self.bind("<Map>", self._in_den_vordergrund)

    def _feld(self, rahmen: ctk.CTkFrame, titel: str) -> ctk.CTkEntry:
        ctk.CTkLabel(rahmen, text=titel).pack(anchor="w", pady=(8, 0))
        feld = ctk.CTkEntry(rahmen, show="*", width=_BREITE, height=_FELD_HOEHE)
        feld.pack(fill="x")
        return feld

    def _in_den_vordergrund(self, ereignis: tk.Event) -> None:
        if ereignis.widget is not self:  # auch die Felder darin melden sich
            return
        try:
            self.grab_set()  # geht erst, wenn das Fenster sichtbar ist
        except tk.TclError:
            pass
        self.eingabe.focus_set()

    def speichern(self) -> None:
        neu = self.eingabe.get()
        if neu != self.wiederholung.get():
            self.fehler.configure(text=UNGLEICH)
            return
        try:
            passwort.setze(self._data_dir, neu)
        except passwort.PasswortFehler as exc:
            self.fehler.configure(text=str(exc))
        except OSError as exc:
            self.fehler.configure(text=farben.darstellbar(f"Das Passwort lässt sich nicht speichern: {exc}"))
        else:
            self.destroy()
