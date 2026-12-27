export type Rolle = "melder" | "elw" | "beobachter";
export type Status = "neu" | "erledigt";
export type Feld = "an" | "inhalt";

export interface Me {
  name: string;
  rolle: Rolle;
  funktion: string;
  einsatz: string;
  /** Zufällige Kennung des Einsatzes, nicht geheim. Unterscheidet Einsätze, `einsatz.id` tut das nicht. */
  einsatz_uid: string;
}

/** Ohne Anmeldung lesbar. `aktiv` ist falsch, wenn das Startfenster die Einsätze verwaltet. */
export interface VerwaltungStatus {
  aktiv: boolean;
  einsatz_laeuft: boolean;
  angemeldet: boolean;
  /** Je Serverstart neu: Ändert sie sich, ist der neue Server da. */
  start_id: string;
}

export interface Einsatz {
  kennung: string;
  bezeichnung: string;
  beginn: string | null;
  nachrichten: number;
  ordner: string | null;
  ordner_fehlt: boolean;
  zuletzt: string | null;
}

export interface Einsaetze {
  start_id: string;
  /** Kennung des laufenden Einsatzes */
  aktiv: string | null;
  hinweis: "" | "ordner_fehlt" | "start_fehlgeschlagen";
  /** `pfad` null und `erreichbar`: Es ist keiner eingestellt, Einsätze liegen auf dem Server selbst. */
  hauptordner: { pfad: string | null; erreichbar: boolean };
  einsaetze: Einsatz[];
}

/** `start_id` des noch laufenden Servers, er startet gleich neu. */
export interface Wechsel {
  kennung: string | null;
  start_id: string;
}

export interface AktiveAnmeldung {
  name: string;
  rolle: Rolle;
  funktion: string;
  angemeldet_at: string;
}

export interface Zugang {
  rolle: Exclude<Rolle, "elw">; // für das ELW gibt es keinen QR-Code
  /** Enthält den Code im Fragment. Nie speichern oder loggen. */
  link: string;
  erstellt_at: string;
}

export interface Funktion {
  id: number;
  name: string;
}

export interface FeldEingabe {
  art: "text" | "sprache";
  rohtext?: string;
  modell?: string;
  /** Nur `false` wird gesetzt: Text, den der Melder vor dem Absenden nicht gesehen hat. */
  geprueft?: boolean;
}

export interface NachrichtCreate {
  an: string;
  inhalt: string;
  erfasst_at?: string;
  /** Handy-Uhr beim Tipp auf Absenden */
  abgesendet_at?: string;
  /** Handy-Uhr beim Versand, daraus berechnet der Server die Abweichung zur Serverzeit */
  uhr_handy?: string;
  eingabe: Partial<Record<Feld, FeldEingabe>>;
  /** IDs vorläufig abgelegter Aufnahmen und Fotos */
  anhaenge: string[];
  /** Je Formular einmal erzeugt: erneutes Senden nach verlorener Antwort legt keine zweite Nachricht an. */
  sende_id: string;
  /** Fehlt ein Anhang, legt der ELW nichts an und antwortet 409 mit den fehlenden IDs */
  anhaenge_streng?: boolean;
}

export interface Anhang {
  id: number;
  art: "audio" | "foto";
  feld: Feld | null;
  dateiname: string;
  mime: string;
  groesse: number;
  meta: Record<string, unknown>;
}

export interface Nachricht {
  id: number;
  lfd_nr: number;
  von_funktion: string;
  von_name: string;
  an: string;
  an_funktion_id: number | null;
  inhalt: string;
  status: Status;
  erfasst_at: string | null;
  eingang_at: string;
  /** Handy-Uhr beim Absenden, unverändert. Mit `uhr_abweichung_s` auf Serverzeit umrechnen. */
  abgesendet_at: string | null;
  uhr_abweichung_s: number | null;
  /** Absenden am Handy lag über eine Minute vor dem Eingang (ohne Verbindung gesammelt) */
  nachgereicht: boolean;
  eingabe: Partial<Record<Feld, FeldEingabe>>;
  anhaenge: Anhang[];
  /** Nur in der Antwort auf das Absenden */
  fehlende_anhaenge?: number;
}

export interface AuditEvent {
  aktion: string;
  funktion: string;
  name: string;
  zeitpunkt: string;
  aenderungen: Record<string, { alt: unknown; neu: unknown }>;
}

export interface FotoUpload {
  foto_id: string;
  breite: number;
  hoehe: number;
}

export interface Vorschlag {
  funktion_id: number;
  name: string;
  score: number;
}

export interface TranscribeResult {
  text: string;
  rohtext: string;
  modell: string;
  audio_sekunden: number;
  verarbeitung_sekunden: number;
  warte_sekunden: number;
  vorschlaege: Vorschlag[];
  aufnahme_id: string | null;
}

/** Ampel der Technik-Anzeige. Der Server bewertet, das Frontend zeigt nur an. */
export type TechnikStufe = "ok" | "warnung" | "fehler";

export interface TechnikMeldung {
  bereich: "spracherkennung" | "ablage" | "lokal";
  stufe: TechnikStufe;
  text: string;
}

export interface TechnikSpracherkennung {
  aktiv: boolean;
  bereit: boolean;
  ladefehler: boolean;
  modell: string | null;
  warteschlange: number;
  /** Mittel der letzten Erkennungen (Warten + Rechnen), null ohne Messung */
  antwortzeit_s: number | null;
  anzahl_gemessen: number;
}

export interface TechnikAblage {
  pfad: string;
  beschreibbar: boolean | null;
  /** Prüfung hängt seit so vielen Sekunden (NAS antwortet nicht) */
  haengt_seit_s: number | null;
  frei_bytes: number | null;
  gesamt_bytes: number | null;
  letzter_fehler_at: string | null;
  letzter_erfolg_at: string | null;
}

export interface TechnikLokal {
  pfad: string;
  frei_bytes: number;
  gesamt_bytes: number;
  datenbank_bytes: number;
}

export interface Technik {
  stand: string;
  stufe: TechnikStufe;
  meldungen: TechnikMeldung[];
  spracherkennung: TechnikSpracherkennung;
  ablage: TechnikAblage;
  lokal: TechnikLokal;
  verbindungen: number;
  /** null im Entwicklungsstand */
  version: string | null;
  laeuft_seit: string;
}
