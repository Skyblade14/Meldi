/**
 * Verbindungszustand der Melder-Seite und alles, was das Formular zum Senden braucht. Gesendet wird nie von selbst:
 * Jede Nachricht geht nur raus, wenn der Melder im Formular „Absenden“ tippt, und erst, wenn alle Texte erkannt sind
 * und er sie gesehen hat. Was ohne Verbindung liegen bleibt, öffnet er später aus der Liste „Nicht übermittelt“.
 *
 * Aufbau: Die Logik steckt in reinen Funktionen mit austauschbarer `api`, Uhr und Verbindungsmeldung
 * (`sendeNachricht`, `erkenneAufnahmenImEntwurf`, `setzeTexteEin`, `zuordnung`). `useWarteschlange` verbindet nur die
 * Prüfung der Verbindung mit dem Browser (Ereignisse, Zeitgeber).
 */
import { getCurrentScope, onScopeDispose, ref } from "vue";
import { api, ApiError } from "@/shared/api";
import type { Feld, FeldEingabe, Nachricht, NachrichtCreate, TranscribeResult } from "@/shared/types";
import { aktualisiereEintrag, type Eintrag } from "./puffer";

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

/** Fehlt ein Anhang, wird nach so vielen Runden (neu hochladen, erneut senden) ohne `anhaenge_streng` gesendet. */
const MAX_RUNDEN = 2;

const aufzaehlung = (nrs: number[]) =>
  nrs.length < 2 ? nrs.join("") : `${nrs.slice(0, -1).join(", ")} und ${nrs[nrs.length - 1]}`;

export const hinweisNichtErkannt = (nrs: number[]) =>
  `${nrs.length > 1 ? "Aufnahmen" : "Aufnahme"} ${aufzaehlung(nrs)} nicht erkannt, bitte prüfen`;

interface TexteEinOptionen {
  /** Aufnahmen ohne erkannten Text: Platzhalter entfernen (beim Absenden) oder stehen lassen (im Entwurf). */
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
    };
  }
  return { an: felder.an, inhalt: felder.inhalt, eingabe, eingesetzt };
}

export interface Umgebung {
  api: Pick<typeof api, "transcribe" | "ladeFotoHoch" | "sende" | "health">;
  jetzt: () => Date;
  /** Meldet, ob der ELW zuletzt geantwortet hat (`true`) oder nicht (`false`). */
  verbindung: (erreichbar: boolean) => void;
}

/** Ist das ELW erreichbar? Von allen Tabs und Komponenten gemeinsam genutzt. */
export const verbunden = ref(true);

const standardUmgebung: Umgebung = {
  api,
  jetzt: () => new Date(),
  verbindung: (erreichbar) => {
    verbunden.value = erreichbar;
  },
};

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

/** Setzt das Ergebnis einer Erkennung beim Eintrag ein. Zugeordnet über die Nummer der Aufnahme. */
const merkeErkennung = (nr: number, r: TranscribeResult) => (e: Eintrag): Eintrag => ({
  ...e,
  aufnahmen: e.aufnahmen.map((a) =>
    a.nr === nr ? { ...a, text: r.text, rohtext: r.rohtext, modell: r.modell, aufnahme_id: r.aufnahme_id ?? undefined } : a,
  ),
});

type PufferAufnahme = Eintrag["aufnahmen"][number];
type PufferFoto = Eintrag["fotos"][number];

/** Der Stand des Formulars beim Absenden, im Speicher: Der Aufrufer hält ihn, `sendeNachricht` kennt keinen Puffer. */
export interface SendeEntwurf {
  sende_id: string;
  an: string;
  inhalt: string;
  eingabe: Eintrag["eingabe"];
  /** Alle Aufnahmen sind erkannt (`text` gesetzt). Nur solche mit Text und Audio werden bei Bedarf neu hochgeladen. */
  aufnahmen: PufferAufnahme[];
  fotos: PufferFoto[];
  erfasst_at: string;
  /** Erster Tipp auf „Absenden“, nie später als jetzt */
  abgesendet_at: string;
}

/** Uploads können unterwegs neue IDs bekommen haben: Der Aufrufer übernimmt sie, auch nach einem Abbruch. */
export type SendeErgebnis = { aufnahmen: PufferAufnahme[]; fotos: PufferFoto[] } & (
  | { art: "gesendet"; nachricht: Nachricht }
  | { art: "abbruch"; fehler: unknown }
);

/**
 * Der ELW kennt Uploads nicht mehr (Neustart, neue Anmeldung): Vergisst deren IDs, damit sie neu hochgeladen werden.
 * `behebbar` heißt: Alles, was fehlt, liegt auf dem Handy.
 */
function vergissFehlende(aufnahmen: PufferAufnahme[], fotos: PufferFoto[], fehlende: string[]) {
  // Eine online erkannte Aufnahme liegt nicht als Audio auf dem Handy und lässt sich nicht erneut hochladen.
  const behebbar =
    fehlende.length > 0 &&
    fehlende.every((id) => fotos.some((f) => f.foto_id === id) || aufnahmen.some((a) => a.aufnahme_id === id && a.blob.size > 0));
  return {
    behebbar,
    aufnahmen: aufnahmen.map((a) => (a.aufnahme_id && fehlende.includes(a.aufnahme_id) && a.blob.size > 0 ? { ...a, aufnahme_id: undefined } : a)),
    fotos: fotos.map((f) => (f.foto_id && fehlende.includes(f.foto_id) ? { ...f, foto_id: undefined } : f)),
  };
}

/**
 * Lädt fehlende Fotos und Aufnahmen hoch und sendet die Nachricht, mit `anhaenge_streng`. Fehlen dem ELW danach Uploads
 * (409), werden sie vom Handy neu hochgeladen und die Nachricht erneut gesendet, nach zwei Runden oder wenn sich etwas
 * nicht erneuern lässt ohne `anhaenge_streng`: Dann kommt sie ohne die fehlenden Anhänge an, und der ELW meldet das.
 * Bei jedem anderen Fehler, auch ohne Verbindung (Status 0), endet es mit `abbruch`. Der Aufrufer entscheidet.
 */
export async function sendeNachricht(daten: SendeEntwurf, umg: Umgebung = standardUmgebung): Promise<SendeErgebnis> {
  let { aufnahmen, fotos } = daten;
  let streng = true;
  let runden = 0;

  for (;;) {
    // Eine Aufnahme mit Text, aber ohne ID (der ELW kannte ihre ID nicht mehr), wird nur neu hochgeladen. Der Text bleibt,
    // wie der Melder ihn gesehen hat.
    for (const [i, a] of aufnahmen.entries()) {
      if (a.aufnahme_id || !a.text?.trim() || a.blob.size === 0) continue;
      const r = await rufe(umg, () => umg.api.transcribe(a.blob, a.feld, a.spur, daten.sende_id));
      if ("fehler" in r) return { art: "abbruch", fehler: r.fehler, aufnahmen, fotos };
      aufnahmen = aufnahmen.map((x, j) => (j === i ? { ...x, aufnahme_id: r.ok.aufnahme_id ?? undefined } : x));
    }
    for (const [i, f] of fotos.entries()) {
      if (f.foto_id) continue;
      const r = await rufe(umg, () => umg.api.ladeFotoHoch({ blob: f.blob, gps: f.gps, aufgenommenAt: f.aufgenommenAt }, daten.sende_id));
      if ("fehler" in r) return { art: "abbruch", fehler: r.fehler, aufnahmen, fotos };
      fotos = fotos.map((x, j) => (j === i ? { ...x, foto_id: r.ok.foto_id } : x));
    }

    // `abgesendet_at` darf nie nach `uhr_handy` liegen, sonst lehnt der Server mit 422 ab.
    const jetzt = umg.jetzt().toISOString();
    const nachricht: NachrichtCreate = {
      an: daten.an,
      inhalt: daten.inhalt,
      erfasst_at: daten.erfasst_at,
      abgesendet_at: Date.parse(daten.abgesendet_at) < Date.parse(jetzt) ? daten.abgesendet_at : jetzt,
      uhr_handy: jetzt,
      eingabe: { an: daten.eingabe.an ?? { art: "text" }, inhalt: daten.eingabe.inhalt ?? { art: "text" } },
      anhaenge: [
        ...[...aufnahmen].sort((a, b) => (a.feld === b.feld ? a.nr - b.nr : a.feld === "an" ? -1 : 1)).map((a) => a.aufnahme_id),
        ...fotos.map((f) => f.foto_id),
      ].filter((id): id is string => !!id),
      sende_id: daten.sende_id,
      // Mit `streng` legt der ELW nichts an, wenn ihm Uploads fehlen, und die Nachricht kommt nicht ohne Anhang an.
      ...(streng ? { anhaenge_streng: true } : {}),
    };
    const r = await rufe(umg, () => umg.api.sende(nachricht));
    if ("ok" in r) return { art: "gesendet", nachricht: r.ok, aufnahmen, fotos };
    if (!streng || !(r.fehler instanceof ApiError) || r.fehler.status !== 409) {
      return { art: "abbruch", fehler: r.fehler, aufnahmen, fotos };
    }
    const neu = vergissFehlende(aufnahmen, fotos, r.fehler.fehlende ?? []);
    ({ aufnahmen, fotos } = neu);
    runden++;
    if (!neu.behebbar || runden >= MAX_RUNDEN) streng = false;
  }
}

export interface EntwurfErgebnis {
  eintrag: Eintrag;
  /** Die Erkennung ist gescheitert (z. B. keine Verbindung): Der Entwurf bleibt, wie er ist, bis auf Aufnahmen, die schon erkannt sind. */
  fehler?: unknown;
}

/**
 * Erkennt die Aufnahmen eines Entwurfs im Puffer und setzt die Texte an die Stelle der Platzhalter. Damit der Melder
 * den Text vor dem Absenden sieht, steht er ohne `geprueft: false` im Formular. Ohne Text bleibt der Platzhalter
 * stehen, dazu kommt ein Hinweis. Der Entwurf muss im Puffer liegen und dem Formular entsprechen.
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
    const texte = setzeTexteEin(x, { leereEntfernen: false });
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

/** Braucht das Formular die Erkennung: Aufnahmen ohne Text, oder mit Text, der noch nicht im Feld steht? */
export const brauchtErkennung = (aufnahmen: Pick<PufferAufnahme, "text" | "eingesetzt">[]) =>
  aufnahmen.some((a) => a.text === undefined || (!a.eingesetzt && a.text.trim() !== ""));

/**
 * Fragt den ELW einmal, ob er antwortet, und setzt `verbunden` entsprechend. Das Formular nutzt es beim Absenden: Die
 * regelmäßige Prüfung kann bis zu 15 s hinter der Rückkehr der Verbindung liegen.
 */
export async function pruefeErreichbar(umg: Umgebung = standardUmgebung): Promise<void> {
  await rufe(umg, () => umg.api.health());
}

/**
 * Verbindungszustand für die Melder-Seite. `starte()` hängt die Auslöser für die Prüfung ein, `stoppe()` entfernt sie
 * wieder. Die Prüfung meldet nur, ob der ELW antwortet, und sendet nichts.
 */
export function useWarteschlange(umgebung: Umgebung = standardUmgebung) {
  let pruefung: Promise<boolean> | null = null;
  let nochmalPruefen = false;

  /** Fragt den ELW, ob er antwortet. */
  function pruefeVerbindung(): Promise<boolean> {
    pruefung ??= (async () => {
      const r = await rufe(umgebung, () => umgebung.api.health());
      return "ok" in r || verbunden.value;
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

  return { verbunden, pruefeVerbindung, starte, stoppe };
}
