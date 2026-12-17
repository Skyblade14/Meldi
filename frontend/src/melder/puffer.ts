/**
 * Offline-Puffer der Melder-Seite: die einzige Stelle, die auf IndexedDB zugreift.
 *
 * Hier liegen nur nicht übermittelte Nachrichten (Text, Aufnahmen, Fotos) und die eigene Anmeldung (Name, Funktion,
 * Funktionsliste), im Klartext. Gelöscht wird nach Bestätigung durch den Server, beim Abmelden, bei einem anderen
 * Einsatz und nach 48 Stunden ohne Änderung. Nichts, was zur Anmeldung berechtigt, gehört hierher.
 */
import type { Feld, FeldEingabe } from "@/shared/types";

export const DB_NAME = "meldi-melder";
/** Entwürfe und Einträge ohne Änderung verfallen nach dieser Zeit. */
export const HOECHSTALTER_MS = 48 * 60 * 60 * 1000;

const SITZUNG = "sitzung";
const EINTRAEGE = "eintraege";
const SITZUNG_SCHLUESSEL = "aktuell";
const ABMELDEMARKE = "abgemeldet";

export interface PufferSitzung {
  name: string;
  funktion: string;
  einsatz: string;
  einsatz_uid: string;
  funktionen: string[];
  aktualisiert_at: string;
}

/** Abmelden ohne Verbindung: Die Serversitzung lebt noch und wird beim nächsten Kontakt beendet. Enthält keine Person. */
export interface Abmeldemarke {
  zeit: string;
}

export interface Eintrag {
  /** Bleibt über alle Versuche gleich, damit der Server Doppelte erkennt. */
  sende_id: string;
  zustand: "entwurf" | "wartet" | "fehler";
  /** Meldung des Servers, wenn er den Eintrag nicht angenommen hat (Zustand „fehler“). */
  fehler?: string;
  /** Hinweis an den Melder, wenn ein Eintrag zum Entwurf wurde (z. B. „Aufnahme 1 nicht erkannt, bitte prüfen“). */
  hinweis?: string;
  einsatz_uid: string;
  absender: { name: string; funktion: string };
  an: string;
  /** Mit Platzhaltern `[Aufnahme n]` für Aufnahmen, die noch nicht erkannt sind. */
  inhalt: string;
  eingabe: { an?: FeldEingabe; inhalt?: FeldEingabe };
  aufnahmen: {
    nr: number;
    feld: Feld;
    blob: Blob;
    spur: string;
    /** Liegt als vorläufiger Upload auf dem Server. Fehlt bei leerer Erkennung. */
    aufnahme_id?: string;
    /** Erkannter Text. Leer heißt: erkannt, aber nichts verstanden. `undefined`: noch nicht erkannt. */
    text?: string;
    rohtext?: string;
    modell?: string;
    /** Der Text steht schon im Feld (Entwurf geöffnet), der Platzhalter ist ersetzt. */
    eingesetzt?: boolean;
  }[];
  fotos: { blob: Blob; gps?: { lat: number; lon: number }; aufgenommenAt?: string; foto_id?: string }[];
  /** Handy-Uhr, Beginn der Erfassung */
  erfasst_at: string;
  /** Handy-Uhr, Tipp auf Absenden */
  abgesendet_at?: string;
  aktualisiert_at: string;
}

/**
 * Schema-Schritte. `SCHRITTE[n]` hebt eine Datenbank von Version n auf n + 1. Eine neue Version kommt als weiterer
 * Eintrag dazu, ältere Schritte bleiben unverändert: So kommt auch ein Handy mit alter Version auf den neuesten Stand.
 */
const SCHRITTE: ((db: IDBDatabase, tx: IDBTransaction) => void)[] = [
  (db) => {
    db.createObjectStore(SITZUNG);
    db.createObjectStore(EINTRAEGE, { keyPath: "sende_id" });
  },
];

/** Führt alle Schritte von `alt` bis zur aktuellen Version aus. */
export function aktualisiereSchema(db: IDBDatabase, tx: IDBTransaction, alt: number, schritte = SCHRITTE) {
  for (let v = alt; v < schritte.length; v++) schritte[v](db, tx);
}

let verbindung: Promise<IDBDatabase> | null = null;

/** Öffnet die Datenbank einmal und behält die Verbindung. */
export function oeffne(): Promise<IDBDatabase> {
  verbindung ??= new Promise<IDBDatabase>((resolve, reject) => {
    const anfrage = indexedDB.open(DB_NAME, SCHRITTE.length);
    anfrage.onupgradeneeded = (ev) => aktualisiereSchema(anfrage.result, anfrage.transaction!, ev.oldVersion);
    anfrage.onsuccess = () => {
      const db = anfrage.result;
      // Eine neuere Version der Seite in einem anderen Tab will aktualisieren: Verbindung freigeben.
      db.onversionchange = () => schliesse();
      db.onclose = () => {
        verbindung = null;
      };
      resolve(db);
    };
    anfrage.onerror = () => reject(anfrage.error);
  });
  // Ein gescheiterter Versuch (z. B. privater Tab) darf spätere Versuche nicht blockieren.
  verbindung.catch(() => {
    verbindung = null;
  });
  return verbindung;
}

/** Schließt die Verbindung. Der nächste Zugriff öffnet neu. */
export function schliesse() {
  const alt = verbindung;
  verbindung = null;
  alt?.then((db) => db.close()).catch(() => {});
}

/** Führt `arbeit` in einer Transaktion aus und liefert deren Ergebnis, sobald die Transaktion abgeschlossen ist. */
async function transaktion<T>(
  stores: string[],
  modus: IDBTransactionMode,
  arbeit: (tx: IDBTransaction, ergebnis: (wert: T) => void) => void,
): Promise<T> {
  const db = await oeffne();
  return new Promise<T>((resolve, reject) => {
    const tx = db.transaction(stores, modus);
    let wert: T;
    tx.oncomplete = () => resolve(wert);
    tx.onerror = () => reject(tx.error);
    tx.onabort = () => reject(tx.error ?? new Error("Puffer: Transaktion abgebrochen"));
    arbeit(tx, (w) => (wert = w));
  });
}

const zeit = (e: Eintrag) => Date.parse(e.abgesendet_at ?? e.erfasst_at);

/** Reihenfolge des Versands und der Liste: Zeitpunkt des Absendens, sonst der Erfassung. */
export const aeltesteZuerst = (a: Eintrag, b: Eintrag) => zeit(a) - zeit(b) || a.sende_id.localeCompare(b.sende_id);

export function leseSitzung(): Promise<PufferSitzung | undefined> {
  return transaktion<PufferSitzung | undefined>([SITZUNG], "readonly", (tx, ergebnis) => {
    tx.objectStore(SITZUNG).get(SITZUNG_SCHLUESSEL).onsuccess = (ev) => ergebnis((ev.target as IDBRequest).result);
  });
}

/** Eine neue Anmeldung macht die Abmeldemarke gegenstandslos: Das Cookie gehört jetzt zur neuen Sitzung. */
export async function schreibeSitzung(s: Omit<PufferSitzung, "aktualisiert_at">, jetzt = new Date()): Promise<PufferSitzung> {
  const gespeichert: PufferSitzung = { ...s, aktualisiert_at: jetzt.toISOString() };
  await transaktion<void>([SITZUNG], "readwrite", (tx) => {
    tx.objectStore(SITZUNG).put(gespeichert, SITZUNG_SCHLUESSEL);
    tx.objectStore(SITZUNG).delete(ABMELDEMARKE);
  });
  return gespeichert;
}

export async function schreibeAbmeldemarke(jetzt = new Date()): Promise<void> {
  const marke: Abmeldemarke = { zeit: jetzt.toISOString() };
  await transaktion<void>([SITZUNG], "readwrite", (tx) => {
    tx.objectStore(SITZUNG).put(marke, ABMELDEMARKE);
  });
}

export function leseAbmeldemarke(): Promise<Abmeldemarke | undefined> {
  return transaktion<Abmeldemarke | undefined>([SITZUNG], "readonly", (tx, ergebnis) => {
    tx.objectStore(SITZUNG).get(ABMELDEMARKE).onsuccess = (ev) => ergebnis((ev.target as IDBRequest).result);
  });
}

export async function loescheAbmeldemarke(): Promise<void> {
  await transaktion<void>([SITZUNG], "readwrite", (tx) => {
    tx.objectStore(SITZUNG).delete(ABMELDEMARKE);
  });
}

/** Alle Einträge, die ältesten zuerst. */
export async function alleEintraege(): Promise<Eintrag[]> {
  const liste = await transaktion<Eintrag[]>([EINTRAEGE], "readonly", (tx, ergebnis) => {
    tx.objectStore(EINTRAEGE).getAll().onsuccess = (ev) => ergebnis((ev.target as IDBRequest).result);
  });
  return liste.sort(aeltesteZuerst);
}

export function leseEintrag(sendeId: string): Promise<Eintrag | undefined> {
  return transaktion<Eintrag | undefined>([EINTRAEGE], "readonly", (tx, ergebnis) => {
    tx.objectStore(EINTRAEGE).get(sendeId).onsuccess = (ev) => ergebnis((ev.target as IDBRequest).result);
  });
}

/** Schreibt den Eintrag und setzt `aktualisiert_at`. Gibt den gespeicherten Eintrag zurück. */
export async function schreibeEintrag(e: Eintrag, jetzt = new Date()): Promise<Eintrag> {
  const gespeichert: Eintrag = { ...e, aktualisiert_at: jetzt.toISOString() };
  await transaktion<void>([EINTRAEGE], "readwrite", (tx) => {
    tx.objectStore(EINTRAEGE).put(gespeichert);
  });
  return gespeichert;
}

/**
 * Liest den Eintrag, ändert ihn und schreibt ihn in derselben Transaktion zurück. So überschreibt ein Versand im
 * Hintergrund nie, was der Melder gerade am Entwurf geändert hat. `aendere` liefert den neuen Stand oder `undefined`,
 * um nichts zu schreiben. Ergebnis: der gespeicherte Eintrag, oder `undefined` (fehlt oder nicht geändert).
 */
export function aktualisiereEintrag(
  sendeId: string,
  aendere: (e: Eintrag) => Eintrag | undefined,
  jetzt = new Date(),
): Promise<Eintrag | undefined> {
  return transaktion<Eintrag | undefined>([EINTRAEGE], "readwrite", (tx, ergebnis) => {
    const store = tx.objectStore(EINTRAEGE);
    store.get(sendeId).onsuccess = (ev) => {
      const alt = (ev.target as IDBRequest).result as Eintrag | undefined;
      const neu = alt && aendere(alt);
      if (!neu) return ergebnis(undefined);
      const gespeichert: Eintrag = { ...neu, aktualisiert_at: jetzt.toISOString() };
      store.put(gespeichert);
      ergebnis(gespeichert);
    };
  });
}

/**
 * Speichert den Entwurf des Formulars, aber nie über einen Eintrag, der kein Entwurf mehr ist: Ein veralteter Entwurf
 * (etwa von `pagehide`) darf „wartet“ nicht zurückstufen. Gibt zurück, ob geschrieben wurde.
 */
export function schreibeEntwurf(e: Eintrag, jetzt = new Date()): Promise<boolean> {
  return transaktion<boolean>([EINTRAEGE], "readwrite", (tx, ergebnis) => {
    const store = tx.objectStore(EINTRAEGE);
    store.get(e.sende_id).onsuccess = (ev) => {
      const alt = (ev.target as IDBRequest).result as Eintrag | undefined;
      if (alt && alt.zustand !== "entwurf") return ergebnis(false);
      store.put({ ...e, aktualisiert_at: jetzt.toISOString() });
      ergebnis(true);
    };
  });
}

export type Loeschergebnis = "geloescht" | "fehlt" | "geaendert";

/**
 * Nach dem Versand: Löscht den Eintrag nur, wenn er noch „wartet“. Hat der Melder ihn inzwischen geöffnet (Entwurf), bleibt
 * er stehen und `sonst` ändert ihn, z. B. um zu vermerken, dass er schon angekommen ist. Alles in einer Transaktion.
 */
export function loescheWennWartet(sendeId: string, sonst?: (e: Eintrag) => Eintrag): Promise<Loeschergebnis> {
  return transaktion<Loeschergebnis>([EINTRAEGE], "readwrite", (tx, ergebnis) => {
    const store = tx.objectStore(EINTRAEGE);
    store.get(sendeId).onsuccess = (ev) => {
      const alt = (ev.target as IDBRequest).result as Eintrag | undefined;
      if (!alt) return ergebnis("fehlt");
      if (alt.zustand === "wartet") {
        store.delete(sendeId);
        return ergebnis("geloescht");
      }
      if (sonst) store.put({ ...sonst(alt), aktualisiert_at: new Date().toISOString() });
      ergebnis("geaendert");
    };
  });
}

/** Löscht nur einen Entwurf, nie einen wartenden oder abgelehnten Eintrag derselben Sende-ID. */
export function loescheEntwurf(sendeId: string): Promise<void> {
  return transaktion<void>([EINTRAEGE], "readwrite", (tx) => {
    const store = tx.objectStore(EINTRAEGE);
    store.get(sendeId).onsuccess = (ev) => {
      const alt = (ev.target as IDBRequest).result as Eintrag | undefined;
      if (alt?.zustand === "entwurf") store.delete(sendeId);
    };
  });
}

export async function loescheEintrag(sendeId: string): Promise<void> {
  await transaktion<void>([EINTRAEGE], "readwrite", (tx) => {
    tx.objectStore(EINTRAEGE).delete(sendeId);
  });
}

/** Abmelden: Einträge und gespeicherte Anmeldung, alles. */
export async function leereAlles(): Promise<void> {
  await transaktion<void>([SITZUNG, EINTRAEGE], "readwrite", (tx) => {
    tx.objectStore(SITZUNG).clear();
    tx.objectStore(EINTRAEGE).clear();
  });
}

export interface Aufgeraeumt {
  /** Länger als 48 h ohne Änderung */
  veraltet: number;
  /** Gehören zu einem anderen Einsatz */
  andererEinsatz: number;
}

/** Entfernt Einträge eines anderen Einsatzes und solche ohne Änderung seit 48 h. Jeder Eintrag zählt nur einmal. */
export function raeumeAuf(einsatzUid: string, jetzt = new Date()): Promise<Aufgeraeumt> {
  return transaktion<Aufgeraeumt>([EINTRAEGE], "readwrite", (tx, ergebnis) => {
    const store = tx.objectStore(EINTRAEGE);
    store.getAll().onsuccess = (ev) => {
      const zaehler: Aufgeraeumt = { veraltet: 0, andererEinsatz: 0 };
      for (const e of (ev.target as IDBRequest).result as Eintrag[]) {
        if (e.einsatz_uid !== einsatzUid) zaehler.andererEinsatz++;
        else if (jetzt.getTime() - Date.parse(e.aktualisiert_at) > HOECHSTALTER_MS) zaehler.veraltet++;
        else continue;
        store.delete(e.sende_id);
      }
      ergebnis(zaehler);
    };
  });
}

let persistenzGefragt = false;

/** Bittet den Browser einmal, den Puffer bei Platzmangel nicht zu räumen. Ein Nein oder ein Fehler ändert nichts. */
export async function bittePersistenz(): Promise<void> {
  if (persistenzGefragt) return;
  persistenzGefragt = true;
  try {
    await navigator.storage?.persist?.();
  } catch {
    /* kein Problem, der Puffer funktioniert auch so */
  }
}
