/**
 * Entscheidungen des Service Workers der Melder-Seite, ohne Browser prüfbar.
 *
 * Der Worker hält nur gebaute Dateien der Melder-Seite vor (Datenschutz: nie API-Antworten und nie Nachrichtendaten).
 * Alles, was nicht ausdrücklich in der Build-Liste steht oder die Melder-Seite selbst ist, wird nicht beantwortet und
 * geht unverändert an den Browser, also auch die API und der WebSocket.
 */

/** Wird beim Build in den Worker geschrieben: Pfade der Dateien der Melder-Seite und eine Kennung des Builds. */
export interface Build {
  hash: string;
  dateien: string[];
}

export const CACHE_PRAEFIX = "meldi-melder-";
export const SEITE = "/melder/";
export const NAVIGATION_ZEITLIMIT_MS = 3000;

export type Aktion = "navigation" | "cache-zuerst";

export function cacheName(build: Build): string {
  return `${CACHE_PRAEFIX}${build.hash}`;
}

/** Was der Worker mit einer Anfrage tut. `null` heißt: nicht anfassen. */
export function entscheide(anfrage: { method: string; url: string }, build: Build, origin: string): Aktion | null {
  if (anfrage.method !== "GET") return null;
  const url = new URL(anfrage.url);
  if (url.origin !== origin) return null;
  if (url.pathname === SEITE || url.pathname === `${SEITE}index.html`) return "navigation";
  return build.dateien.includes(url.pathname) ? "cache-zuerst" : null;
}

/** Der Teil des Caches, den der Worker braucht. `CacheStorage` und `Cache` des Browsers passen dazu. */
export interface CacheLager {
  open(name: string): Promise<{
    addAll(anfragen: Request[]): Promise<void>;
    match(anfrage: string, optionen?: { ignoreSearch?: boolean }): Promise<Response | undefined>;
  }>;
  keys(): Promise<string[]>;
  delete(name: string): Promise<boolean>;
}

export interface Umgebung {
  caches: CacheLager;
  holen: (anfrage: Request) => Promise<Response>;
  warte: (ms: number) => Promise<void>;
}

/** `install`: alle Dateien der Liste laden. Schlägt eine fehl, scheitert die Installation und wird später wiederholt. */
export async function installiere(build: Build, umgebung: Pick<Umgebung, "caches">): Promise<void> {
  const cache = await umgebung.caches.open(cacheName(build));
  // `reload`: nicht aus dem HTTP-Cache des Browsers, sonst landet eine alte Seite im neuen Cache.
  await cache.addAll(build.dateien.map((pfad) => new Request(pfad, { cache: "reload" })));
}

/** `activate`: ältere `meldi-melder-*`-Caches löschen, fremde Caches bleiben unberührt. */
export async function raeumeAuf(build: Build, umgebung: Pick<Umgebung, "caches">): Promise<void> {
  const aktuell = cacheName(build);
  const namen = await umgebung.caches.keys();
  await Promise.all(
    namen.filter((n) => n.startsWith(CACHE_PRAEFIX) && n !== aktuell).map((n) => umgebung.caches.delete(n)),
  );
}

/**
 * Die Antwort für eine Anfrage, die `entscheide` übernommen hat.
 *
 * Die Navigation geht erst ans Netz (mit Zeitlimit), damit ein Update ankommt, sobald der Rechner erreichbar ist.
 * Die Antwort wird bewusst nicht in den Cache geschrieben: Der Cache gehört zu genau einem Build, und eine neuere
 * Seite würde dort auf Dateien zeigen, die er nicht hat. Die neue Version holt der neue Worker bei `install`.
 */
export async function antworte(
  aktion: Aktion,
  anfrage: Request,
  build: Build,
  umgebung: Umgebung,
): Promise<Response> {
  const cache = await umgebung.caches.open(cacheName(build));
  if (aktion === "cache-zuerst") {
    return (await cache.match(new URL(anfrage.url).pathname)) ?? umgebung.holen(anfrage);
  }

  const netz = umgebung.holen(anfrage);
  netz.catch(() => undefined); // verliert das Netz das Rennen, darf der Fehler nirgends unbehandelt auftauchen
  const zeitlimit = umgebung.warte(NAVIGATION_ZEITLIMIT_MS).then(() => null);
  let antwort: Response | null = null;
  try {
    antwort = await Promise.race([netz, zeitlimit]);
  } catch {
    antwort = null; // Netz weg
  }
  if (antwort?.ok) return antwort;
  // Kein Netz, zu langsam oder Fehlerantwort (etwa 502 vom Proxy): lieber die gespeicherte Seite.
  const gespeichert = await cache.match(SEITE, { ignoreSearch: true });
  if (gespeichert) return gespeichert;
  return antwort ?? netz;
}
