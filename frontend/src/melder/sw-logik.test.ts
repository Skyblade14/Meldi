import { beforeEach, describe, expect, it, vi } from "vitest";
import {
  antworte,
  type Build,
  CACHE_PRAEFIX,
  cacheName,
  entscheide,
  installiere,
  NAVIGATION_ZEITLIMIT_MS,
  raeumeAuf,
  type Umgebung,
} from "./sw-logik";

const ORIGIN = "https://elw.test";
const BUILD: Build = { hash: "neu", dateien: ["/melder/", "/assets/melder-A.js", "/assets/melder-A.css"] };

function anfrage(pfad: string, method = "GET", origin = ORIGIN): { method: string; url: string } {
  return { method, url: origin + pfad };
}

describe("entscheide", () => {
  it.each(["/melder/", "/melder/index.html", "/melder/?x=1"])("Navigation %s", (pfad) => {
    expect(entscheide(anfrage(pfad), BUILD, ORIGIN)).toBe("navigation");
  });

  it("Dateien aus der Liste: Cache zuerst", () => {
    expect(entscheide(anfrage("/assets/melder-A.js"), BUILD, ORIGIN)).toBe("cache-zuerst");
  });

  it.each([
    "/api/health",
    "/api/auth/me",
    "/api/ws",
    "/api/messages/",
    "/elw/",
    "/",
    "/beobachter/",
    "/assets/elw-B.js",
    "/melder/sw.js",
    "/melder/unbekannt",
  ])("%s wird nicht beantwortet", (pfad) => {
    expect(entscheide(anfrage(pfad), BUILD, ORIGIN)).toBeNull();
  });

  it("nur GET", () => {
    for (const methode of ["POST", "PUT", "DELETE", "HEAD"]) {
      expect(entscheide(anfrage("/melder/", methode), BUILD, ORIGIN)).toBeNull();
      expect(entscheide(anfrage("/assets/melder-A.js", methode), BUILD, ORIGIN)).toBeNull();
    }
  });

  it("fremde Herkunft wird nicht beantwortet", () => {
    expect(entscheide(anfrage("/melder/", "GET", "https://fremd.test"), BUILD, ORIGIN)).toBeNull();
    expect(entscheide(anfrage("/assets/melder-A.js", "GET", "https://fremd.test"), BUILD, ORIGIN)).toBeNull();
  });

  it("ein Dateiname in der Abfrage macht aus einer fremden Adresse keine der Liste", () => {
    expect(entscheide(anfrage("/api/health?/assets/melder-A.js"), BUILD, ORIGIN)).toBeNull();
  });
});

/** Ein Cache im Speicher, der die Teile von CacheStorage und Cache nachbildet, die der Worker benutzt. */
function fakeCaches(vorhanden: Record<string, Record<string, string>> = {}) {
  const inhalt = new Map(Object.entries(vorhanden).map(([n, d]) => [n, new Map(Object.entries(d))]));
  const lager = {
    inhalt,
    async open(name: string) {
      if (!inhalt.has(name)) inhalt.set(name, new Map());
      const dateien = inhalt.get(name)!;
      return {
        async addAll(anfragen: Request[]) {
          for (const a of anfragen) dateien.set(new URL(a.url).pathname, "geladen");
        },
        async match(pfad: string) {
          const treffer = dateien.get(new URL(pfad, ORIGIN).pathname);
          return treffer === undefined ? undefined : new Response(treffer);
        },
      };
    },
    async keys() {
      return [...inhalt.keys()];
    },
    async delete(name: string) {
      return inhalt.delete(name);
    },
  };
  return lager;
}

const aktuell = cacheName(BUILD);

function umgebung(caches: ReturnType<typeof fakeCaches>, holen: Umgebung["holen"], warte?: Umgebung["warte"]): Umgebung {
  return { caches, holen, warte: warte ?? (() => new Promise(() => undefined)) };
}

const text = (r: Response) => r.text();

describe("installiere und raeumeAuf", () => {
  it("installiere lädt alle Dateien der Liste in den Cache dieses Builds, am HTTP-Cache vorbei", async () => {
    const caches = fakeCaches();
    const optionen: unknown[] = [];
    const Echt = Request;
    // happy-dom kennt `cache` nicht, deshalb die Optionen beim Erzeugen festhalten
    vi.stubGlobal("Request", class extends Echt {
      constructor(url: string, init?: RequestInit) {
        super(url, init);
        optionen.push(init);
      }
    });
    await installiere(BUILD, { caches });
    expect([...caches.inhalt.get(aktuell)!.keys()].sort()).toEqual([...BUILD.dateien].sort());
    expect(optionen).toEqual([{ cache: "reload" }, { cache: "reload" }, { cache: "reload" }]);
  });

  it("raeumeAuf löscht ältere meldi-melder-Caches und sonst nichts", async () => {
    const caches = fakeCaches({ [aktuell]: {}, [`${CACHE_PRAEFIX}alt`]: {}, [`${CACHE_PRAEFIX}aelter`]: {}, fremd: {} });
    await raeumeAuf(BUILD, { caches });
    expect([...caches.inhalt.keys()].sort()).toEqual([aktuell, "fremd"].sort());
  });
});

describe("antworte", () => {
  let request: Request;
  beforeEach(() => {
    request = new Request(`${ORIGIN}/melder/`);
  });

  it("Navigation: Antwort aus dem Netz, wenn sie rechtzeitig kommt, und nicht in den Cache geschrieben", async () => {
    const caches = fakeCaches({ [aktuell]: { "/melder/": "gespeichert" } });
    const holen = vi.fn(async () => new Response("netz"));
    const antwort = await antworte("navigation", request, BUILD, umgebung(caches, holen));
    expect(await text(antwort)).toBe("netz");
    expect(caches.inhalt.get(aktuell)!.get("/melder/")).toBe("gespeichert");
  });

  it("Navigation: Netz weg, dann die gespeicherte Seite", async () => {
    const caches = fakeCaches({ [aktuell]: { "/melder/": "gespeichert" } });
    const holen = async () => {
      throw new TypeError("Failed to fetch");
    };
    expect(await text(await antworte("navigation", request, BUILD, umgebung(caches, holen)))).toBe("gespeichert");
  });

  it("Navigation: nach dem Zeitlimit die gespeicherte Seite, auch wenn das Netz nie antwortet", async () => {
    const caches = fakeCaches({ [aktuell]: { "/melder/": "gespeichert" } });
    const warte = vi.fn(async () => undefined);
    const holen = () => new Promise<Response>(() => undefined);
    const antwort = await antworte("navigation", request, BUILD, umgebung(caches, holen, warte));
    expect(await text(antwort)).toBe("gespeichert");
    expect(warte).toHaveBeenCalledWith(NAVIGATION_ZEITLIMIT_MS);
    expect(NAVIGATION_ZEITLIMIT_MS).toBe(3000);
  });

  it("Navigation: ein Fehler nach dem Zeitlimit bleibt unbemerkt", async () => {
    const caches = fakeCaches({ [aktuell]: { "/melder/": "gespeichert" } });
    let scheitern: (e: Error) => void = () => undefined;
    const holen = () => new Promise<Response>((_ok, nein) => (scheitern = nein));
    await antworte("navigation", request, BUILD, umgebung(caches, holen, async () => undefined));
    const unbehandelt = vi.fn();
    process.on("unhandledRejection", unbehandelt);
    scheitern(new Error("spät"));
    await new Promise((fertig) => setTimeout(fertig, 10));
    process.off("unhandledRejection", unbehandelt);
    expect(unbehandelt).not.toHaveBeenCalled();
  });

  it("Navigation: Fehlerantwort wird nicht gespeichert, die gespeicherte Seite gewinnt", async () => {
    const caches = fakeCaches({ [aktuell]: { "/melder/": "gespeichert" } });
    const holen = async () => new Response("kaputt", { status: 502 });
    expect(await text(await antworte("navigation", request, BUILD, umgebung(caches, holen)))).toBe("gespeichert");
    expect(caches.inhalt.get(aktuell)!.get("/melder/")).toBe("gespeichert");
  });

  it("Navigation: ohne gespeicherte Seite zählt auch eine Fehlerantwort", async () => {
    const caches = fakeCaches();
    const holen = async () => new Response("kaputt", { status: 502 });
    const antwort = await antworte("navigation", request, BUILD, umgebung(caches, holen));
    expect(antwort.status).toBe(502);
  });

  it("Navigation: ohne gespeicherte Seite und ohne Netz scheitert die Anfrage wie ohne Worker", async () => {
    const caches = fakeCaches();
    const holen = async () => {
      throw new TypeError("Failed to fetch");
    };
    await expect(antworte("navigation", request, BUILD, umgebung(caches, holen))).rejects.toThrow("Failed to fetch");
  });

  it("Navigation: /melder/index.html bekommt die gespeicherte Seite", async () => {
    const caches = fakeCaches({ [aktuell]: { "/melder/": "gespeichert" } });
    const holen = async () => {
      throw new TypeError("Failed to fetch");
    };
    const antwort = await antworte("navigation", new Request(`${ORIGIN}/melder/index.html`), BUILD, umgebung(caches, holen));
    expect(await text(antwort)).toBe("gespeichert");
  });

  it("Datei aus der Liste: Cache zuerst, ohne das Netz zu fragen", async () => {
    const caches = fakeCaches({ [aktuell]: { "/assets/melder-A.js": "js" } });
    const holen = vi.fn(async () => new Response("netz"));
    const antwort = await antworte("cache-zuerst", new Request(`${ORIGIN}/assets/melder-A.js`), BUILD, umgebung(caches, holen));
    expect(await text(antwort)).toBe("js");
    expect(holen).not.toHaveBeenCalled();
  });

  it("Datei aus der Liste, aber nicht im Cache: aus dem Netz, ohne zu speichern", async () => {
    const caches = fakeCaches({ [aktuell]: {} });
    const holen = vi.fn(async () => new Response("netz"));
    const antwort = await antworte("cache-zuerst", new Request(`${ORIGIN}/assets/melder-A.js`), BUILD, umgebung(caches, holen));
    expect(await text(antwort)).toBe("netz");
    expect(caches.inhalt.get(aktuell)!.size).toBe(0);
  });
});
