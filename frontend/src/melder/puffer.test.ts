import { Blob as NodeBlob } from "node:buffer";
import "fake-indexeddb/auto";
import { IDBFactory } from "fake-indexeddb";
import { beforeEach, describe, expect, it, vi } from "vitest";
import {
  aktualisiereEintrag,
  aktualisiereSchema,
  alleEintraege,
  bittePersistenz,
  DB_NAME,
  type Eintrag,
  HOECHSTALTER_MS,
  leereAlles,
  leseAbmeldemarke,
  loescheAbmeldemarke,
  loescheEntwurf,
  oeffne,
  schreibeAbmeldemarke,
  schreibeEntwurf,
  leseEintrag,
  leseSitzung,
  loescheEintrag,
  raeumeAuf,
  schliesse,
  schreibeEintrag,
  schreibeSitzung,
} from "./puffer";

const JETZT = new Date("2026-12-17T12:00:00Z");
const vor = (stunden: number) => new Date(JETZT.getTime() - stunden * 3600_000);

const eintrag = (id: string, e: Partial<Eintrag> = {}): Eintrag => ({
  sende_id: id,
  zustand: "wartet",
  einsatz_uid: "einsatz-1",
  absender: { name: "Max Muster", funktion: "EA Brand" },
  an: "Einsatzleitung",
  inhalt: "Feuer im Keller",
  eingabe: {},
  aufnahmen: [],
  fotos: [],
  erfasst_at: "2026-12-17T11:00:00Z",
  aktualisiert_at: "",
  ...e,
});

beforeEach(() => {
  schliesse();
  globalThis.indexedDB = new IDBFactory();
});

describe("Einträge", () => {
  it("speichert und liest einen Eintrag samt Blobs", async () => {
    // happy-dom hat ein eigenes Blob, das structuredClone nicht kopiert. Der Browser speichert echte Blobs.
    const blob = new NodeBlob(["audio"], { type: "audio/webm" }) as unknown as Blob;
    await schreibeEintrag(
      eintrag("a", {
        aufnahmen: [{ nr: 1, feld: "inhalt", blob, spur: "roh" }],
        fotos: [{ blob: new NodeBlob(["jpg"]) as unknown as Blob, gps: { lat: 1, lon: 2 } }],
      }),
    );
    const gelesen = await leseEintrag("a");
    expect(gelesen).toMatchObject({ sende_id: "a", inhalt: "Feuer im Keller", fotos: [{ gps: { lat: 1, lon: 2 } }] });
    expect(gelesen!.aufnahmen[0].blob.size).toBe(blob.size);
    expect(gelesen!.aufnahmen[0].blob.type).toBe("audio/webm");
  });

  it("setzt aktualisiert_at beim Schreiben", async () => {
    const e = await schreibeEintrag(eintrag("a"), JETZT);
    expect(e.aktualisiert_at).toBe(JETZT.toISOString());
    expect((await leseEintrag("a"))!.aktualisiert_at).toBe(JETZT.toISOString());
  });

  it("überschreibt einen Eintrag mit derselben sende_id", async () => {
    await schreibeEintrag(eintrag("a", { inhalt: "alt" }));
    await schreibeEintrag(eintrag("a", { inhalt: "neu" }));
    const alle = await alleEintraege();
    expect(alle).toHaveLength(1);
    expect(alle[0].inhalt).toBe("neu");
  });

  it("liefert für Unbekanntes undefined", async () => {
    expect(await leseEintrag("gibts-nicht")).toBeUndefined();
  });

  it("löscht einen Eintrag", async () => {
    await schreibeEintrag(eintrag("a"));
    await schreibeEintrag(eintrag("b"));
    await loescheEintrag("a");
    expect((await alleEintraege()).map((e) => e.sende_id)).toEqual(["b"]);
    await expect(loescheEintrag("a")).resolves.toBeUndefined();
  });

  it("sortiert die ältesten zuerst, nach der Aufnahme und nicht nach dem Absenden", async () => {
    await schreibeEintrag(eintrag("spaet", { erfasst_at: "2026-12-17T11:00:00Z", abgesendet_at: "2026-12-17T11:01:00Z" }));
    await schreibeEintrag(eintrag("frueh", { erfasst_at: "2026-12-17T10:00:00Z", abgesendet_at: "2026-12-17T11:30:00Z" }));
    await schreibeEintrag(eintrag("entwurf", { zustand: "entwurf", erfasst_at: "2026-12-17T10:30:00Z" }));
    expect((await alleEintraege()).map((e) => e.sende_id)).toEqual(["frueh", "entwurf", "spaet"]);
  });

  it("vergleicht Zeiten mit Zeitzone richtig", async () => {
    // 11:00+02:00 ist früher als 10:30Z
    await schreibeEintrag(eintrag("a", { erfasst_at: "2026-12-17T10:30:00Z" }));
    await schreibeEintrag(eintrag("b", { erfasst_at: "2026-12-17T11:00:00+02:00" }));
    expect((await alleEintraege()).map((e) => e.sende_id)).toEqual(["b", "a"]);
  });
});

describe("aktualisiereEintrag", () => {
  it("ändert in einer Transaktion und setzt aktualisiert_at", async () => {
    await schreibeEintrag(eintrag("a"));
    const neu = await aktualisiereEintrag("a", (e) => ({ ...e, an: "EA Wasser" }), JETZT);
    expect(neu).toMatchObject({ an: "EA Wasser", aktualisiert_at: JETZT.toISOString() });
    expect((await leseEintrag("a"))!.an).toBe("EA Wasser");
  });

  it("schreibt nichts, wenn der Eintrag fehlt oder nichts geliefert wird", async () => {
    expect(await aktualisiereEintrag("fehlt", (e) => e)).toBeUndefined();
    await schreibeEintrag(eintrag("a", { an: "alt" }));
    expect(await aktualisiereEintrag("a", () => undefined)).toBeUndefined();
    expect((await leseEintrag("a"))!.an).toBe("alt");
  });
});

describe("Entwurf schreiben", () => {
  it("legt einen fehlenden Entwurf an und ersetzt einen vorhandenen", async () => {
    expect(await schreibeEntwurf(eintrag("a", { zustand: "entwurf", an: "alt" }), JETZT)).toBe(true);
    expect(await schreibeEntwurf(eintrag("a", { zustand: "entwurf", an: "neu" }), JETZT)).toBe(true);
    expect(await leseEintrag("a")).toMatchObject({ an: "neu", aktualisiert_at: JETZT.toISOString() });
  });

  it.each(["wartet", "fehler"] as const)("überschreibt nie einen Eintrag im Zustand %s", async (zustand) => {
    await schreibeEintrag(eintrag("a", { zustand, an: "wartend" }));
    expect(await schreibeEntwurf(eintrag("a", { zustand: "entwurf", an: "veralteter Entwurf" }))).toBe(false);
    expect(await leseEintrag("a")).toMatchObject({ zustand, an: "wartend" });
  });

  it("löscht nur Entwürfe", async () => {
    await schreibeEintrag(eintrag("wartend"));
    await schreibeEintrag(eintrag("entwurf", { zustand: "entwurf" }));
    await loescheEntwurf("wartend");
    await loescheEntwurf("entwurf");
    expect((await alleEintraege()).map((e) => e.sende_id)).toEqual(["wartend"]);
  });
});

describe("Entwurf löschen", () => {
  it("Entwurf löschen ohne Eintrag ist kein Fehler", async () => {
    await expect(loescheEntwurf("weg")).resolves.toBeUndefined();
  });
});

describe("Abmeldemarke", () => {
  it("hält nur die Zeit fest und lässt die gespeicherte Anmeldung unberührt", async () => {
    await schreibeSitzung({ name: "Max", funktion: "EA Brand", einsatz: "Brand", einsatz_uid: "u1", funktionen: [] });
    await schreibeAbmeldemarke(JETZT);
    expect(await leseAbmeldemarke()).toEqual({ zeit: JETZT.toISOString() });
    expect(await leseSitzung()).toMatchObject({ name: "Max" });
    await loescheAbmeldemarke();
    expect(await leseAbmeldemarke()).toBeUndefined();
  });

  it("übersteht leereAlles nicht, eine neue Anmeldung löscht sie", async () => {
    await schreibeAbmeldemarke(JETZT);
    await leereAlles();
    expect(await leseAbmeldemarke()).toBeUndefined();
    await schreibeAbmeldemarke(JETZT);
    await schreibeSitzung({ name: "Max", funktion: "EA Brand", einsatz: "Brand", einsatz_uid: "u1", funktionen: [] });
    expect(await leseAbmeldemarke()).toBeUndefined();
  });
});

describe("Sitzung", () => {
  it("speichert genau einen Datensatz", async () => {
    expect(await leseSitzung()).toBeUndefined();
    const daten = { name: "Max", funktion: "EA Brand", einsatz: "Brand", einsatz_uid: "u1", funktionen: ["EA Brand", "ELW"] };
    await schreibeSitzung(daten, JETZT);
    await schreibeSitzung({ ...daten, name: "Erika" }, JETZT);
    expect(await leseSitzung()).toEqual({ ...daten, name: "Erika", aktualisiert_at: JETZT.toISOString() });
  });
});

describe("leereAlles", () => {
  it("löscht Einträge und Sitzung", async () => {
    await schreibeSitzung({ name: "Max", funktion: "EA Brand", einsatz: "Brand", einsatz_uid: "u1", funktionen: [] });
    await schreibeEintrag(eintrag("a"));
    await schreibeEintrag(eintrag("b", { zustand: "entwurf" }));
    await leereAlles();
    expect(await alleEintraege()).toEqual([]);
    expect(await leseSitzung()).toBeUndefined();
  });
});

describe("raeumeAuf", () => {
  it("behält frische Einträge des Einsatzes", async () => {
    await schreibeEintrag(eintrag("a"), vor(47));
    expect(await raeumeAuf("einsatz-1", JETZT)).toEqual({ veraltet: 0, andererEinsatz: 0 });
    expect(await alleEintraege()).toHaveLength(1);
  });

  it("entfernt Einträge nach 48 Stunden ohne Änderung, jeder Zustand", async () => {
    expect(HOECHSTALTER_MS).toBe(48 * 3600_000);
    await schreibeEintrag(eintrag("alt", { zustand: "wartet" }), vor(49));
    await schreibeEintrag(eintrag("alt-entwurf", { zustand: "entwurf" }), vor(100));
    await schreibeEintrag(eintrag("frisch"), vor(1));
    expect(await raeumeAuf("einsatz-1", JETZT)).toEqual({ veraltet: 2, andererEinsatz: 0 });
    expect((await alleEintraege()).map((e) => e.sende_id)).toEqual(["frisch"]);
  });

  it("behält einen Eintrag, der genau 48 Stunden alt ist", async () => {
    await schreibeEintrag(eintrag("a"), vor(48));
    expect(await raeumeAuf("einsatz-1", JETZT)).toEqual({ veraltet: 0, andererEinsatz: 0 });
  });

  it("zählt eine Änderung als Neubeginn der 48 Stunden", async () => {
    await schreibeEintrag(eintrag("a"), vor(60));
    await schreibeEintrag(eintrag("a", { inhalt: "geändert" }), vor(2));
    expect(await raeumeAuf("einsatz-1", JETZT)).toEqual({ veraltet: 0, andererEinsatz: 0 });
  });

  it("entfernt Einträge eines anderen Einsatzes und zählt sie getrennt", async () => {
    await schreibeEintrag(eintrag("fremd", { einsatz_uid: "einsatz-0" }), vor(1));
    await schreibeEintrag(eintrag("fremd-alt", { einsatz_uid: "einsatz-0" }), vor(99));
    await schreibeEintrag(eintrag("alt"), vor(99));
    await schreibeEintrag(eintrag("meiner"), vor(1));
    expect(await raeumeAuf("einsatz-1", JETZT)).toEqual({ veraltet: 1, andererEinsatz: 2 });
    expect((await alleEintraege()).map((e) => e.sende_id)).toEqual(["meiner"]);
  });

  it("lässt Einträge anderer Personen im selben Einsatz stehen", async () => {
    await schreibeEintrag(eintrag("andere", { absender: { name: "Erika", funktion: "EA Wasser" } }), vor(1));
    expect(await raeumeAuf("einsatz-1", JETZT)).toEqual({ veraltet: 0, andererEinsatz: 0 });
    expect(await alleEintraege()).toHaveLength(1);
  });
});

describe("Schema", () => {
  /** Eine Datenbank, wie sie die erste Version der Seite angelegt hat. */
  function legeVersion1An(): Promise<void> {
    return new Promise((resolve, reject) => {
      const anfrage = indexedDB.open(DB_NAME, 1);
      anfrage.onupgradeneeded = () => {
        anfrage.result.createObjectStore("sitzung");
        anfrage.result.createObjectStore("eintraege", { keyPath: "sende_id" });
      };
      anfrage.onsuccess = () => {
        const tx = anfrage.result.transaction("eintraege", "readwrite");
        tx.objectStore("eintraege").put(eintrag("alt", { aktualisiert_at: JETZT.toISOString() }));
        tx.oncomplete = () => {
          anfrage.result.close();
          resolve();
        };
      };
      anfrage.onerror = () => reject(anfrage.error);
    });
  }

  it("öffnet eine vorhandene Datenbank der Version 1 mit ihren Daten", async () => {
    await legeVersion1An();
    expect((await alleEintraege()).map((e) => e.sende_id)).toEqual(["alt"]);
    await schreibeEintrag(eintrag("neu"));
    expect(await alleEintraege()).toHaveLength(2);
  });

  it("legt eine neue Datenbank mit beiden Stores an", async () => {
    await leseSitzung();
    const db = await new Promise<IDBDatabase>((resolve) => {
      const a = indexedDB.open(DB_NAME);
      a.onsuccess = () => resolve(a.result);
    });
    expect([...db.objectStoreNames].sort()).toEqual(["eintraege", "sitzung"]);
    expect(db.version).toBe(1);
    db.close();
  });

  it("führt spätere Schritte nacheinander aus, ohne frühere zu wiederholen", () => {
    const reihenfolge: number[] = [];
    const schritte = [0, 1, 2].map((n) => () => void reihenfolge.push(n));
    aktualisiereSchema(null as never, null as never, 0, schritte);
    expect(reihenfolge).toEqual([0, 1, 2]);
    reihenfolge.length = 0;
    aktualisiereSchema(null as never, null as never, 1, schritte);
    expect(reihenfolge).toEqual([1, 2]);
    reihenfolge.length = 0;
    aktualisiereSchema(null as never, null as never, 3, schritte);
    expect(reihenfolge).toEqual([]);
  });
});

describe("Verbindung", () => {
  it("ein gescheitertes Öffnen (z. B. privater Tab) blockiert spätere Versuche nicht", async () => {
    const fehler = new DOMException("Kein Speicher", "UnknownError");
    vi.spyOn(indexedDB, "open").mockImplementationOnce(() => {
      const anfrage = { error: fehler } as unknown as IDBOpenDBRequest;
      queueMicrotask(() => anfrage.onerror?.(new Event("error")));
      return anfrage;
    });
    await expect(oeffne()).rejects.toBe(fehler);
    await schreibeEintrag(eintrag("a"));
    expect(await leseEintrag("a")).toBeDefined();
  });
});

describe("Persistenz", () => {
  it("fragt nur einmal und ignoriert ein Nein", async () => {
    const persist = vi.fn().mockResolvedValue(false);
    vi.stubGlobal("navigator", { ...navigator, storage: { persist } });
    await bittePersistenz();
    await bittePersistenz();
    expect(persist).toHaveBeenCalledOnce();
    vi.unstubAllGlobals();
  });
});
