import type { VorbereitetesFoto } from "./foto";
import type {
  AktiveAnmeldung,
  AuditEvent,
  Einsaetze,
  Feld,
  FotoUpload,
  Funktion,
  Me,
  Nachricht,
  NachrichtCreate,
  Rolle,
  Status,
  Technik,
  TranscribeResult,
  VerwaltungStatus,
  Wechsel,
  Zugang,
} from "./types";
import { zugang } from "./zugang";

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
    /** Bei 409 auf `anhaenge_streng`: IDs der Uploads, die auf dem ELW fehlen */
    public fehlende?: string[],
  ) {
    super(message);
  }
}

let abgelaufenHandler: () => void = () => {};

/** Jede Ansicht meldet hier an, was bei einer abgelaufenen Sitzung passieren soll. */
export function beiAbgelaufenerSitzung(handler: () => void) {
  abgelaufenHandler = handler;
}

export function sitzungBeendet() {
  abgelaufenHandler();
}

/** Einsatz, zu dem diese Seite gehört. Nur aus Antworten des Servers, nie aus dem Offline-Puffer. */
let einsatzUid: string | null = null;
let einsatzwechselHandler: () => void = () => location.reload();

/** Der Server läuft inzwischen mit einem anderen Einsatz: Alles auf der Seite gehört zum alten. */
export function beiEinsatzwechsel(handler: () => void) {
  einsatzwechselHandler = handler;
}

/** Diese Anfragen gehören zu keinem Einsatz oder stellen ihn erst fest. */
const OHNE_EINSATZ = ["/api/auth/me", "/api/auth/login", "/api/health", "/api/verwaltung/"];

function mitEinsatz(path: string, init: RequestInit): RequestInit {
  if (einsatzUid === null || OHNE_EINSATZ.some((p) => path.startsWith(p))) return init;
  return { ...init, headers: { ...(init.headers as Record<string, string>), "X-Meldi-Einsatz": einsatzUid } };
}

/** Wer sich anmeldet, gehört ab jetzt zu diesem Einsatz. */
function merkeEinsatz(me: Me): Me {
  einsatzUid = me.einsatz_uid ?? null;
  return me;
}

function pruefeEinsatz(me: Me): Me {
  if (einsatzUid !== null && me.einsatz_uid !== einsatzUid) {
    einsatzwechselHandler();
    throw new ApiError(412, "Der Einsatz wurde gewechselt. Die Seite lädt neu.");
  }
  return merkeEinsatz(me);
}

/** Grenzen für die Wartezeit auf den ELW. Im schlechten WLAN wartet `fetch` sonst beliebig lange. */
export const ZEIT_JSON_MS = 20_000;
export const ZEIT_UPLOAD_MS = 60_000;
/** Der Verbindungstest soll schnell antworten, sonst sieht der Melder zu spät, dass das ELW fehlt. */
export const ZEIT_PRUEFUNG_MS = 5_000;

const KEINE_VERBINDUNG = "Keine Verbindung zum ELW";
const ZEITUEBERSCHREITUNG = "Zeitüberschreitung, keine Antwort vom ELW";

async function request<T>(path: string, init: RequestInit = {}, zeitMs = ZEIT_JSON_MS): Promise<T> {
  const abbruch = new AbortController();
  let abgelaufen = false;
  const timer = setTimeout(() => {
    abgelaufen = true;
    abbruch.abort();
  }, zeitMs);
  try {
    let res: Response;
    try {
      res = await fetch(path, { credentials: "same-origin", cache: "no-store", ...mitEinsatz(path, init), signal: abbruch.signal });
    } catch {
      // Wie „keine Verbindung“: Status 0, damit Aufrufer beides gleich behandeln.
      throw new ApiError(0, abgelaufen ? ZEITUEBERSCHREITUNG : KEINE_VERBINDUNG);
    }
    if (!res.ok) {
      if (res.status === 401) sitzungBeendet();
      if (res.status === 412) einsatzwechselHandler();
      let detail = res.statusText;
      let fehlende: string[] | undefined;
      try {
        const body = await res.json();
        detail = typeof body.detail === "string" ? body.detail : "Eingabe ungültig. Bitte prüfen: leer oder zu lang?";
        if (Array.isArray(body.fehlende) && body.fehlende.every((x: unknown) => typeof x === "string")) fehlende = body.fehlende;
      } catch {
        /* kein JSON */
      }
      throw new ApiError(res.status, detail, fehlende);
    }
    return res.status === 204 ? (undefined as T) : await res.json();
  } catch (e) {
    // Das Zeitlimit gilt auch für das Lesen des Bodys.
    if (abgelaufen && !(e instanceof ApiError)) throw new ApiError(0, ZEITUEBERSCHREITUNG);
    throw e;
  } finally {
    clearTimeout(timer);
  }
}

const json = (body: unknown): RequestInit => ({
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});

export const api = {
  /** Vor der Anmeldung nur mit Code. Als Header, damit er in keinem Zugriffslog landet. */
  funktionen: () => {
    const code = zugang();
    return request<Funktion[]>("/api/auth/funktionen", code ? { headers: { "X-Meldi-Zugang": code } } : {});
  },
  /** Ohne Anmeldung erreichbar. Nur für die Verbindungsprüfung. */
  health: () => request<{ ok: boolean; stt_bereit: boolean }>("/api/health", {}, ZEIT_PRUEFUNG_MS),
  me: async (zeitMs?: number) => pruefeEinsatz(await request<Me>("/api/auth/me", {}, zeitMs)),
  login: async (name: string, rolle: Rolle, funktion: string | undefined, code: string) =>
    merkeEinsatz(await request<Me>("/api/auth/login", json({ name, rolle, funktion, zugang: code }))),
  /** Weitere ELW-Plätze. Fehler sind 403, 422 oder 429, nie 401, das gälte als abgelaufene Sitzung. */
  loginMitPasswort: async (name: string, funktion: string, passwort: string) =>
    merkeEinsatz(await request<Me>("/api/auth/login", json({ name, rolle: "elw", funktion, passwort }))),
  logout: () => request<void>("/api/auth/logout", { method: "POST" }),
  anmeldungen: () => request<AktiveAnmeldung[]>("/api/auth/anmeldungen"),
  /** Nur ELW. `frisch` verwirft die zwischengespeicherte Prüfung der Ablage. */
  technik: (frisch = false) => request<Technik>(`/api/technik${frisch ? "?frisch=1" : ""}`),

  /** Einsätze verwalten, nur mit `meldi server`. Die lange Frist, weil der Server dabei auf die NAS zugreift. */
  verwaltung: {
    status: () => request<VerwaltungStatus>("/api/verwaltung/status", {}, ZEIT_PRUEFUNG_MS),
    anmelden: (name: string, funktion: string, passwort: string) =>
      request<{ name: string; funktion: string }>("/api/verwaltung/anmelden", json({ name, funktion, passwort }), ZEIT_UPLOAD_MS),
    abmelden: () => request<void>("/api/verwaltung/abmelden", { method: "POST" }, ZEIT_UPLOAD_MS),
    einsaetze: () => request<Einsaetze>("/api/verwaltung/einsaetze", {}, ZEIT_UPLOAD_MS),
    anlegen: (bezeichnung: string, lokal: boolean) =>
      request<Wechsel>("/api/verwaltung/einsaetze", json({ bezeichnung, lokal }), ZEIT_UPLOAD_MS),
    fortsetzen: (kennung: string, neuer_ordner: boolean, lokal: boolean) =>
      request<Wechsel>(`/api/verwaltung/einsaetze/${kennung}/fortsetzen`, json({ neuer_ordner, lokal }), ZEIT_UPLOAD_MS),
    beenden: () => request<Wechsel>("/api/verwaltung/beenden", { method: "POST" }, ZEIT_UPLOAD_MS),
  },

  zugaenge: () => request<Zugang[]>("/api/zugang"),
  /** `stand` (z.B. erstellt_at) erzwingt nach dem Ersetzen ein neues Bild. */
  qrUrl: (rolle: Rolle, stand = "") => `/api/zugang/${rolle}/qr.svg${stand ? `?stand=${encodeURIComponent(stand)}` : ""}`,
  /** Ohne öffentliche Adresse antwortet der Server mit 204 und ohne Links: dann `undefined`. */
  ersetzeZugang: (rolle: Rolle) => request<Zugang[] | undefined>(`/api/zugang/${rolle}/ersetzen`, { method: "POST" }),

  nachrichten: ({ nurEigene = false } = {}) => request<Nachricht[]>(`/api/messages${nurEigene ? "?nur_eigene=true" : ""}`),
  sende: (n: NachrichtCreate) => request<Nachricht>("/api/messages", json(n)),
  audit: (id: number) => request<AuditEvent[]>(`/api/messages/${id}/audit`),
  setzeStatus: (id: number, status: Status) =>
    request<Nachricht>(`/api/messages/${id}/status`, { ...json({ status }), method: "PUT" }),
  anhangUrl: (nachrichtId: number, anhangId: number) => `/api/messages/${nachrichtId}/anhaenge/${anhangId}`,

  /** `sendeId`: Formular, zu dem die Aufnahme gehört. Der Server räumt nach dem Absenden nur dessen Uploads auf. */
  transcribe(audio: Blob, field: Feld, aufnahme = "", sendeId?: string) {
    const form = new FormData();
    const ext = audio.type.includes("mp4") ? "m4a" : audio.type.includes("ogg") ? "ogg" : "webm";
    form.append("audio", audio, `aufnahme.${ext}`);
    form.append("field", field);
    form.append("aufnahme", aufnahme);
    if (sendeId) form.append("sende_id", sendeId);
    return request<TranscribeResult>("/api/speech/transcribe", { method: "POST", body: form }, ZEIT_UPLOAD_MS);
  },

  ladeFotoHoch(foto: VorbereitetesFoto, sendeId?: string) {
    const form = new FormData();
    form.append("datei", foto.blob, "foto.jpg");
    if (foto.gps) {
      form.append("gps_lat", String(foto.gps.lat));
      form.append("gps_lon", String(foto.gps.lon));
    }
    if (foto.aufgenommenAt) form.append("aufgenommen_at", foto.aufgenommenAt);
    if (sendeId) form.append("sende_id", sendeId);
    return request<FotoUpload>("/api/uploads/foto", { method: "POST", body: form }, ZEIT_UPLOAD_MS);
  },
};
