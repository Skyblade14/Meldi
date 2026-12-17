/**
 * Warteschlange der Melder-Seite: Verbindungszustand und Versand der nicht übermittelten Nachrichten.
 *
 * Aufbau: Die Logik steckt in reinen Funktionen mit austauschbarer `api`, Uhr und Verbindungsmeldung
 * (`versendeAlle`, `erkenneAufnahmenImEntwurf`, `setzeTexteEin`, `zuordnung`). `useWarteschlange` verbindet sie mit dem
 * Browser (Ereignisse, Zeitgeber, Sperre über alle Tabs) und liefert den reaktiven Zustand für die Oberfläche.
 *
 * Fehler und Hinweise an einem Eintrag:
 * - `fehler` (Zustand „fehler“): Der Server hat den Eintrag abgelehnt. Die Meldung des Servers steht dort, es wird
 *   nicht wiederholt.
 * - `hinweis` (Zustand „entwurf“): Der Eintrag ging nicht von selbst raus, weil der Melder etwas prüfen muss, z. B.
 *   eine Aufnahme ohne erkannten Text. Beides getrennt, damit die Liste „Nicht angenommen: …“ nur für echte
 *   Ablehnungen zeigt.
 */
import { getCurrentScope, onScopeDispose, ref } from "vue";
import { api, ApiError } from "@/shared/api";
import type { Feld, FeldEingabe, Nachricht, NachrichtCreate, TranscribeResult } from "@/shared/types";
import {
  aktualisiereEintrag,
  alleEintraege,
  type Eintrag,
  leseEintrag,
  loescheWennWartet,
} from "./puffer";

export const SPERRE = "meldi-versand";
export const PRUEFUNG_INTERVALL_MS = 15_000;

/** Wer gerade angemeldet ist: Einträge anderer Personen oder Einsätze werden nicht angefasst. */
export interface Kontext {
  einsatz_uid: string;
  name: string;
  funktion: string;
}

export type Zuordnung = "gleich" | "andere_person" | "anderer_einsatz";

/**
 * Wem gehört der Eintrag? Name und Funktion müssen genau übereinstimmen (nur Leerzeichen am Rand zählen nicht):
 * Der Server unterscheidet Personen ebenso, nur dann erkennt er eine wiederholte Sende-ID als Doppelte.
 */
export function zuordnung(e: Pick<Eintrag, "einsatz_uid" | "absender">, ich: Kontext): Zuordnung {
  if (e.einsatz_uid !== ich.einsatz_uid) return "anderer_einsatz";
  const gleich = e.absender.name.trim() === ich.name.trim() && e.absender.funktion.trim() === ich.funktion.trim();
  return gleich ? "gleich" : "andere_person";
}

/** Teilt Einträge nach `zuordnung` auf, für die Rückfragen aus Abschnitt 1.6 des Plans. */
export function ordneZu(eintraege: Eintrag[], ich: Kontext) {
  const ergebnis: Record<Zuordnung, Eintrag[]> = { gleich: [], andere_person: [], anderer_einsatz: [] };
  for (const e of eintraege) ergebnis[zuordnung(e, ich)].push(e);
  return ergebnis;
}

export const platzhalter = (nr: number) => `[Aufnahme ${nr}]`;

export const HINWEIS_ERKENNUNG_AUS = "Spracherkennung im ELW nicht verfügbar, wird erneut versucht";

/** Fehlt ein Anhang, wird nach so vielen Runden (neu hochladen, erneut senden) ohne `anhaenge_streng` gesendet. */
const MAX_RUNDEN = 2;

const aufzaehlung = (nrs: number[]) =>
  nrs.length < 2 ? nrs.join("") : `${nrs.slice(0, -1).join(", ")} und ${nrs[nrs.length - 1]}`;

export const hinweisNichtErkannt = (nrs: number[]) =>
  `${nrs.length > 1 ? "Aufnahmen" : "Aufnahme"} ${aufzaehlung(nrs)} nicht erkannt, bitte prüfen`;

/** „2 Nachrichten nachgereicht (Nr. 17, 18)“, `null` wenn nichts gesendet wurde. */
export function formatiereNachgereicht(nachrichten: Pick<Nachricht, "lfd_nr">[]): string | null {
  if (!nachrichten.length) return null;
  const nummern = nachrichten.map((n) => n.lfd_nr).join(", ");
  return `${nachrichten.length} ${nachrichten.length === 1 ? "Nachricht" : "Nachrichten"} nachgereicht (Nr. ${nummern})`;
}

const anzahlAnhaenge = (n: number) => `${n} ${n === 1 ? "Aufnahme oder Foto" : "Aufnahmen oder Fotos"}`;

/** Nachrichten, bei denen der ELW Anhänge nicht bekommen hat, sonst `null`. Ergänzt `formatiereNachgereicht`. */
export function formatiereFehlende(nachrichten: Pick<Nachricht, "lfd_nr" | "fehlende_anhaenge">[]): string | null {
  const betroffen = nachrichten.filter((n) => (n.fehlende_anhaenge ?? 0) > 0);
  if (!betroffen.length) return null;
  const teile = betroffen.map((n) => `${anzahlAnhaenge(n.fehlende_anhaenge!)} bei Nr. ${n.lfd_nr}`);
  return `Nicht angekommen: ${teile.join(", ")}. Fotos bitte in einer neuen Nachricht erneut senden.`;
}

interface TexteEinOptionen {
  /** Der Melder hat den Text nicht gesehen: `eingabe.<feld>.geprueft = false`. */
  ungeprueft: boolean;
  /** Aufnahmen ohne erkannten Text: Platzhalter entfernen (beim Senden) oder stehen lassen (im Entwurf). */
  leereEntfernen: boolean;
}

/**
 * Setzt erkannte Texte an die Stelle der Platzhalter `[Aufnahme n]`. Hat der Melder den Platzhalter gelöscht, wird der
 * Text angehängt. Aufnahmen, die schon eingesetzt sind oder noch nicht erkannt wurden, bleiben unberührt.
 * Verändert den Eintrag nicht, `eingesetzt` nennt die Nummern der Aufnahmen mit Text.
 */
export function setzeTexteEin(e: Pick<Eintrag, "an" | "inhalt" | "eingabe" | "aufnahmen">, opt: TexteEinOptionen) {
  const felder: Record<Feld, string> = { an: e.an, inhalt: e.inhalt };
  const neu: Partial<Record<Feld, { rohtexte: string[]; modell?: string }>> = {};
  const geaendert = new Set<Feld>();
  const eingesetzt: number[] = [];

  for (const a of [...e.aufnahmen].sort((x, y) => x.nr - y.nr)) {
    if (a.eingesetzt || a.text === undefined) continue;
    const text = a.text.trim();
    if (!text && !opt.leereEntfernen) continue;
    const marke = platzhalter(a.nr);
    if (felder[a.feld].includes(marke)) {
      felder[a.feld] = felder[a.feld].split(marke).join(text);
      geaendert.add(a.feld);
    } else if (text) {
      felder[a.feld] = felder[a.feld].trim() ? `${felder[a.feld].trimEnd()} ${text}` : text;
      geaendert.add(a.feld);
    }
    if (text) {
      eingesetzt.push(a.nr);
      const sammlung = (neu[a.feld] ??= { rohtexte: [] });
      sammlung.rohtexte.push(a.rohtext?.trim() || text);
      sammlung.modell ??= a.modell;
    }
  }
  // Entfernte Platzhalter hinterlassen Doppelleerzeichen.
  for (const f of geaendert) felder[f] = felder[f].replace(/ {2,}/g, " ").trim();

  const eingabe: Partial<Record<Feld, FeldEingabe>> = { ...e.eingabe };
  for (const f of ["an", "inhalt"] as const) {
    const n = neu[f];
    if (!n) continue;
    const vorher = eingabe[f];
    const rohtexte = [vorher?.art === "sprache" ? vorher.rohtext : undefined, ...n.rohtexte].filter(Boolean);
    eingabe[f] = {
      art: "sprache",
      rohtext: rohtexte.join(" "),
      modell: vorher?.modell ?? n.modell,
      ...(opt.ungeprueft ? { geprueft: false } : {}),
    };
  }
  return { an: felder.an, inhalt: felder.inhalt, eingabe, eingesetzt };
}

export interface Umgebung {
  api: Pick<typeof api, "transcribe" | "ladeFotoHoch" | "sende" | "health">;
  jetzt: () => Date;
  /** Meldet, ob der ELW zuletzt geantwortet hat (`true`) oder nicht (`false`). */
  verbindung: (erreichbar: boolean) => void;
  /** Meldet den Eintrag, den der Versand gerade bearbeitet, und danach `null`. */
  aktuell?: (sendeId: string | null) => void;
}

/** Sende-ID des Eintrags, den die Warteschlange gerade sendet. Solange sie läuft, lässt er sich nicht öffnen oder löschen. */
export const wirdGesendet = ref<string | null>(null);

/** Ist das ELW erreichbar? Von allen Tabs und Komponenten gemeinsam genutzt. */
export const verbunden = ref(true);

const standardUmgebung: Umgebung = {
  api,
  jetzt: () => new Date(),
  verbindung: (erreichbar) => {
    verbunden.value = erreichbar;
  },
};

export interface VersandErgebnis {
  /** Vom Server bestätigt, in der Reihenfolge des Versands */
  gesendet: Nachricht[];
  /** Vom Server abgelehnt, jetzt im Zustand „fehler“ */
  abgelehnt: number;
  /** Zum Entwurf geworden, weil der Melder etwas prüfen muss */
  entwuerfe: number;
  /** Nicht entschieden (Serverfehler 5xx, Eintrag währenddessen geändert), der nächste Lauf versucht es erneut */
  offen: number;
  /** Davon Einträge, an denen sich der Hinweis geändert hat (z. B. Erkennung ausgefallen): Die Liste neu laden */
  hinweisNeu: number;
  /** Warum der Lauf vorzeitig endete */
  abgebrochen: "keine_verbindung" | "abgemeldet" | null;
}

type Ausgang =
  | { art: "gesendet"; nachricht: Nachricht }
  | { art: "abgelehnt" }
  | { art: "entwurf" }
  | { art: "offen"; hinweisNeu?: boolean }
  | { art: "abbruch"; grund: "keine_verbindung" | "abgemeldet" };

type Antwort<T> = { ok: T } | { fehler: unknown };

/** Ruft die API auf und meldet dabei den Verbindungszustand: Jede Antwort des Servers heißt „erreichbar“. */
async function rufe<T>(umg: Umgebung, aufruf: () => Promise<T>): Promise<Antwort<T>> {
  try {
    const ok = await aufruf();
    umg.verbindung(true);
    return { ok };
  } catch (fehler) {
    umg.verbindung(!(fehler instanceof ApiError) || fehler.status !== 0);
    return { fehler };
  }
}

const aendereWartend = (sendeId: string, aendere: (e: Eintrag) => Eintrag | undefined) =>
  aktualisiereEintrag(sendeId, (e) => (e.zustand === "wartet" ? aendere(e) : undefined));

/** Setzt das Ergebnis einer Erkennung beim Eintrag ein. Zugeordnet über die Nummer der Aufnahme. */
const merkeErkennung = (nr: number, r: TranscribeResult) => (e: Eintrag): Eintrag => {
  const { hinweis, ...rest } = e;
  return {
    ...rest,
    // Die Erkennung antwortet wieder: Der Hinweis, dass sie ausgefallen war, ist überholt.
    ...(hinweis && hinweis !== HINWEIS_ERKENNUNG_AUS ? { hinweis } : {}),
    aufnahmen: e.aufnahmen.map((a) =>
      a.nr === nr ? { ...a, text: r.text, rohtext: r.rohtext, modell: r.modell, aufnahme_id: r.aufnahme_id ?? undefined } : a,
    ),
  };
};

/** Nur die neue ID einer Aufnahme, deren Upload auf dem ELW fehlte. Der Text bleibt, wie der Melder ihn gesehen hat. */
const merkeNeueId = (nr: number, r: TranscribeResult) => (e: Eintrag): Eintrag => ({
  ...e,
  aufnahmen: e.aufnahmen.map((a) => (a.nr === nr ? { ...a, aufnahme_id: r.aufnahme_id ?? undefined } : a)),
});

/** Was folgt aus einem Fehler der API? Lehnt der Server ab, steht die Meldung beim Eintrag. */
async function behandleFehler(e: Eintrag, fehler: unknown): Promise<Ausgang> {
  if (fehler instanceof ApiError) {
    if (fehler.status === 0) return { art: "abbruch", grund: "keine_verbindung" };
    if (fehler.status === 401) return { art: "abbruch", grund: "abgemeldet" };
    if (fehler.status < 500) {
      const gespeichert = await aendereWartend(e.sende_id, (x) => ({ ...x, zustand: "fehler", fehler: fehler.message }));
      return gespeichert ? { art: "abgelehnt" } : { art: "offen" };
    }
  }
  // Serverfehler 5xx oder Unerwartetes: nicht verwerfen, später erneut versuchen.
  return { art: "offen" };
}

/** Fehler der Erkennung: Fällt sie im ELW aus (5xx), steht das am Eintrag, der Zustand bleibt „wartet“. */
async function behandleErkennungsfehler(e: Eintrag, fehler: unknown): Promise<Ausgang> {
  if (fehler instanceof ApiError && fehler.status >= 500) {
    // Nur bei Änderung schreiben: Jeder Lauf würde sonst die 48 Stunden bis zum Verfall neu beginnen.
    const geschrieben = await aendereWartend(e.sende_id, (x) =>
      x.hinweis === HINWEIS_ERKENNUNG_AUS ? undefined : { ...x, hinweis: HINWEIS_ERKENNUNG_AUS },
    );
    return { art: "offen", hinweisNeu: !!geschrieben };
  }
  return behandleFehler(e, fehler);
}

async function machtZumEntwurf(e: Eintrag, hinweis: string): Promise<Ausgang> {
  const gespeichert = await aendereWartend(e.sende_id, (x) => ({ ...x, zustand: "entwurf", hinweis }));
  return gespeichert ? { art: "entwurf" } : { art: "offen" };
}

/**
 * Der ELW kennt Uploads nicht mehr (Neustart, neue Anmeldung): Vergisst deren IDs im Eintrag, damit sie neu hochgeladen
 * werden. Gibt den Eintrag zurück (`undefined`, wenn er sich inzwischen geändert hat) und ob alles behebbar ist.
 */
async function vergissFehlende(e: Eintrag, fehlende: string[]): Promise<{ eintrag: Eintrag; behebbar: boolean } | undefined> {
  // Eine online erkannte Aufnahme liegt nicht als Audio auf dem Handy und lässt sich nicht erneut hochladen.
  const behebbar =
    fehlende.length > 0 &&
    fehlende.every(
      (id) => e.fotos.some((f) => f.foto_id === id) || e.aufnahmen.some((a) => a.aufnahme_id === id && a.blob.size > 0),
    );
  const eintrag = await aendereWartend(e.sende_id, (x) => ({
    ...x,
    aufnahmen: x.aufnahmen.map((a) => (a.aufnahme_id && fehlende.includes(a.aufnahme_id) && a.blob.size > 0 ? { ...a, aufnahme_id: undefined } : a)),
    fotos: x.fotos.map((f) => (f.foto_id && fehlende.includes(f.foto_id) ? { ...f, foto_id: undefined } : f)),
  }));
  return eintrag && { eintrag, behebbar };
}

/** Schritte 1 bis 5 aus Abschnitt 2.3 des Plans für einen wartenden Eintrag. */
async function sendeEintrag(start: Eintrag, umg: Umgebung): Promise<Ausgang> {
  let e = start;
  let streng = true;
  let runden = 0;

  for (;;) {
    // 1. Aufnahmen erkennen. Text und ID sofort speichern, ein Abbruch beginnt nicht von vorn. Eine Aufnahme mit Text, aber
    // ohne ID (der ELW kannte ihre ID nicht mehr) wird nur neu hochgeladen: Der Text bleibt, wie der Melder ihn gesehen hat.
    const neuLeer: number[] = [];
    for (const a of e.aufnahmen) {
      const erkennen = a.text === undefined;
      if (!erkennen && (a.aufnahme_id || !a.text?.trim() || a.blob.size === 0)) continue;
      const r = await rufe(umg, () => umg.api.transcribe(a.blob, a.feld, a.spur, e.sende_id));
      if ("fehler" in r) return behandleErkennungsfehler(e, r.fehler);
      const gespeichert = await aendereWartend(e.sende_id, erkennen ? merkeErkennung(a.nr, r.ok) : merkeNeueId(a.nr, r.ok));
      if (!gespeichert) return { art: "offen" };
      e = gespeichert;
      if (erkennen && !r.ok.text.trim()) neuLeer.push(a.nr);
    }
    // Der Melder hat den Text nicht gesehen: Ohne Text geht nichts raus, er prüft zuerst.
    if (neuLeer.length) return machtZumEntwurf(e, hinweisNichtErkannt(neuLeer));

    // 2. Fotos hochladen.
    for (const [i, f] of e.fotos.entries()) {
      if (f.foto_id) continue;
      const r = await rufe(umg, () => umg.api.ladeFotoHoch({ blob: f.blob, gps: f.gps, aufgenommenAt: f.aufgenommenAt }, e.sende_id));
      if ("fehler" in r) return behandleFehler(e, r.fehler);
      const gespeichert = await aendereWartend(e.sende_id, (x) => ({
        ...x,
        fotos: x.fotos.map((g, j) => (j === i ? { ...g, foto_id: r.ok.foto_id } : g)),
      }));
      if (!gespeichert) return { art: "offen" };
      e = gespeichert;
    }

    // 3. Erkannte Texte an die Stelle der Platzhalter setzen.
    const texte = setzeTexteEin(e, { ungeprueft: true, leereEntfernen: true });
    if (!texte.an.trim() || !texte.inhalt.trim()) {
      const leer = e.aufnahmen.filter((a) => a.text !== undefined && !a.text.trim()).map((a) => a.nr);
      return machtZumEntwurf(e, leer.length ? hinweisNichtErkannt(leer) : "Text fehlt, bitte prüfen");
    }

    // 4. Senden. `abgesendet_at` darf nie nach `uhr_handy` liegen, sonst lehnt der Server mit 422 ab.
    const jetzt = umg.jetzt().toISOString();
    const abgesendet = e.abgesendet_at && Date.parse(e.abgesendet_at) < Date.parse(jetzt) ? e.abgesendet_at : jetzt;
    const nachricht: NachrichtCreate = {
      an: texte.an,
      inhalt: texte.inhalt,
      erfasst_at: e.erfasst_at,
      abgesendet_at: abgesendet,
      uhr_handy: jetzt,
      eingabe: { an: texte.eingabe.an ?? { art: "text" }, inhalt: texte.eingabe.inhalt ?? { art: "text" } },
      anhaenge: [...e.aufnahmen.map((a) => a.aufnahme_id), ...e.fotos.map((f) => f.foto_id)].filter((id): id is string => !!id),
      sende_id: e.sende_id,
      // Mit `streng` legt der ELW nichts an, wenn ihm Uploads fehlen, und die Nachricht kommt nicht ohne Anhang an.
      ...(streng ? { anhaenge_streng: true } : {}),
    };
    const r = await rufe(umg, () => umg.api.sende(nachricht));
    if ("fehler" in r) {
      if (!streng || !(r.fehler instanceof ApiError) || r.fehler.status !== 409) return behandleFehler(e, r.fehler);
      // Uploads fehlen auf dem ELW: neu hochladen und erneut senden. Nach zwei Runden, oder wenn sich etwas nicht
      // erneuern lässt, kommt die Nachricht ohne die fehlenden Anhänge an und der ELW meldet das.
      const neu = await vergissFehlende(e, r.fehler.fehlende ?? []);
      if (!neu) return { art: "offen" };
      e = neu.eintrag;
      runden++;
      if (!neu.behebbar || runden >= MAX_RUNDEN) streng = false;
      continue;
    }

    // 5. Bestätigt: aus dem Puffer löschen, aber nur, wenn der Melder ihn nicht inzwischen geöffnet hat. Sonst bliebe seine
    // Änderung unbemerkt liegen, denn der ELW kennt die Sende-ID schon.
    await loescheWennWartet(e.sende_id, (x) => ({
      ...x,
      hinweis: `Bereits als Nr. ${r.ok.lfd_nr} übermittelt. Änderungen bitte als neue Nachricht senden.`,
    }));
    return { art: "gesendet", nachricht: r.ok };
  }
}

/**
 * Ein Lauf: sendet alle wartenden Einträge dieser Person in diesem Einsatz, die ältesten zuerst. Einträge anderer
 * Personen und Einsätze bleiben unberührt (Abschnitt 1.6). Ohne Verbindung oder Anmeldung endet der Lauf sofort,
 * ein abgelehnter Eintrag hält die übrigen nicht auf.
 */
export async function versendeAlle(kontext: Kontext, umg: Umgebung = standardUmgebung): Promise<VersandErgebnis> {
  const ergebnis: VersandErgebnis = { gesendet: [], abgelehnt: 0, entwuerfe: 0, offen: 0, hinweisNeu: 0, abgebrochen: null };
  const kandidaten = (await alleEintraege()).filter((e) => e.zustand === "wartet" && zuordnung(e, kontext) === "gleich");

  for (const kandidat of kandidaten) {
    // Vor dem Lesen melden: Ab jetzt lässt sich der Eintrag in der Liste nicht mehr öffnen oder löschen.
    umg.aktuell?.(kandidat.sende_id);
    let ausgang: Ausgang;
    try {
      // Der Melder kann den Eintrag inzwischen geöffnet oder gelöscht haben.
      const e = await leseEintrag(kandidat.sende_id);
      if (!e || e.zustand !== "wartet") continue;
      ausgang = await sendeEintrag(e, umg);
    } finally {
      umg.aktuell?.(null);
    }
    if (ausgang.art === "gesendet") ergebnis.gesendet.push(ausgang.nachricht);
    else if (ausgang.art === "abgelehnt") ergebnis.abgelehnt++;
    else if (ausgang.art === "entwurf") ergebnis.entwuerfe++;
    else if (ausgang.art === "offen") {
      ergebnis.offen++;
      if (ausgang.hinweisNeu) ergebnis.hinweisNeu++;
    }
    else {
      ergebnis.abgebrochen = ausgang.grund;
      break;
    }
  }
  return ergebnis;
}

export interface EntwurfErgebnis {
  eintrag: Eintrag;
  /** Die Erkennung ist gescheitert (z. B. keine Verbindung): Der Entwurf bleibt, wie er ist. */
  fehler?: unknown;
}

/**
 * Beim Öffnen eines Entwurfs: Aufnahmen erkennen und die Texte an die Stelle der Platzhalter setzen. Erst jetzt, damit
 * der Melder den Text vor dem Absenden sieht (deshalb ohne `geprueft: false`) und die Erkennung im ELW nicht von
 * einem Schwung alter Aufnahmen blockiert wird. Ohne Text bleibt der Platzhalter stehen, dazu kommt ein Hinweis.
 */
export async function erkenneAufnahmenImEntwurf(eintrag: Eintrag, umg: Umgebung = standardUmgebung): Promise<EntwurfErgebnis> {
  let e = eintrag;
  const neuLeer: number[] = [];
  for (const a of eintrag.aufnahmen) {
    if (a.text !== undefined) continue;
    const r = await rufe(umg, () => umg.api.transcribe(a.blob, a.feld, a.spur, e.sende_id));
    if ("fehler" in r) return { eintrag: e, fehler: r.fehler };
    const gespeichert = await aktualisiereEintrag(e.sende_id, merkeErkennung(a.nr, r.ok));
    if (!gespeichert) return { eintrag: e };
    e = gespeichert;
    if (!r.ok.text.trim()) neuLeer.push(a.nr);
  }

  const gespeichert = await aktualisiereEintrag(e.sende_id, (x) => {
    const texte = setzeTexteEin(x, { ungeprueft: false, leereEntfernen: false });
    return {
      ...x,
      an: texte.an,
      inhalt: texte.inhalt,
      eingabe: texte.eingabe,
      aufnahmen: x.aufnahmen.map((a) => (texte.eingesetzt.includes(a.nr) ? { ...a, eingesetzt: true } : a)),
      ...(neuLeer.length ? { hinweis: hinweisNichtErkannt(neuLeer) } : {}),
    };
  });
  return { eintrag: gespeichert ?? e };
}

export interface WarteschlangeOptionen {
  umgebung?: Umgebung;
  /** Nach jedem Lauf, bei dem etwas passiert ist (gesendet, abgelehnt, zum Entwurf geworden, neuer Hinweis) */
  nachVersand?: (ergebnis: VersandErgebnis) => void;
}

/**
 * Verbindungszustand und Versand für die Melder-Seite. `kontext` liefert die aktuelle Anmeldung (oder `null`, solange
 * niemand angemeldet ist). `starte()` hängt die Auslöser für neue Versuche ein, `stoppe()` entfernt sie wieder.
 */
export function useWarteschlange(kontext: () => Kontext | null, optionen: WarteschlangeOptionen = {}) {
  const basis = optionen.umgebung ?? standardUmgebung;
  const umg: Umgebung = {
    ...basis,
    aktuell: (sendeId) => {
      wirdGesendet.value = sendeId;
      basis.aktuell?.(sendeId);
    },
  };
  const laeuft = ref(false);
  const letztesErgebnis = ref<VersandErgebnis | null>(null);

  let lauf: Promise<VersandErgebnis | null> | null = null;
  let nochmal = false;

  async function einLauf(): Promise<VersandErgebnis | null> {
    const ich = kontext();
    if (!ich) return null;
    // Nur ein Versand gleichzeitig über alle Tabs. Ohne Web Locks genügt die Sperre im Tab (`lauf`).
    const arbeit = () => versendeAlle(ich, umg);
    return navigator.locks ? navigator.locks.request(SPERRE, arbeit) : arbeit();
  }

  /** Sendet, was wartet. Ein zweiter Aufruf während eines Laufs löst danach genau einen weiteren Lauf aus. */
  function versende(): Promise<VersandErgebnis | null> {
    if (lauf) {
      nochmal = true;
      return lauf;
    }
    laeuft.value = true;
    lauf = (async () => {
      let ergebnis: VersandErgebnis | null = null;
      do {
        nochmal = false;
        ergebnis = await einLauf();
        if (ergebnis && (ergebnis.gesendet.length || ergebnis.abgelehnt || ergebnis.entwuerfe || ergebnis.hinweisNeu)) {
          letztesErgebnis.value = ergebnis;
          optionen.nachVersand?.(ergebnis);
        }
        if (ergebnis?.abgebrochen) nochmal = false;
      } while (nochmal);
      return ergebnis;
    })().finally(() => {
      lauf = null;
      laeuft.value = false;
    });
    return lauf;
  }

  let pruefung: Promise<boolean> | null = null;
  let nochmalPruefen = false;

  /** Fragt den ELW, ob er antwortet. Bei Erfolg geht es gleich mit dem Versand weiter. */
  function pruefeVerbindung(): Promise<boolean> {
    pruefung ??= (async () => {
      const r = await rufe(umg, () => umg.api.health());
      if ("ok" in r) {
        await versende().catch(() => {});
        return true;
      }
      return verbunden.value;
    })().finally(() => {
      pruefung = null;
      if (nochmalPruefen) {
        nochmalPruefen = false;
        void pruefeVerbindung();
      }
    });
    return pruefung;
  }

  /**
   * Ein Ereignis (online, offline, sichtbar) meldet eine Änderung. Läuft gerade eine Prüfung, kann sie älter sein als
   * die Änderung: Danach wird noch einmal geprüft.
   */
  function beiEreignis() {
    if (pruefung) nochmalPruefen = true;
    else void pruefeVerbindung();
  }

  let aufraeumen: (() => void) | null = null;

  function starte() {
    if (aufraeumen) return;
    const beiSichtbar = () => {
      if (document.visibilityState === "visible") beiEreignis();
    };
    const beiOnline = beiEreignis;
    window.addEventListener("online", beiOnline);
    // `navigator.onLine` ist unzuverlässig, aber ein Wechsel ist Anlass genug, den ELW zu fragen.
    window.addEventListener("offline", beiOnline);
    document.addEventListener("visibilitychange", beiSichtbar);
    const timer = setInterval(() => void pruefeVerbindung(), PRUEFUNG_INTERVALL_MS);
    aufraeumen = () => {
      window.removeEventListener("online", beiOnline);
      window.removeEventListener("offline", beiOnline);
      document.removeEventListener("visibilitychange", beiSichtbar);
      clearInterval(timer);
      aufraeumen = null;
    };
    void pruefeVerbindung();
  }

  const stoppe = () => aufraeumen?.();
  if (getCurrentScope()) onScopeDispose(stoppe);

  return { verbunden, laeuft, letztesErgebnis, versende, pruefeVerbindung, starte, stoppe };
}
