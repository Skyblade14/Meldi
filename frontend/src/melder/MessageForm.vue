<script setup lang="ts">
import { computed, onMounted, onUnmounted, reactive, ref, shallowRef, watch } from "vue";
import { api, ApiError } from "@/shared/api";
import { fmtZeit } from "@/shared/format";
import { bereiteFotoVor, type VorbereitetesFoto } from "@/shared/foto";
import RecordButton from "@/shared/RecordButton.vue";
import type { Feld, FeldEingabe, Me, Nachricht, TranscribeResult, Vorschlag } from "@/shared/types";
import NichtUebermittelt from "./NichtUebermittelt.vue";
import {
  aktualisiereEintrag,
  alleEintraege,
  bittePersistenz,
  type Eintrag,
  leseSitzung,
  loescheEintrag,
  loescheEntwurf,
  schreibeEintrag,
  schreibeEntwurf,
} from "./puffer";
import {
  erkenneAufnahmenImEntwurf,
  formatiereFehlende,
  formatiereNachgereicht,
  type Kontext,
  platzhalter,
  verbunden,
  type VersandErgebnis,
  wirdGesendet,
  zuordnung,
} from "./useWarteschlange";

const props = defineProps<{
  me: Me;
  /** Stößt den Versand der Warteschlange an (aus `useWarteschlange`) */
  versende?: () => Promise<unknown>;
  /** Ergebnis des letzten Versands der Warteschlange: Bestätigung zeigen, Listen neu laden */
  versand?: VersandErgebnis | null;
  /** Zählt hoch, wenn die App den Puffer verändert hat (aufgeräumt, gelöscht): Liste neu laden */
  pufferStand?: number;
}>();

/** Ab diesem Score wird ein gesprochener Empfänger direkt übernommen. */
const AUTO_UEBERNAHME_SCORE = 80;
const MAX_FOTOS = 5; // wie MELDI_MAX_FOTOS im Backend
/** Wartezeit nach der letzten Änderung, bevor der Entwurf in den Puffer geschrieben wird. */
const SPEICHER_VERZOEGERUNG_MS = 500;

const MELDUNG_GESPEICHERT = "Gespeichert, wird gesendet, sobald das ELW erreichbar ist";
const MELDUNG_WIRD_ERKANNT = "Gespeichert, die Aufnahmen werden erkannt und die Nachricht wird gesendet";
const MELDUNG_ANHAENGE_ERNEUT = "Gespeichert, Aufnahmen und Fotos werden erneut zum ELW übertragen und die Nachricht wird gesendet";

type PufferAufnahme = Eintrag["aufnahmen"][number];

interface FotoEintrag {
  key: number;
  vorschau?: string; // blob:-URL, nur im Arbeitsspeicher
  /** Das verkleinerte Foto. Bleibt für den Puffer erhalten, auch wenn es schon hochgeladen ist. */
  foto?: VorbereitetesFoto;
  id?: string;
  laedt: boolean;
  fehler?: string;
}

const gesendet = ref<Nachricht[]>([]);
const eintraege = ref<Eintrag[]>([]);
const form = reactive({ an: "", inhalt: "" });
const eingabe = reactive<{ an?: FeldEingabe; inhalt?: FeldEingabe }>({});
const vorschlaege = ref<Vorschlag[]>([]);
/**
 * Alle Aufnahmen des Formulars, so wie sie im Eintrag des Puffers stehen. Offline aufgenommene tragen ihr Audio und
 * einen Platzhalter im Text, online erkannte nur Text und `aufnahme_id` (mit leerem Audio, es muss nicht aufs Handy).
 * `shallowRef`: Die Einträge werden ersetzt, nie verändert, und dürfen nicht als Proxy in IndexedDB landen.
 */
const aufnahmen = shallowRef<PufferAufnahme[]>([]);
let erfasstAt: string | null = null;
const sendet = ref(false);
const erkennt = ref(false); // Aufnahmen eines geöffneten Entwurfs werden gerade erkannt
const fehler = ref<string | null>(null);
const bestaetigung = ref<Nachricht | null>(null);
const meldung = ref<string | null>(null);
/** Anhänge, die beim Nachreichen nicht angekommen sind (Plan 2.2) */
const meldungFehlende = ref<string | null>(null);
/** Der Entwurf lässt sich auf dem Handy nicht sichern (z. B. Speicher voll) */
const speicherFehler = ref(false);
const oeffnet = ref(false); // ein Eintrag wird gerade ins Formular geladen
const eintragHinweis = ref<string | null>(null);
const formNr = ref(0); // erzwingt frische Mikrofon-Buttons nach dem Absenden
const fotos = ref<FotoEintrag[]>([]);
const spracheBelegt = reactive({ an: false, inhalt: false });
const fotoInput = ref<HTMLInputElement | null>(null);
const inhaltFeld = ref<HTMLTextAreaElement | null>(null);
const funktionenOffline = ref<string[]>([]);
let inhaltCursor: number | null = null;
let fotoKey = 0;
/** Je Formular eine; Uploads und das Absenden tragen sie, damit der ELW sie dem Formular zuordnen kann. */
const sendeId = ref(neueSendeId());
/** Nach dem Abmelden: Das Formular schreibt nichts mehr in den Puffer. */
let geschlossen = false;

/** Zufällige ID je Formular. getRandomValues statt randomUUID: funktioniert auch ohne HTTPS (Entwicklung). */
function neueSendeId(): string {
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), (b) => b.toString(16).padStart(2, "0")).join("");
}

const kontext = (): Kontext => ({ einsatz_uid: props.me.einsatz_uid, name: props.me.name, funktion: props.me.funktion });

/** Nur Empfänger, an die in dieser Anmeldung schon gesendet wurde – neueste zuerst, ohne Doppelte. */
const empfaenger = computed(() => [...new Set(gesendet.value.map((n) => n.an))].filter((an) => an !== props.me.funktion));
/** Aufnahmen ohne Text im Feld oder Fotos ohne Upload: Das Absenden geht über die Warteschlange. */
const offeneAnhaenge = computed(() => aufnahmen.value.some((a) => !a.eingesetzt) || fotos.value.some((f) => f.foto && !f.id));
/** Warum nicht abgesendet werden kann, obwohl die Felder gefüllt sind. Unter Stress muss das am Knopf stehen. */
const sperrGrund = computed(() => {
  if (spracheBelegt.an || spracheBelegt.inhalt) return "Spracheingabe läuft. Bitte warten, bis der Text erkannt ist.";
  if (erkennt.value) return "Aufnahmen werden erkannt. Bitte warten.";
  if (fotos.value.some((f) => f.laedt)) return "Foto wird noch hochgeladen.";
  if (fotos.value.some((f) => f.fehler)) return "Fehlerhaftes Foto entfernen oder erneut hochladen.";
  return null;
});
/** Warum sich kein Eintrag öffnen lässt: Das Formular ist belegt, und was darin läuft, ginge verloren oder durcheinander. */
const oeffnenGesperrt = computed(() => {
  if (sperrGrund.value) return sperrGrund.value;
  if (sendet.value) return "Die Nachricht wird gerade gesendet.";
  if (oeffnet.value) return "Ein Eintrag wird gerade geöffnet.";
  return null;
});
const sendebereit = computed(() => form.an.trim() && form.inhalt.trim() && !sperrGrund.value && !sendet.value);

async function ladeGesendet(leeren = true) {
  if (leeren) gesendet.value = [];
  try {
    gesendet.value = await api.nachrichten({ nurEigene: true });
  } catch {
    // Nur die Übersicht. Das Erfassen geht auch ohne, und ein 401 führt schon zum Login.
  }
}

/** Nicht übermittelte Einträge dieser Person, ohne das Formular selbst. */
async function ladeListe() {
  try {
    const ich = kontext();
    eintraege.value = (await alleEintraege()).filter((e) => zuordnung(e, ich) === "gleich" && e.sende_id !== sendeId.value);
  } catch {
    eintraege.value = []; // kein Puffer (z. B. privater Tab): Erfassen und Senden gehen trotzdem
  }
}

async function ladeFunktionen() {
  try {
    funktionenOffline.value = ((await leseSitzung())?.funktionen ?? []).filter((f) => f !== props.me.funktion);
  } catch {
    funktionenOffline.value = [];
  }
}

onMounted(() => {
  void ladeGesendet();
  void ladeListe();
  window.addEventListener("pagehide", speichereEntwurf);
  document.addEventListener("visibilitychange", beiVersteckt);
});
// Neue Anmeldung nach Ablauf der Sitzung, womöglich eine andere Person: Deren Liste, nicht die alte.
watch(
  () => props.me,
  () => {
    bestaetigung.value = null;
    meldung.value = null;
    fehler.value = null;
    void ladeGesendet();
    void ladeListe();
    void ladeFunktionen();
  },
);
watch(() => props.pufferStand, ladeListe);
// Ohne Verbindung gibt es für „An“ Knöpfe mit den Funktionen des Einsatzes, aus dem Puffer.
watch(verbunden, (da) => {
  if (!da) void ladeFunktionen();
  else
    for (const f of fotos.value) if (f.foto && !f.id && !f.laedt && !f.fehler) void ladeFotoHoch(f);
}, { immediate: true });
watch(
  () => props.versand,
  (v) => {
    if (!v) return;
    const text = formatiereNachgereicht(v.gesendet);
    if (text) {
      meldung.value = text;
      meldungFehlende.value = formatiereFehlende(v.gesendet);
      bestaetigung.value = null;
    }
    void ladeGesendet(false);
    void ladeListe();
  },
);
onUnmounted(() => {
  // Kein Speichern mehr: Wer sich abmeldet, will nichts zurücklassen.
  geschlossen = true;
  clearTimeout(speicherTimer);
  window.removeEventListener("pagehide", speichereEntwurf);
  document.removeEventListener("visibilitychange", beiVersteckt);
  fotos.value.forEach(gibVorschauFrei);
});

function beginne() {
  erfasstAt ??= new Date().toISOString();
}

// --- Entwurf im Puffer ---

let speicherTimer: ReturnType<typeof setTimeout> | undefined;
let kette: Promise<unknown> = Promise.resolve();

/** Schreibzugriffe des Formulars nacheinander: Ein veralteter Entwurf überschreibt nie einen neueren Stand. */
function seriell<T>(arbeit: () => Promise<T>): Promise<T> {
  const p = kette.then(arbeit);
  kette = p.catch(() => {});
  return p;
}

const hatInhalt = () =>
  !!form.an.trim() || !!form.inhalt.trim() || aufnahmen.value.length > 0 || fotos.value.some((f) => f.foto);

function baueEintrag(zustand: Eintrag["zustand"], extra: Partial<Eintrag> = {}): Eintrag {
  return {
    sende_id: sendeId.value,
    zustand,
    einsatz_uid: props.me.einsatz_uid,
    absender: { name: props.me.name, funktion: props.me.funktion },
    an: form.an,
    inhalt: form.inhalt,
    // Als einfache Kopie: Vue-Proxys lassen sich nicht in IndexedDB schreiben.
    eingabe: JSON.parse(JSON.stringify(eingabe)),
    aufnahmen: aufnahmen.value,
    fotos: fotos.value.flatMap((f) =>
      f.foto
        ? [
            {
              blob: f.foto.blob,
              ...(f.foto.gps ? { gps: { lat: f.foto.gps.lat, lon: f.foto.gps.lon } } : {}),
              ...(f.foto.aufgenommenAt ? { aufgenommenAt: f.foto.aufgenommenAt } : {}),
              ...(f.id ? { foto_id: f.id } : {}),
            },
          ]
        : [],
    ),
    erfasst_at: erfasstAt ?? new Date().toISOString(),
    aktualisiert_at: "",
    ...extra,
  };
}

/**
 * Sichert das Formular als Entwurf, ein leeres Formular löscht den eigenen Entwurf. Ein Eintrag, der kein Entwurf mehr
 * ist („wartet“), bleibt dabei unberührt. Ohne Puffer (privater Tab) geht das Erfassen weiter, aber der Melder erfährt,
 * dass nichts gesichert ist.
 */
function speichereEntwurf(): Promise<void> {
  clearTimeout(speicherTimer);
  if (erkennt.value || geschlossen) return Promise.resolve(); // die Erkennung schreibt den Eintrag selbst
  const id = sendeId.value;
  const eintrag = hatInhalt() ? baueEintrag("entwurf") : null;
  return seriell(async () => {
    if (geschlossen) return;
    try {
      if (eintrag) {
        await schreibeEntwurf(eintrag);
        void bittePersistenz();
      } else await loescheEntwurf(id);
      speicherFehler.value = false;
    } catch {
      speicherFehler.value = true;
    }
  });
}

/**
 * Für die App vor `leereAlles()` beim Abmelden: wartet auf laufende Schreibzugriffe und verhindert alle weiteren. Sonst
 * legte ein Schreibzugriff, der noch unterwegs ist, den Eintrag nach dem Leeren wieder an.
 */
async function schliesse(): Promise<void> {
  geschlossen = true;
  clearTimeout(speicherTimer);
  await kette;
}

/** Für die App: vor dem Abmelden den Stand des Formulars in den Puffer schreiben (und danach zählen). */
defineExpose({ sichere: speichereEntwurf, schliesse });

const beiVersteckt = () => {
  if (document.visibilityState === "hidden") void speichereEntwurf();
};

function planeSpeichern() {
  clearTimeout(speicherTimer);
  speicherTimer = setTimeout(() => void speichereEntwurf(), SPEICHER_VERZOEGERUNG_MS);
}

watch(
  () => [
    form.an,
    form.inhalt,
    JSON.stringify(eingabe),
    aufnahmen.value,
    fotos.value.map((f) => `${f.key}${f.id ?? ""}${f.foto ? "+" : ""}`).join(),
  ],
  planeSpeichern,
);

// --- Aufnahmen ---

const naechsteNr = () => Math.max(0, ...aufnahmen.value.map((a) => a.nr)) + 1;

/** Online erkannte Aufnahme: Text steht schon im Feld, gemerkt wird nur die ID für die Einsatzablage. */
function merkeErkannte(feld: Feld, r: TranscribeResult) {
  if (!r.aufnahme_id) return;
  const behalten = feld === "an" ? aufnahmen.value.filter((a) => a.feld !== "an") : aufnahmen.value; // beim Empfänger zählt nur die letzte
  aufnahmen.value = [
    ...behalten,
    {
      nr: naechsteNr(),
      feld,
      blob: new Blob([]),
      spur: "",
      aufnahme_id: r.aufnahme_id,
      text: r.text,
      rohtext: r.rohtext,
      modell: r.modell,
      eingesetzt: true,
    },
  ];
}

function anErkannt(r: TranscribeResult) {
  if (!r.text) return;
  beginne();
  const [best, ...rest] = r.vorschlaege;
  if (best && best.score >= AUTO_UEBERNAHME_SCORE) {
    form.an = best.name;
    vorschlaege.value = rest.filter((v) => v.score >= 50);
  } else {
    form.an = r.text.replace(/[.!?]$/, "");
    vorschlaege.value = r.vorschlaege.filter((v) => v.score >= 40);
  }
  eingabe.an = { art: "sprache", rohtext: r.rohtext, modell: r.modell };
  aufnahmen.value = aufnahmen.value.filter((a) => a.feld !== "an");
  merkeErkannte("an", r);
}

function inhaltErkannt(r: TranscribeResult) {
  if (!r.text) return;
  beginne();
  // Mehrere Aufnahmen hintereinander werden angehängt – so kann man in Etappen diktieren.
  form.inhalt = form.inhalt.trim() ? `${form.inhalt.trim()} ${r.text}` : r.text;
  const vorher = eingabe.inhalt?.rohtext;
  eingabe.inhalt = { art: "sprache", rohtext: vorher ? `${vorher} ${r.rohtext}` : r.rohtext, modell: r.modell };
  merkeErkannte("inhalt", r);
}

function merkeCursor() {
  inhaltCursor = inhaltFeld.value?.selectionStart ?? null;
}

/**
 * Aufnahme ohne Verbindung (oder ohne Antwort beim Erkennen): Das Audio kommt in den Puffer, im Text steht ein
 * Platzhalter an der Cursorposition, sonst am Ende. Erkannt wird später.
 */
function aufgenommen(blob: Blob, spur: string) {
  beginne();
  const nr = naechsteNr();
  aufnahmen.value = [...aufnahmen.value, { nr, feld: "inhalt", blob, spur }];
  const text = form.inhalt;
  const pos = Math.min(inhaltCursor ?? text.length, text.length);
  const vor = text.slice(0, pos);
  const nach = text.slice(pos);
  form.inhalt = `${vor}${vor && !/\s$/.test(vor) ? " " : ""}${platzhalter(nr)}${nach && !/^\s/.test(nach) ? " " : ""}${nach}`;
  inhaltCursor = null;
  eingabe.inhalt ??= { art: "text" };
  // Das Audio ist nur hier: sofort sichern, nicht erst nach der Verzögerung.
  void speichereEntwurf();
}

// --- Fotos ---

async function fotoGewaehlt(e: Event) {
  const input = e.target as HTMLInputElement;
  const dateien = [...(input.files ?? [])].slice(0, MAX_FOTOS - fotos.value.length);
  input.value = ""; // keine Referenz auf die Originaldatei behalten
  for (const datei of dateien) {
    beginne();
    const eintrag = reactive<FotoEintrag>({ key: ++fotoKey, laedt: true });
    fotos.value.push(eintrag);
    try {
      const foto = await bereiteFotoVor(datei);
      if (!fotoNochDa(eintrag)) continue; // während der Vorbereitung entfernt
      eintrag.foto = foto;
      eintrag.vorschau = URL.createObjectURL(foto.blob);
    } catch {
      eintrag.laedt = false;
      eintrag.fehler = "Foto nicht lesbar";
      continue;
    }
    void speichereEntwurf(); // das Foto sofort sichern, auch wenn der Upload nicht klappt
    await ladeFotoHoch(eintrag);
  }
}

async function ladeFotoHoch(eintrag: FotoEintrag) {
  if (!eintrag.foto) return;
  const id = sendeId.value; // der Upload gehört zu diesem Formular, auch wenn es inzwischen ein anderes ist
  eintrag.fehler = undefined;
  // Ohne Verbindung bleibt das Foto im Puffer, hochgeladen wird mit dem Versand.
  if (verbunden.value === false) {
    eintrag.laedt = false;
    return;
  }
  eintrag.laedt = true;
  try {
    const { foto_id } = await api.ladeFotoHoch(eintrag.foto, id);
    if (!fotoNochDa(eintrag)) return; // entfernt – der Upload verfällt auf dem Server
    eintrag.id = foto_id;
  } catch (e) {
    if (e instanceof ApiError && e.status === 0) verbunden.value = false; // kein Fehler: Das Foto bleibt im Puffer
    else eintrag.fehler = e instanceof Error ? e.message : String(e);
  } finally {
    eintrag.laedt = false;
  }
}

const fotoNochDa = (f: FotoEintrag) => fotos.value.some((x) => x.key === f.key);

function gibVorschauFrei(f: FotoEintrag) {
  if (f.vorschau) URL.revokeObjectURL(f.vorschau);
}

function entferneFoto(f: FotoEintrag) {
  gibVorschauFrei(f);
  fotos.value = fotos.value.filter((x) => x.key !== f.key);
}

function waehleEmpfaenger(name: string) {
  beginne();
  form.an = name;
  vorschlaege.value = [];
  eingabe.an = { art: "text" };
}

// --- Absenden ---

/**
 * Speichert das Formular als „wartet“ und gibt es frei. Der Versand folgt, sobald das ELW erreichbar ist.
 * Das Formular wird zuerst und ohne Warten zurückgesetzt (neue Sende-ID): Ein `pagehide` während des Schreibens würde
 * sonst unter der alten Sende-ID einen Entwurf speichern.
 */
async function stelleInWarteschlange(abgesendetAt: string, grund: "offline" | "anhaenge" = "offline") {
  clearTimeout(speicherTimer);
  if (geschlossen) return;
  const eintrag = baueEintrag("wartet", { abgesendet_at: abgesendetAt });
  zuruecksetzen();
  try {
    await seriell(() => schreibeEintrag(eintrag));
  } catch {
    // Nichts verlieren: Das Formular bekommt seinen Inhalt zurück, der Melder kann es später erneut versuchen.
    ladeInsFormular({ ...eintrag, zustand: "entwurf" });
    fehler.value = "Nicht gespeichert: Der Speicher des Browsers steht nicht zur Verfügung. Bitte später erneut senden.";
    return;
  }
  void bittePersistenz();
  const online = verbunden.value;
  meldung.value = grund === "anhaenge" ? MELDUNG_ANHAENGE_ERNEUT : online ? MELDUNG_WIRD_ERKANNT : MELDUNG_GESPEICHERT;
  meldungFehlende.value = null;
  bestaetigung.value = null;
  void ladeListe();
  window.scrollTo({ top: 0, behavior: "smooth" });
  if (online) void props.versende?.();
}

async function absenden() {
  fehler.value = null;
  const abgesendetAt = new Date().toISOString();
  // Bekannt ohne Verbindung, oder Aufnahmen und Fotos brauchen noch den Server: über die Warteschlange.
  if (verbunden.value === false || offeneAnhaenge.value) return stelleInWarteschlange(abgesendetAt);
  sendet.value = true;
  const id = sendeId.value;
  try {
    const n = await api.sende({
      an: form.an,
      inhalt: form.inhalt,
      erfasst_at: erfasstAt ?? abgesendetAt,
      abgesendet_at: abgesendetAt,
      uhr_handy: abgesendetAt,
      eingabe: {
        an: eingabe.an ?? { art: "text" },
        inhalt: eingabe.inhalt ?? { art: "text" },
      },
      anhaenge: [
        ...[...aufnahmen.value].sort((a, b) => (a.feld === b.feld ? a.nr - b.nr : a.feld === "an" ? -1 : 1)).map((a) => a.aufnahme_id),
        ...fotos.value.map((f) => f.id),
      ].filter((x): x is string => !!x),
      sende_id: id,
      // Fehlt dem ELW ein Upload (Neustart, neue Anmeldung), kommt die Nachricht nicht ohne ihn an: Die Warteschlange lädt neu hoch.
      anhaenge_streng: true,
    });
    gesendet.value = [n, ...gesendet.value.filter((x) => x.id !== n.id)];
    bestaetigung.value = n;
    meldung.value = null;
    meldungFehlende.value = null;
    clearTimeout(speicherTimer);
    zuruecksetzen();
    void seriell(() => loescheEintrag(id)).catch(() => {});
    window.scrollTo({ top: 0, behavior: "smooth" });
  } catch (e) {
    if (e instanceof ApiError && e.status === 401) return; // Login, danach sendet man mit dem erhaltenen Text erneut
    if (e instanceof ApiError && e.status === 0) {
      // Die Verbindung ist weggefallen: nichts verlieren, mit derselben Sende-ID nachreichen.
      verbunden.value = false;
      return stelleInWarteschlange(abgesendetAt);
    }
    if (e instanceof ApiError && e.status === 409) {
      // Dem ELW fehlen Aufnahmen oder Fotos: Der Eintrag wartet, die Warteschlange lädt sie vom Handy neu hoch.
      return stelleInWarteschlange(abgesendetAt, "anhaenge");
    }
    fehler.value = `Nicht übermittelt: ${e instanceof Error ? e.message : e}. Bitte erneut senden.`;
  } finally {
    sendet.value = false;
  }
}

function leereInhalt() {
  form.inhalt = "";
  delete eingabe.inhalt;
  aufnahmen.value = aufnahmen.value.filter((a) => a.feld !== "inhalt");
}

function zuruecksetzen() {
  form.an = "";
  form.inhalt = "";
  delete eingabe.an;
  delete eingabe.inhalt;
  aufnahmen.value = [];
  fotos.value.forEach(gibVorschauFrei);
  fotos.value = [];
  vorschlaege.value = [];
  eintragHinweis.value = null;
  erfasstAt = null;
  inhaltCursor = null;
  sendeId.value = neueSendeId();
  spracheBelegt.an = spracheBelegt.inhalt = false;
  formNr.value++;
}

// --- Liste „Nicht übermittelt“ ---

function ladeInsFormular(e: Eintrag) {
  fotos.value.forEach(gibVorschauFrei);
  sendeId.value = e.sende_id;
  erfasstAt = e.erfasst_at;
  form.an = e.an;
  form.inhalt = e.inhalt;
  delete eingabe.an;
  delete eingabe.inhalt;
  Object.assign(eingabe, e.eingabe);
  aufnahmen.value = e.aufnahmen;
  fotos.value = e.fotos.map((f) => {
    const eintrag = reactive<FotoEintrag>({
      key: ++fotoKey,
      laedt: false,
      foto: { blob: f.blob, gps: f.gps, aufgenommenAt: f.aufgenommenAt },
      id: f.foto_id,
    });
    eintrag.vorschau = URL.createObjectURL(f.blob);
    return eintrag;
  });
  vorschlaege.value = [];
  inhaltCursor = null;
  spracheBelegt.an = spracheBelegt.inhalt = false;
  formNr.value++;
}

async function oeffneEintrag(e: Eintrag) {
  // Die Liste sperrt die Knöpfe schon. Das hier fängt ein Tippen ab, bevor die Oberfläche nachgezogen hat.
  if (oeffnenGesperrt.value || geschlossen || wirdGesendet.value === e.sende_id) return;
  oeffnet.value = true;
  try {
    fehler.value = null;
    meldung.value = null;
    meldungFehlende.value = null;
    bestaetigung.value = null;
    // Was im Formular steht, geht nicht verloren: erst als Entwurf sichern, dann den Eintrag laden.
    await speichereEntwurf();
    if (wirdGesendet.value === e.sende_id) {
      meldung.value = "Die Nachricht wird gerade gesendet und lässt sich nicht öffnen.";
      return;
    }
    // Immer frisch aus dem Puffer, nie die Kopie aus der Liste: Die Warteschlange kann den Eintrag inzwischen
    // zugestellt haben, dann darf er nicht als Entwurf zurückgeschrieben werden. Zustand und Entwurf in einer Transaktion.
    let hinweis: string | null = null;
    let entwurf: Eintrag | undefined;
    try {
      entwurf = await aktualisiereEintrag(e.sende_id, (x) => {
        const { fehler: ablehnung, hinweis: alterHinweis, ...rest } = x;
        hinweis = alterHinweis ?? (x.zustand === "fehler" ? `Nicht angenommen: ${ablehnung ?? "vom ELW abgelehnt"}` : null);
        return { ...rest, zustand: "entwurf" };
      });
    } catch {
      fehler.value = "Der Eintrag konnte nicht geöffnet werden: Der Speicher des Browsers steht nicht zur Verfügung.";
      return;
    }
    if (!entwurf) {
      meldung.value = "Diese Nachricht ist bereits übermittelt (oder gelöscht).";
      await ladeListe();
      return;
    }
    eintragHinweis.value = hinweis;
    ladeInsFormular(entwurf);
    await ladeListe();
    if (!verbunden.value) return;
    for (const f of fotos.value) if (f.foto && !f.id) void ladeFotoHoch(f);
    if (entwurf.aufnahmen.some((a) => a.text === undefined)) await erkenneImFormular(entwurf);
  } finally {
    oeffnet.value = false;
  }
}

/** Erkennt die Aufnahmen des geöffneten Entwurfs und setzt die Texte ein. Währenddessen ist das Formular gesperrt. */
async function erkenneImFormular(entwurf: Eintrag) {
  const id = entwurf.sende_id;
  erkennt.value = true;
  try {
    const r = await erkenneAufnahmenImEntwurf(entwurf);
    if (sendeId.value !== id) return; // das Formular ist inzwischen ein anderes
    if (r.fehler) {
      eintragHinweis.value = "Aufnahmen konnten nicht erkannt werden, bitte später erneut öffnen";
      return;
    }
    form.an = r.eintrag.an;
    form.inhalt = r.eintrag.inhalt;
    delete eingabe.an;
    delete eingabe.inhalt;
    Object.assign(eingabe, r.eintrag.eingabe);
    aufnahmen.value = r.eintrag.aufnahmen;
    if (r.eintrag.hinweis) eintragHinweis.value = r.eintrag.hinweis;
  } finally {
    erkennt.value = false;
  }
}

async function loescheAusListe(e: Eintrag) {
  if (wirdGesendet.value === e.sende_id) return; // die Warteschlange sendet ihn gerade
  try {
    await loescheEintrag(e.sende_id);
  } catch {
    /* nichts zu löschen */
  }
  await ladeListe();
}

async function sendeJetzt() {
  await props.versende?.();
  await ladeListe();
}
</script>

<template>
  <div v-if="bestaetigung" class="ok card" role="status">
    <strong>Nachricht Nr. {{ bestaetigung.lfd_nr }} übermittelt</strong>
    <span>Eingang im ELW {{ fmtZeit(bestaetigung.eingang_at) }} · an {{ bestaetigung.an }}</span>
    <span v-if="bestaetigung.fehlende_anhaenge" class="fehler">
      {{ bestaetigung.fehlende_anhaenge }} Aufnahme(n) bzw. Foto(s) sind nicht angekommen. Fotos bitte in einer neuen
      Nachricht erneut senden.
    </span>
    <button class="secondary" @click="bestaetigung = null">OK</button>
  </div>
  <div v-else-if="meldung" class="ok card" role="status" data-testid="meldung">
    <strong>{{ meldung }}</strong>
    <span v-if="meldungFehlende" class="fehler" data-testid="meldung-fehlende">{{ meldungFehlende }}</span>
    <button class="secondary" @click="meldung = null">OK</button>
  </div>

  <NichtUebermittelt
    :eintraege="eintraege"
    :sendend="wirdGesendet"
    :sperre="oeffnenGesperrt"
    @oeffnen="oeffneEintrag"
    @loeschen="loescheAusListe"
    @senden="sendeJetzt"
  />

  <form class="nachricht card" @submit.prevent="absenden">
    <div class="von">
      <span class="muted">Von</span>
      <strong>{{ me.funktion }}</strong>
    </div>

    <p v-if="eintragHinweis" class="hinweis" data-testid="entwurf-hinweis">{{ eintragHinweis }}</p>

    <section>
      <div class="feldkopf">
        <label for="an">An</label>
        <RecordButton
          :key="`an${formNr}`"
          feld="an"
          :sende-id="sendeId"
          label="Empfänger sprechen"
          :offline="!verbunden"
          @result="anErkannt"
          @belegt="spracheBelegt.an = $event"
        />
      </div>
      <input
        id="an"
        v-model="form.an"
        placeholder="Empfänger"
        autocomplete="off"
        :readonly="erkennt"
        @input="beginne(); eingabe.an ??= { art: 'text' }"
      />
      <div v-if="!verbunden && funktionenOffline.length" class="chips" data-testid="an-funktionen" aria-label="Empfänger wählen">
        <button
          v-for="f in funktionenOffline"
          :key="f"
          type="button"
          class="chip"
          :class="{ aktiv: form.an === f }"
          @click="waehleEmpfaenger(f)"
        >
          {{ f }}
        </button>
      </div>
      <div v-if="vorschlaege.length" class="vorschlaege">
        <span class="muted">Meinten Sie:</span>
        <button v-for="v in vorschlaege" :key="v.funktion_id" type="button" class="chip" @click="waehleEmpfaenger(v.name)">
          {{ v.name }}
        </button>
      </div>
      <div v-if="empfaenger.length" class="chips">
        <button
          v-for="an in empfaenger"
          :key="an"
          type="button"
          class="chip"
          :class="{ aktiv: form.an === an }"
          @click="waehleEmpfaenger(an)"
        >
          {{ an }}
        </button>
      </div>
    </section>

    <section>
      <div class="feldkopf">
        <label for="inhalt">Inhalt</label>
        <RecordButton
          :key="`inhalt${formNr}`"
          feld="inhalt"
          :sende-id="sendeId"
          label="Inhalt sprechen"
          :offline="!verbunden"
          @result="inhaltErkannt"
          @aufgenommen="aufgenommen"
          @belegt="spracheBelegt.inhalt = $event"
        />
      </div>
      <textarea
        id="inhalt"
        ref="inhaltFeld"
        v-model="form.inhalt"
        rows="5"
        placeholder="Was soll gemeldet werden?"
        :readonly="erkennt"
        @input="beginne(); eingabe.inhalt ??= { art: 'text' }; merkeCursor()"
        @blur="merkeCursor"
        @select="merkeCursor"
      />
      <button v-if="form.inhalt" type="button" class="link" @click="leereInhalt">Inhalt leeren</button>
    </section>

    <section>
      <div class="feldkopf">
        <span class="label">Fotos <span v-if="fotos.length" class="muted">({{ fotos.length }}/{{ MAX_FOTOS }})</span></span>
        <button
          v-if="fotos.length < MAX_FOTOS"
          type="button"
          class="secondary foto-btn"
          :disabled="sendet"
          @click="fotoInput?.click()"
        >
          📷 Foto aufnehmen
        </button>
        <input ref="fotoInput" type="file" accept="image/*" capture="environment" hidden @change="fotoGewaehlt" />
      </div>
      <ul v-if="fotos.length" class="fotos">
        <li v-for="f in fotos" :key="f.key" data-testid="foto-kachel" :class="{ fehler: f.fehler }">
          <img v-if="f.vorschau" :src="f.vorschau" alt="Foto-Vorschau" />
          <span v-if="f.laedt" class="status">lädt …</span>
          <span v-else-if="f.fehler" class="status">
            {{ f.fehler }}
            <button v-if="f.foto" type="button" class="link" @click="ladeFotoHoch(f)">erneut</button>
          </span>
          <button type="button" class="entfernen" aria-label="Foto entfernen" @click="entferneFoto(f)">✕</button>
        </li>
      </ul>
    </section>

    <p v-if="fehler" class="fehler">{{ fehler }}</p>
    <p v-if="speicherFehler" class="fehler" data-testid="speicher-fehler" role="alert">
      Entwurf konnte auf dem Handy nicht gespeichert werden. Bitte bald absenden oder den Text anderweitig sichern.
    </p>
    <p v-if="sperrGrund" class="muted sperr-grund">{{ sperrGrund }}</p>
    <button class="primary" :disabled="!sendebereit">{{ sendet ? "Sende …" : "Absenden" }}</button>
  </form>

  <section v-if="gesendet.length" class="gesendet">
    <h2>Gesendet</h2>
    <article v-for="n in gesendet" :key="n.id" class="card eintrag">
      <header>
        <strong>Nr. {{ n.lfd_nr }}</strong>
        <span class="muted">{{ fmtZeit(n.eingang_at) }}</span>
      </header>
      <div class="muted">
        an {{ n.an }}
        <template v-if="n.anhaenge.some((a) => a.art === 'foto')">
          · 📷 {{ n.anhaenge.filter((a) => a.art === "foto").length }}
        </template>
      </div>
      <p>{{ n.inhalt }}</p>
    </article>
  </section>
</template>

<style scoped>
.nachricht {
  display: flex;
  flex-direction: column;
  gap: 22px;
}
section {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.von {
  display: flex;
  gap: 10px;
  align-items: baseline;
  font-size: 1.1rem;
}
.hinweis {
  margin: 0;
  color: var(--warn);
  font-weight: 600;
}
.feldkopf {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
}
.feldkopf label,
.label {
  font-weight: 700;
  font-size: 1.1rem;
  padding-top: 12px;
}
.vorschlaege {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
}
.foto-btn {
  min-height: 44px;
  margin-top: 4px;
}
.fotos {
  list-style: none;
  margin: 0;
  padding: 0;
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(96px, 1fr));
  gap: 8px;
}
.fotos li {
  position: relative;
  aspect-ratio: 1;
  border: 1px solid var(--border);
  border-radius: var(--radius);
  overflow: hidden;
  background: var(--bg);
  display: flex;
  align-items: center;
  justify-content: center;
}
.fotos li.fehler {
  border-color: var(--danger);
}
.fotos img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}
.fotos .status {
  position: absolute;
  inset: auto 0 0 0;
  padding: 2px 6px;
  font-size: 0.8rem;
  background: color-mix(in srgb, var(--surface) 85%, transparent);
}
.fotos .entfernen {
  position: absolute;
  top: 4px;
  right: 4px;
  width: 44px;
  height: 44px;
  border-radius: 999px;
  border: 1px solid var(--border);
  background: var(--surface);
  font-size: 1.1rem;
}
.sperr-grund {
  margin: 0;
}
.link {
  align-self: flex-start;
  min-height: 44px;
  min-width: 44px;
  background: none;
  border: none;
  padding: 0;
  color: var(--muted);
  text-decoration: underline;
  font-size: 0.9rem;
}
.ok {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin-bottom: 16px;
  border-color: var(--ok);
  border-width: 2px;
}
.ok strong {
  color: var(--ok);
}
.ok .secondary {
  align-self: flex-start;
}
.gesendet h2 {
  font-size: 1.1rem;
  margin: 24px 0 0;
}
.eintrag header {
  display: flex;
  gap: 10px;
  align-items: baseline;
}
.eintrag p {
  margin: 6px 0 0;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
</style>
