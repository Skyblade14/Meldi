import { Blob as NodeBlob } from "node:buffer";
import "fake-indexeddb/auto";
import { IDBFactory } from "fake-indexeddb";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { effectScope } from "vue";
import { ApiError } from "@/shared/api";
import type { Nachricht, NachrichtCreate, TranscribeResult } from "@/shared/types";
import { alleEintraege, type Eintrag, leseEintrag, loescheEintrag, schliesse, schreibeEintrag } from "./puffer";
import {
  brauchtErkennung,
  erkenneAufnahmenImEntwurf,
  hinweisNichtErkannt,
  type Kontext,
  ordneZu,
  platzhalter,
  sendeNachricht,
  type SendeEntwurf,
  setzeTexteEin,
  type Umgebung,
  useWarteschlange,
  verbunden,
  zuordnung,
} from "./useWarteschlange";

const ICH: Kontext = { einsatz_uid: "einsatz-1", name: "Max Muster", funktion: "EA Brand" };
const JETZT = new Date("2026-12-17T12:00:00.000Z");

// happy-dom hat ein eigenes Blob, das structuredClone nicht kopiert. Der Browser speichert echte Blobs.
const blob = (inhalt = "x") => new NodeBlob([inhalt]) as unknown as Blob;

let zaehler = 0;
const eintrag = (e: Partial<Eintrag> = {}): Eintrag => {
  zaehler++;
  const min = String(zaehler).padStart(2, "0");
  return {
    sende_id: `id-${min}`,
    zustand: "wartet",
    einsatz_uid: ICH.einsatz_uid,
    absender: { name: ICH.name, funktion: ICH.funktion },
    an: "Einsatzleitung",
    inhalt: "Feuer im Keller",
    eingabe: {},
    aufnahmen: [],
    fotos: [],
    erfasst_at: `2026-12-17T10:${min}:00.000Z`,
    abgesendet_at: `2026-12-17T11:${min}:00.000Z`,
    aktualisiert_at: "",
    ...e,
  };
};
const aufnahme = (nr: number, e: Partial<Eintrag["aufnahmen"][number]> = {}): Eintrag["aufnahmen"][number] => ({
  nr,
  feld: "inhalt",
  blob: blob(`audio${nr}`),
  spur: "roh",
  ...e,
});

const erkennung = (text: string, id: string | null = text ? `auf-${text}` : null): TranscribeResult => ({
  text,
  rohtext: `roh ${text}`.trim(),
  modell: "fake",
  audio_sekunden: 1,
  verarbeitung_sekunden: 0.1,
  warte_sekunden: 0,
  vorschlaege: [],
  aufnahme_id: id,
});

let lfd = 16;
const antwort = (n: NachrichtCreate) => ({ id: ++lfd, lfd_nr: lfd, inhalt: n.inhalt, an: n.an }) as unknown as Nachricht;

function fakeUmgebung(api: Partial<Umgebung["api"]> = {}) {
  const verbindung = vi.fn();
  const umg: Umgebung = {
    api: {
      transcribe: vi.fn(async () => erkennung("erkannter Text")),
      ladeFotoHoch: vi.fn(async () => ({ foto_id: "foto-neu", breite: 1, hoehe: 1 })),
      sende: vi.fn(async (n: NachrichtCreate) => antwort(n)),
      health: vi.fn(async () => ({ ok: true, stt_bereit: true })),
      ...api,
    },
    jetzt: () => JETZT,
    verbindung,
  };
  return { umg, verbindung, api: umg.api as { [K in keyof Umgebung["api"]]: ReturnType<typeof vi.fn> } };
}

const gesendet = (api: { sende: ReturnType<typeof vi.fn> }) => api.sende.mock.calls.map((c) => c[0] as NachrichtCreate);

beforeEach(() => {
  schliesse();
  globalThis.indexedDB = new IDBFactory();
  verbunden.value = true;
  lfd = 16;
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});


const daten = (e: Partial<SendeEntwurf> = {}): SendeEntwurf => ({
  sende_id: "sende-1",
  an: "Einsatzleitung",
  inhalt: "Lage: Rauch",
  eingabe: {},
  aufnahmen: [],
  fotos: [],
  erfasst_at: "2026-12-17T11:00:00.000Z",
  abgesendet_at: "2026-12-17T11:05:00.000Z",
  ...e,
});

describe("sendeNachricht", () => {
  it("schickt eine einfache Nachricht mit Zeiten, Sende-ID und Eingabeart Text, streng", async () => {
    const { umg, api, verbindung } = fakeUmgebung();
    const r = await sendeNachricht(daten(), umg);
    expect(r).toMatchObject({ art: "gesendet", nachricht: { lfd_nr: 17 } });
    expect(gesendet(api)).toEqual([
      {
        an: "Einsatzleitung",
        inhalt: "Lage: Rauch",
        erfasst_at: "2026-12-17T11:00:00.000Z",
        abgesendet_at: "2026-12-17T11:05:00.000Z",
        uhr_handy: JETZT.toISOString(),
        eingabe: { an: { art: "text" }, inhalt: { art: "text" } },
        anhaenge: [],
        sende_id: "sende-1",
        anhaenge_streng: true,
      },
    ]);
    expect(verbindung).toHaveBeenLastCalledWith(true);
  });

  it("setzt abgesendet_at nie nach uhr_handy (Uhr zurückgestellt)", async () => {
    const { umg, api } = fakeUmgebung();
    await sendeNachricht(daten({ abgesendet_at: "2026-12-17T13:00:00.000Z" }), umg);
    expect(gesendet(api)[0]).toMatchObject({ abgesendet_at: JETZT.toISOString(), uhr_handy: JETZT.toISOString() });
  });

  it("nennt die Anhänge: Aufnahmen für „An“ zuerst, dann nach Nummer, dann die Fotos", async () => {
    const { umg, api } = fakeUmgebung();
    await sendeNachricht(
      daten({
        aufnahmen: [
          aufnahme(2, { text: "b", aufnahme_id: "a2" }),
          aufnahme(1, { text: "a", aufnahme_id: "a1" }),
          aufnahme(3, { feld: "an", text: "c", aufnahme_id: "a3" }),
        ],
        fotos: [{ blob: blob("f"), foto_id: "f1" }],
      }),
      umg,
    );
    expect(gesendet(api)[0].anhaenge).toEqual(["a3", "a1", "a2", "f1"]);
  });

  it("lädt Fotos ohne Upload mit der Sende-ID hoch und gibt die neuen IDs zurück", async () => {
    const { umg, api } = fakeUmgebung();
    const r = await sendeNachricht(daten({ fotos: [{ blob: blob("1"), foto_id: "ok" }, { blob: blob("2"), gps: { lat: 1, lon: 2 } }] }), umg);
    expect(api.ladeFotoHoch).toHaveBeenCalledOnce();
    expect(api.ladeFotoHoch).toHaveBeenCalledWith(expect.objectContaining({ gps: { lat: 1, lon: 2 } }), "sende-1");
    expect(gesendet(api)[0].anhaenge).toEqual(["ok", "foto-neu"]);
    expect(r.fotos.map((f) => f.foto_id)).toEqual(["ok", "foto-neu"]);
  });

  it("lädt eine Aufnahme mit Text, aber ohne ID, neu hoch und behält ihren Text", async () => {
    const { umg, api } = fakeUmgebung({ transcribe: vi.fn(async () => erkennung("anderer Text", "neu-a")) });
    const r = await sendeNachricht(daten({ aufnahmen: [aufnahme(1, { text: "Rauch", eingesetzt: true })] }), umg);
    expect(api.transcribe).toHaveBeenCalledWith(expect.anything(), "inhalt", "roh", "sende-1");
    expect(gesendet(api)[0]).toMatchObject({ inhalt: "Lage: Rauch", anhaenge: ["neu-a"] });
    expect(r.aufnahmen[0]).toMatchObject({ text: "Rauch", aufnahme_id: "neu-a" });
  });

  it("lädt keine Aufnahme ohne Text oder ohne Audio hoch, auch wenn ihr die ID fehlt", async () => {
    const { umg, api } = fakeUmgebung();
    const r = await sendeNachricht(daten({ aufnahmen: [aufnahme(1, { text: "  " }), aufnahme(2, { blob: blob(""), text: "Rauch" })] }), umg);
    expect(api.transcribe).not.toHaveBeenCalled();
    expect(gesendet(api)[0].anhaenge).toEqual([]);
    expect(r.art).toBe("gesendet");
  });

  it("lädt mehrere Aufnahmen ohne ID einzeln hoch, jede mit ihrer neuen ID", async () => {
    const { umg, api } = fakeUmgebung({
      transcribe: vi.fn().mockResolvedValueOnce(erkennung("x", "neu-1")).mockResolvedValueOnce(erkennung("y", "neu-2")),
    });
    const r = await sendeNachricht(daten({ aufnahmen: [aufnahme(1, { text: "Rauch" }), aufnahme(2, { text: "Feuer" })] }), umg);
    expect(gesendet(api)[0].anhaenge).toEqual(["neu-1", "neu-2"]);
    expect(r.aufnahmen.map((a) => [a.text, a.aufnahme_id])).toEqual([
      ["Rauch", "neu-1"],
      ["Feuer", "neu-2"],
    ]);
  });

  it("bricht ab, wenn das Hochladen einer Aufnahme scheitert, und sendet nichts", async () => {
    const { umg, api } = fakeUmgebung({ transcribe: vi.fn().mockRejectedValue(new ApiError(503, "Erkennung aus")) });
    const r = await sendeNachricht(daten({ aufnahmen: [aufnahme(1, { text: "Rauch" })], fotos: [{ blob: blob("f") }] }), umg);
    expect(r).toMatchObject({ art: "abbruch", fehler: { status: 503 }, aufnahmen: [{ text: "Rauch" }] });
    expect(r.aufnahmen[0].aufnahme_id).toBeUndefined();
    expect(api.ladeFotoHoch).not.toHaveBeenCalled();
    expect(api.sende).not.toHaveBeenCalled();
  });

  it("nennt die Aufnahme für „An“ auch dann zuerst, wenn sie die kleinere Nummer hat", async () => {
    const { umg, api } = fakeUmgebung();
    await sendeNachricht(
      daten({ aufnahmen: [aufnahme(1, { feld: "an", text: "ELW", aufnahme_id: "an-1" }), aufnahme(2, { text: "Rauch", aufnahme_id: "in-2" })] }),
      umg,
    );
    expect(gesendet(api)[0].anhaenge).toEqual(["an-1", "in-2"]);
  });

  it("lädt eine leere oder online erkannte Aufnahme ohne Audio nicht hoch", async () => {
    const { umg, api } = fakeUmgebung();
    await sendeNachricht(
      daten({ aufnahmen: [aufnahme(1, { text: "" }), aufnahme(2, { blob: blob(""), text: "Rauch", aufnahme_id: "a2" })] }),
      umg,
    );
    expect(api.transcribe).not.toHaveBeenCalled();
    expect(gesendet(api)[0].anhaenge).toEqual(["a2"]);
  });

  it("bricht bei Status 0 ab und gibt zurück, was schon hochgeladen ist", async () => {
    const { umg, api, verbindung } = fakeUmgebung({
      ladeFotoHoch: vi.fn(async () => {
        throw new ApiError(0, "Keine Verbindung zum ELW");
      }),
      transcribe: vi.fn(async () => erkennung("x", "neu-a")),
    });
    const r = await sendeNachricht(daten({ aufnahmen: [aufnahme(1, { text: "Rauch" })], fotos: [{ blob: blob("f") }] }), umg);
    expect(r).toMatchObject({ art: "abbruch", fehler: { status: 0 }, aufnahmen: [{ aufnahme_id: "neu-a" }], fotos: [{}] });
    expect(r.fotos[0].foto_id).toBeUndefined();
    expect(api.sende).not.toHaveBeenCalled();
    expect(verbindung).toHaveBeenLastCalledWith(false);
  });

  it.each([0, 401, 422, 503])("bricht beim Senden bei Status %i ab und überlässt dem Aufrufer die Entscheidung", async (status) => {
    const { umg, api } = fakeUmgebung({
      sende: vi.fn(async () => {
        throw new ApiError(status, "nein");
      }),
    });
    const r = await sendeNachricht(daten(), umg);
    expect(r).toMatchObject({ art: "abbruch", fehler: { status } });
    expect(api.sende).toHaveBeenCalledOnce();
  });

  it("meldet nach einer Ablehnung des Servers die Verbindung als erreichbar", async () => {
    const { umg, verbindung } = fakeUmgebung({
      sende: vi.fn(async () => {
        throw new ApiError(422, "nein");
      }),
    });
    await sendeNachricht(daten(), umg);
    expect(verbindung).toHaveBeenLastCalledWith(true);
  });

  describe("Anhänge fehlen auf dem ELW (409)", () => {
    const fehlen = (...ids: string[]) => new ApiError(409, "Anhänge nicht auf dem ELW", ids);

    /** Der ELW kennt nur neue Uploads: Alte IDs führen bei `streng` zu 409. */
    function elwOhneAlteUploads(alt: string[], extra: Partial<Umgebung["api"]> = {}) {
      return fakeUmgebung({
        transcribe: vi.fn(async () => erkennung("anderer Text", "neu-a")),
        ladeFotoHoch: vi.fn(async () => ({ foto_id: "neu-f", breite: 1, hoehe: 1 })),
        sende: vi.fn(async (n: NachrichtCreate) => {
          const weg = n.anhaenge.filter((id) => alt.includes(id));
          if (n.anhaenge_streng && weg.length) throw fehlen(...weg);
          return antwort(n);
        }),
        ...extra,
      });
    }

    const mitAlten = () =>
      daten({
        aufnahmen: [aufnahme(1, { text: "Rauch", aufnahme_id: "alt-a", eingesetzt: true })],
        fotos: [{ blob: blob("jpg"), foto_id: "alt-f" }],
      });

    it("lädt Foto und Aufnahme neu hoch, behält den Text und sendet mit den neuen IDs", async () => {
      const { umg, api } = elwOhneAlteUploads(["alt-a", "alt-f"]);
      const r = await sendeNachricht(mitAlten(), umg);
      expect(r.art).toBe("gesendet");
      expect(api.ladeFotoHoch).toHaveBeenCalledOnce();
      expect(api.transcribe).toHaveBeenCalledWith(expect.anything(), "inhalt", "roh", "sende-1");
      const [erster, zweiter] = gesendet(api);
      expect(erster).toMatchObject({ anhaenge: ["alt-a", "alt-f"], anhaenge_streng: true });
      // Der Text bleibt, wie der Melder ihn gesehen hat: nicht der neu erkannte
      expect(zweiter).toMatchObject({ inhalt: "Lage: Rauch", anhaenge: ["neu-a", "neu-f"], anhaenge_streng: true, sende_id: "sende-1" });
      expect(r.aufnahmen[0]).toMatchObject({ text: "Rauch", aufnahme_id: "neu-a" });
      expect(r.fotos[0].foto_id).toBe("neu-f");
    });

    it("erneuert nur, was fehlt", async () => {
      const { umg, api } = elwOhneAlteUploads(["alt-2"]);
      await sendeNachricht(
        daten({
          fotos: [
            { blob: blob("1"), foto_id: "ok-1" },
            { blob: blob("2"), foto_id: "alt-2" },
          ],
        }),
        umg,
      );
      expect(api.ladeFotoHoch).toHaveBeenCalledOnce();
      expect(gesendet(api)[1].anhaenge).toEqual(["ok-1", "neu-f"]);
    });

    it("gibt die neue Aufnahme-ID zurück, auch wenn danach die Verbindung abbricht", async () => {
      const { umg, api } = elwOhneAlteUploads(["alt-a", "alt-f"]);
      api.ladeFotoHoch.mockRejectedValueOnce(new ApiError(0, "weg"));
      const r = await sendeNachricht(mitAlten(), umg);
      expect(r).toMatchObject({ art: "abbruch", fehler: { status: 0 }, aufnahmen: [{ aufnahme_id: "neu-a", text: "Rauch" }] });
      expect(r.fotos[0].foto_id).toBeUndefined();
    });

    it("sendet nach zwei Runden ohne `anhaenge_streng`", async () => {
      const { umg, api } = fakeUmgebung({
        sende: vi.fn(async (n: NachrichtCreate) => {
          if (n.anhaenge_streng) throw fehlen(...n.anhaenge);
          return antwort(n);
        }),
      });
      const r = await sendeNachricht(mitAlten(), umg);
      expect(r.art).toBe("gesendet");
      expect(gesendet(api).map((n) => n.anhaenge_streng)).toEqual([true, true, undefined]);
      expect(api.ladeFotoHoch).toHaveBeenCalledTimes(2);
    });

    it("sendet ohne `anhaenge_streng`, wenn eine fehlende Aufnahme nicht mehr hochgeladen werden kann", async () => {
      // Online erkannt: Das Audio liegt nicht auf dem Handy, nur Text und ID
      const { umg, api } = elwOhneAlteUploads(["alt-a"]);
      const r = await sendeNachricht(
        daten({ aufnahmen: [aufnahme(1, { blob: blob(""), text: "Rauch", aufnahme_id: "alt-a", eingesetzt: true })] }),
        umg,
      );
      expect(r.art).toBe("gesendet");
      expect(api.transcribe).not.toHaveBeenCalled();
      expect(gesendet(api).map((n) => n.anhaenge_streng)).toEqual([true, undefined]);
      expect(gesendet(api)[1].anhaenge).toEqual(["alt-a"]); // der Server meldet `fehlende_anhaenge`
    });

    it("sendet ohne `anhaenge_streng`, wenn der ELW keine fehlenden IDs nennt", async () => {
      const { umg, api } = fakeUmgebung({
        sende: vi.fn(async (n: NachrichtCreate) => {
          if (n.anhaenge_streng) throw new ApiError(409, "Anhänge fehlen");
          return antwort(n);
        }),
      });
      expect((await sendeNachricht(mitAlten(), umg)).art).toBe("gesendet");
      expect(api.sende).toHaveBeenCalledTimes(2);
    });

    it("lädt das Foto mit Bild, Ort und Zeit des Handys neu hoch", async () => {
      const { umg, api } = elwOhneAlteUploads(["alt-f"]);
      const foto = { blob: blob("jpg"), gps: { lat: 50.1, lon: 8.6 }, aufgenommenAt: "2026-12-17T10:59:00.000Z", foto_id: "alt-f" };
      await sendeNachricht(daten({ fotos: [foto] }), umg);
      expect(api.ladeFotoHoch).toHaveBeenCalledWith({ blob: foto.blob, gps: foto.gps, aufgenommenAt: foto.aufgenommenAt }, "sende-1");
    });

    it("erneuert nur die Aufnahme, die fehlt, und behält die übrigen IDs", async () => {
      const { umg, api } = elwOhneAlteUploads(["alt-a"]);
      const r = await sendeNachricht(
        daten({
          aufnahmen: [
            aufnahme(1, { text: "Rauch", aufnahme_id: "ok-a", eingesetzt: true }),
            aufnahme(2, { text: "Feuer", aufnahme_id: "alt-a", eingesetzt: true }),
          ],
        }),
        umg,
      );
      expect(api.transcribe).toHaveBeenCalledOnce();
      expect(api.transcribe).toHaveBeenCalledWith(r.aufnahmen[1].blob, "inhalt", "roh", "sende-1");
      expect(gesendet(api).map((n) => [n.anhaenge, n.anhaenge_streng])).toEqual([
        [["ok-a", "alt-a"], true],
        [["ok-a", "neu-a"], true],
      ]);
    });

    it("sendet ohne `anhaenge_streng`, sobald ein fehlender Anhang nicht erneuert werden kann, und lädt das Foto trotzdem neu hoch", async () => {
      const { umg, api } = elwOhneAlteUploads(["alt-a", "alt-f"]);
      const r = await sendeNachricht(
        daten({
          aufnahmen: [
            aufnahme(1, { blob: blob(""), text: "Rauch", aufnahme_id: "alt-a", eingesetzt: true }),
            aufnahme(2, { text: "Feuer", aufnahme_id: "ok-b", eingesetzt: true }), // mit Audio, aber nicht die fehlende
          ],
          fotos: [{ blob: blob("jpg"), foto_id: "alt-f" }],
        }),
        umg,
      );
      expect(r.art).toBe("gesendet");
      expect(api.transcribe).not.toHaveBeenCalled();
      expect(api.ladeFotoHoch).toHaveBeenCalledOnce();
      // Keine zweite strenge Runde: Die Aufnahme fehlt auch dann noch.
      expect(gesendet(api).map((n) => [n.anhaenge, n.anhaenge_streng])).toEqual([
        [["alt-a", "ok-b", "alt-f"], true],
        [["alt-a", "ok-b", "neu-f"], undefined],
      ]);
    });

    it("gibt auf, wenn der ELW auch ohne `anhaenge_streng` mit 409 antwortet", async () => {
      const { umg, api } = fakeUmgebung({ sende: vi.fn().mockRejectedValue(fehlen("alt-f")) });
      const r = await sendeNachricht(daten({ fotos: [{ blob: blob("jpg"), foto_id: "alt-f" }] }), umg);
      expect(r).toMatchObject({ art: "abbruch", fehler: { status: 409 } });
      expect(gesendet(api).map((n) => n.anhaenge_streng)).toEqual([true, true, undefined]);
    });

    it("verändert die übergebenen Aufnahmen und Fotos nicht", async () => {
      const { umg } = elwOhneAlteUploads(["alt-a", "alt-f"]);
      const d = mitAlten();
      await sendeNachricht(d, umg);
      expect(d.aufnahmen[0].aufnahme_id).toBe("alt-a");
      expect(d.fotos[0].foto_id).toBe("alt-f");
    });
  });
});

describe("brauchtErkennung", () => {
  it("meint Aufnahmen ohne Text und solche, deren Text noch nicht im Feld steht", () => {
    expect(brauchtErkennung([])).toBe(false);
    expect(brauchtErkennung([{}])).toBe(true);
    expect(brauchtErkennung([{ text: "Rauch" }])).toBe(true);
    expect(brauchtErkennung([{ text: "Rauch", eingesetzt: true }])).toBe(false);
  });

  it("zählt leere Texte nicht: Es gibt nichts einzusetzen", () => {
    expect(brauchtErkennung([{ text: "" }, { text: "  ", eingesetzt: false }])).toBe(false);
  });
});

describe("zuordnung", () => {
  const e = (name: string, funktion: string, einsatz_uid = "einsatz-1") => ({ einsatz_uid, absender: { name, funktion } });

  it("unterscheidet gleiche Person, andere Person und anderen Einsatz", () => {
    expect(zuordnung(e("Max Muster", "EA Brand"), ICH)).toBe("gleich");
    expect(zuordnung(e("  Max Muster ", "EA Brand"), ICH)).toBe("gleich");
    expect(zuordnung(e("Max Muster", "EA Wasser"), ICH)).toBe("andere_person");
    expect(zuordnung(e("Erika Muster", "EA Brand"), ICH)).toBe("andere_person");
    expect(zuordnung(e("Max Muster", "EA Brand", "einsatz-2"), ICH)).toBe("anderer_einsatz");
    // der Einsatz entscheidet zuerst
    expect(zuordnung(e("Erika", "ELW", "einsatz-2"), ICH)).toBe("anderer_einsatz");
  });

  it("ignoriert Leerzeichen am Rand auch bei der Funktion, auf beiden Seiten", () => {
    expect(zuordnung(e("Max Muster", " EA Brand  "), ICH)).toBe("gleich");
    expect(zuordnung(e("Max Muster", "EA Brand"), { ...ICH, name: " Max Muster ", funktion: "EA Brand " })).toBe("gleich");
    expect(zuordnung(e("Max Muster", "EA Brand"), { ...ICH, funktion: "Max Muster" })).toBe("andere_person");
  });

  it("teilt eine Liste auf", () => {
    const liste = [eintrag(), eintrag({ einsatz_uid: "x" }), eintrag({ absender: { name: "Erika", funktion: "ELW" } }), eintrag()];
    const teile = ordneZu(liste, ICH);
    expect(teile.gleich).toHaveLength(2);
    expect(teile.anderer_einsatz).toHaveLength(1);
    expect(teile.andere_person).toHaveLength(1);
  });
});

describe("Texte", () => {
  const basis = { an: "ELW", inhalt: "", eingabe: {} };
  const opt = { leereEntfernen: true };

  it("ersetzt jeden Platzhalter nur einmal und ohne Sonderzeichenprobleme", () => {
    const r = setzeTexteEin(
      { ...basis, inhalt: "[Aufnahme 1] und [Aufnahme 10]", aufnahmen: [aufnahme(1, { text: "$& kostet 5" }), aufnahme(10, { text: "zehn" })] },
      opt,
    );
    expect(r.inhalt).toBe("$& kostet 5 und zehn");
    expect(r.eingesetzt).toEqual([1, 10]);
  });

  it("lässt eingesetzte und noch nicht erkannte Aufnahmen in Ruhe", () => {
    const r = setzeTexteEin(
      { ...basis, inhalt: "a [Aufnahme 2]", aufnahmen: [aufnahme(1, { text: "alt", eingesetzt: true }), aufnahme(2)] },
      opt,
    );
    expect(r).toMatchObject({ inhalt: "a [Aufnahme 2]", eingesetzt: [] });
    expect(r.eingabe).toEqual({});
  });

  it("lässt leere Aufnahmen im Entwurf stehen und entfernt sie beim Absenden", () => {
    const e = { ...basis, inhalt: "x [Aufnahme 1] y", aufnahmen: [aufnahme(1, { text: "" })] };
    expect(setzeTexteEin(e, { leereEntfernen: false }).inhalt).toBe("x [Aufnahme 1] y");
    expect(setzeTexteEin(e, opt).inhalt).toBe("x y");
  });

  it("behält Rohtext und Modell früherer Spracheingabe", () => {
    const r = setzeTexteEin(
      {
        ...basis,
        inhalt: "vorher [Aufnahme 1]",
        eingabe: { inhalt: { art: "sprache", rohtext: "vorher roh", modell: "small" } },
        aufnahmen: [aufnahme(1, { text: "dann", rohtext: "dann roh", modell: "base" })],
      },
      { leereEntfernen: false },
    );
    expect(r.eingabe.inhalt).toEqual({ art: "sprache", rohtext: "vorher roh dann roh", modell: "small" });
  });

  it("hängt den Text an, wenn der Melder den Platzhalter gelöscht hat", () => {
    const aufnahmen = [aufnahme(1, { text: "Rauch" })];
    expect(setzeTexteEin({ ...basis, inhalt: "Lage ruhig  ", aufnahmen }, opt)).toMatchObject({ inhalt: "Lage ruhig Rauch", eingesetzt: [1] });
    expect(setzeTexteEin({ ...basis, inhalt: "  ", aufnahmen }, opt)).toMatchObject({ inhalt: "Rauch", eingesetzt: [1] });
    // auch im Entwurf, und eine leere Aufnahme ohne Platzhalter hängt nichts an
    const r = setzeTexteEin({ ...basis, inhalt: "Lage ruhig", aufnahmen: [...aufnahmen, aufnahme(2, { text: " " })] }, { leereEntfernen: false });
    expect(r).toMatchObject({ inhalt: "Lage ruhig Rauch", eingesetzt: [1] });
    expect(setzeTexteEin({ ...basis, inhalt: "Lage ruhig", aufnahmen: [aufnahme(2, { text: " " })] }, opt)).toMatchObject({
      inhalt: "Lage ruhig",
      eingesetzt: [],
      eingabe: {},
    });
  });

  it("setzt mehrere Aufnahmen in ihre Platzhalter ein, in der Reihenfolge der Nummern, und fasst die Rohtexte zusammen", () => {
    const r = setzeTexteEin(
      {
        ...basis,
        inhalt: "[Aufnahme 2], dann [Aufnahme 1]",
        aufnahmen: [
          aufnahme(2, { text: "Feuer", rohtext: "feuer roh", modell: "small" }),
          aufnahme(1, { text: "Rauch", rohtext: " ", modell: "base" }), // ohne Rohtext zählt der Text
        ],
      },
      opt,
    );
    expect(r.inhalt).toBe("Feuer, dann Rauch");
    expect(r.eingesetzt).toEqual([1, 2]);
    expect(r.eingabe).toEqual({ inhalt: { art: "sprache", rohtext: "Rauch feuer roh", modell: "base" } });
  });

  it("nimmt den Rohtext einer getippten Eingabe nicht mit", () => {
    const r = setzeTexteEin(
      { ...basis, inhalt: "getippt [Aufnahme 1]", eingabe: { inhalt: { art: "text" } }, aufnahmen: [aufnahme(1, { text: "Rauch", rohtext: "rauch" })] },
      opt,
    );
    expect(r.eingabe.inhalt).toEqual({ art: "sprache", rohtext: "rauch", modell: undefined });
  });

  it("setzt Aufnahmen für das Feld „An“ dort ein und lässt den Inhalt in Ruhe", () => {
    const r = setzeTexteEin(
      {
        an: "[Aufnahme 1]",
        inhalt: "Lage [Aufnahme 1]",
        eingabe: { inhalt: { art: "text" } },
        aufnahmen: [aufnahme(1, { feld: "an", text: "Einsatzleitung", rohtext: "einsatzleitung", modell: "base" })],
      },
      opt,
    );
    expect(r).toMatchObject({ an: "Einsatzleitung", inhalt: "Lage [Aufnahme 1]", eingesetzt: [1] });
    expect(r.eingabe).toEqual({ inhalt: { art: "text" }, an: { art: "sprache", rohtext: "einsatzleitung", modell: "base" } });
  });

  it("verändert den übergebenen Eintrag nicht", () => {
    const e = { ...basis, inhalt: "[Aufnahme 1]", eingabe: { inhalt: { art: "text" as const } }, aufnahmen: [aufnahme(1, { text: "Rauch" })] };
    setzeTexteEin(e, opt);
    expect(e.inhalt).toBe("[Aufnahme 1]");
    expect(e.eingabe).toEqual({ inhalt: { art: "text" } });
    expect(e.aufnahmen[0].eingesetzt).toBeUndefined();
  });

  it("räumt beim Anhängen Leerzeichen am Rand und doppelte Leerzeichen auf", () => {
    const r = setzeTexteEin({ ...basis, inhalt: "  Lage  ruhig", aufnahmen: [aufnahme(1, { text: "Rauch" })] }, opt);
    expect(r.inhalt).toBe("Lage ruhig Rauch");
  });

  it("räumt Doppelleerzeichen nur in geänderten Feldern auf", () => {
    const r = setzeTexteEin({ an: "E  L  W", inhalt: "a  [Aufnahme 1]  b", eingabe: {}, aufnahmen: [aufnahme(1, { text: "" })] }, opt);
    expect(r).toMatchObject({ an: "E  L  W", inhalt: "a b" });
  });

  it("formuliert Hinweise und Rückmeldungen", () => {
    expect(hinweisNichtErkannt([1])).toBe("Aufnahme 1 nicht erkannt, bitte prüfen");
    expect(hinweisNichtErkannt([1, 3])).toBe("Aufnahmen 1 und 3 nicht erkannt, bitte prüfen");
    expect(hinweisNichtErkannt([1, 2, 3])).toBe("Aufnahmen 1, 2 und 3 nicht erkannt, bitte prüfen");
    expect(platzhalter(4)).toBe("[Aufnahme 4]");
  });
});

describe("Entwurf öffnen", () => {
  it("erkennt die Aufnahmen und ersetzt die Platzhalter, ohne `geprueft: false`", async () => {
    const e = await schreibeEintrag(eintrag({ zustand: "entwurf", inhalt: "Lage: [Aufnahme 1]", aufnahmen: [aufnahme(1)] }));
    const { umg, api } = fakeUmgebung({ transcribe: vi.fn(async () => erkennung("Rauch", "auf-1")) });
    const { eintrag: neu, fehler } = await erkenneAufnahmenImEntwurf(e, umg);
    expect(fehler).toBeUndefined();
    expect(neu).toMatchObject({
      zustand: "entwurf",
      inhalt: "Lage: Rauch",
      aufnahmen: [{ nr: 1, text: "Rauch", aufnahme_id: "auf-1", eingesetzt: true }],
    });
    expect(neu.eingabe.inhalt).toEqual({ art: "sprache", rohtext: "roh Rauch", modell: "fake" });
    expect(await leseEintrag(e.sende_id)).toEqual(neu);
    expect(api.sende).not.toHaveBeenCalled();
  });

  it("erkennt die Aufnahmen mit der Sende-ID des Eintrags, mit Feld und Spur jeder Aufnahme", async () => {
    const e = await schreibeEintrag(
      eintrag({
        zustand: "entwurf",
        an: "[Aufnahme 2]",
        inhalt: "[Aufnahme 1]",
        aufnahmen: [aufnahme(1), aufnahme(2, { feld: "an", spur: "gefiltert" })],
      }),
    );
    const { umg, api } = fakeUmgebung({ transcribe: vi.fn().mockResolvedValueOnce(erkennung("Rauch")).mockResolvedValueOnce(erkennung("ELW")) });
    const { eintrag: neu } = await erkenneAufnahmenImEntwurf(e, umg);
    expect(api.transcribe.mock.calls).toEqual([
      [e.aufnahmen[0].blob, "inhalt", "roh", e.sende_id],
      [e.aufnahmen[1].blob, "an", "gefiltert", e.sende_id],
    ]);
    expect(neu).toMatchObject({ an: "ELW", inhalt: "Rauch" });
    expect(neu.eingabe).toEqual({
      an: { art: "sprache", rohtext: "roh ELW", modell: "fake" },
      inhalt: { art: "sprache", rohtext: "roh Rauch", modell: "fake" },
    });
  });

  it("gibt einen Hinweis, wenn nur eine von zwei Aufnahmen leer blieb, und setzt die andere ein", async () => {
    const e = await schreibeEintrag(
      eintrag({ zustand: "entwurf", inhalt: "[Aufnahme 1] [Aufnahme 2]", aufnahmen: [aufnahme(1), aufnahme(2)] }),
    );
    const { umg } = fakeUmgebung({ transcribe: vi.fn().mockResolvedValueOnce(erkennung("Rauch")).mockResolvedValueOnce(erkennung("  ")) });
    const { eintrag: neu, fehler } = await erkenneAufnahmenImEntwurf(e, umg);
    expect(fehler).toBeUndefined();
    expect(neu).toMatchObject({
      zustand: "entwurf",
      inhalt: "Rauch [Aufnahme 2]",
      hinweis: "Aufnahme 2 nicht erkannt, bitte prüfen",
      aufnahmen: [{ nr: 1, eingesetzt: true }, { nr: 2, text: "  " }],
    });
    expect(neu.aufnahmen[1].eingesetzt).toBeUndefined();
    expect(await leseEintrag(e.sende_id)).toEqual(neu);
  });

  it("nennt im Hinweis alle Aufnahmen, die leer blieben", async () => {
    const e = await schreibeEintrag(
      eintrag({ zustand: "entwurf", inhalt: "[Aufnahme 1] [Aufnahme 2]", aufnahmen: [aufnahme(1), aufnahme(2)] }),
    );
    const { umg } = fakeUmgebung({ transcribe: vi.fn(async () => erkennung("")) });
    const { eintrag: neu } = await erkenneAufnahmenImEntwurf(e, umg);
    expect(neu).toMatchObject({ inhalt: "[Aufnahme 1] [Aufnahme 2]", hinweis: "Aufnahmen 1 und 2 nicht erkannt, bitte prüfen" });
  });

  it("gibt keinen Hinweis und behält einen alten, wenn alles erkannt ist", async () => {
    const e = await schreibeEintrag(
      eintrag({ zustand: "entwurf", inhalt: "[Aufnahme 1]", hinweis: "vom letzten Mal", aufnahmen: [aufnahme(1)] }),
    );
    const { umg } = fakeUmgebung({ transcribe: vi.fn(async () => erkennung("Rauch")) });
    const { eintrag: neu } = await erkenneAufnahmenImEntwurf(e, umg);
    expect(neu).toMatchObject({ inhalt: "Rauch", hinweis: "vom letzten Mal" });
  });

  it("behält bei einem Abbruch, was schon erkannt ist, im Puffer", async () => {
    const e = await schreibeEintrag(
      eintrag({ zustand: "entwurf", inhalt: "[Aufnahme 1] [Aufnahme 2]", aufnahmen: [aufnahme(1), aufnahme(2)] }),
    );
    const { umg } = fakeUmgebung({
      transcribe: vi.fn().mockResolvedValueOnce(erkennung("Rauch", "auf-1")).mockRejectedValueOnce(new ApiError(503, "Erkennung aus")),
    });
    const { eintrag: neu, fehler } = await erkenneAufnahmenImEntwurf(e, umg);
    expect(fehler).toMatchObject({ status: 503 });
    // Der Text steht noch nicht im Feld, aber die Erkennung ist gemerkt und wird beim nächsten Mal nicht wiederholt.
    expect(neu).toMatchObject({ inhalt: "[Aufnahme 1] [Aufnahme 2]", aufnahmen: [{ text: "Rauch", aufnahme_id: "auf-1" }, {}] });
    expect(neu.aufnahmen[1].text).toBeUndefined();
    expect(await leseEintrag(e.sende_id)).toEqual(neu);
  });

  it("hört auf, wenn der Eintrag währenddessen aus dem Puffer verschwindet", async () => {
    const e = await schreibeEintrag(
      eintrag({ zustand: "entwurf", inhalt: "[Aufnahme 1] [Aufnahme 2]", aufnahmen: [aufnahme(1), aufnahme(2)] }),
    );
    const { umg, api } = fakeUmgebung({
      transcribe: vi.fn(async () => {
        await loescheEintrag(e.sende_id); // z. B. in einem anderen Tab gesendet
        return erkennung("Rauch");
      }),
    });
    const { eintrag: neu, fehler } = await erkenneAufnahmenImEntwurf(e, umg);
    expect(fehler).toBeUndefined();
    expect(api.transcribe).toHaveBeenCalledOnce();
    expect(neu).toEqual(e);
    expect(await leseEintrag(e.sende_id)).toBeUndefined();
  });

  it("setzt den Text nicht ein zweites Mal ein, wenn der Melder ihn danach löscht", async () => {
    const e = await schreibeEintrag(eintrag({ zustand: "entwurf", inhalt: "[Aufnahme 1]", aufnahmen: [aufnahme(1)] }));
    const { umg } = fakeUmgebung({ transcribe: vi.fn(async () => erkennung("Rauch")) });
    const { eintrag: geoeffnet } = await erkenneAufnahmenImEntwurf(e, umg);
    const r = setzeTexteEin({ ...geoeffnet, inhalt: "Lage ruhig" }, { leereEntfernen: true });
    expect(r.inhalt).toBe("Lage ruhig");
    expect(r.eingesetzt).toEqual([]);
  });

  it("holt Text nach, den ein Eintrag der Vorversion schon hatte, ohne neue Erkennung", async () => {
    const e = await schreibeEintrag(
      eintrag({ zustand: "entwurf", inhalt: "Lage: [Aufnahme 1]", aufnahmen: [aufnahme(1, { text: "Rauch", aufnahme_id: "a" })] }),
    );
    const { umg, api } = fakeUmgebung();
    const { eintrag: neu } = await erkenneAufnahmenImEntwurf(e, umg);
    expect(api.transcribe).not.toHaveBeenCalled();
    expect(neu).toMatchObject({ inhalt: "Lage: Rauch", aufnahmen: [{ eingesetzt: true }] });
  });

  it("lässt bei leerer Erkennung den Platzhalter stehen und gibt einen Hinweis", async () => {
    const e = await schreibeEintrag(eintrag({ zustand: "entwurf", inhalt: "[Aufnahme 1]", aufnahmen: [aufnahme(1)] }));
    const { umg } = fakeUmgebung({ transcribe: vi.fn(async () => erkennung("")) });
    const { eintrag: neu } = await erkenneAufnahmenImEntwurf(e, umg);
    expect(neu).toMatchObject({ inhalt: "[Aufnahme 1]", hinweis: "Aufnahme 1 nicht erkannt, bitte prüfen" });
  });

  it("erkennt Aufnahmen, die schon einen Text haben, nicht noch einmal", async () => {
    const e = await schreibeEintrag(
      eintrag({ zustand: "entwurf", inhalt: "[Aufnahme 1]", aufnahmen: [aufnahme(1, { text: "schon da", aufnahme_id: "a" })] }),
    );
    const { umg, api } = fakeUmgebung();
    const { eintrag: neu } = await erkenneAufnahmenImEntwurf(e, umg);
    expect(api.transcribe).not.toHaveBeenCalled();
    expect(neu.inhalt).toBe("schon da");
  });

  it("lässt den Entwurf unverändert, wenn keine Verbindung besteht", async () => {
    const e = await schreibeEintrag(eintrag({ zustand: "entwurf", inhalt: "[Aufnahme 1]", aufnahmen: [aufnahme(1)] }));
    const { umg, verbindung } = fakeUmgebung({
      transcribe: vi.fn(async () => {
        throw new ApiError(0, "Keine Verbindung zum ELW");
      }),
    });
    const ergebnis = await erkenneAufnahmenImEntwurf(e, umg);
    expect(ergebnis.fehler).toMatchObject({ status: 0 });
    expect(ergebnis.eintrag.inhalt).toBe("[Aufnahme 1]");
    expect(verbindung).toHaveBeenLastCalledWith(false);
    expect((await leseEintrag(e.sende_id))!.aufnahmen[0].text).toBeUndefined();
  });
});

describe("useWarteschlange", () => {
  const mitUmgebung = (api: Partial<Umgebung["api"]> = {}) => {
    const f = fakeUmgebung(api);
    f.umg.verbindung = (v) => {
      verbunden.value = v;
    };
    return f;
  };

  it("schaltet verbunden aus bei Status 0 und nach der nächsten Antwort wieder ein", async () => {
    const health = vi
      .fn()
      .mockRejectedValueOnce(new ApiError(0, "Zeitüberschreitung, keine Antwort vom ELW"))
      .mockResolvedValue({ ok: true, stt_bereit: true });
    const { umg } = mitUmgebung({ health });
    const w = useWarteschlange(umg);
    expect(await w.pruefeVerbindung()).toBe(false);
    expect(w.verbunden.value).toBe(false);
    expect(await w.pruefeVerbindung()).toBe(true);
    expect(w.verbunden.value).toBe(true);
  });

  it("sendet bei der Rückkehr der Verbindung nichts, auch wenn Einträge im Puffer liegen", async () => {
    await schreibeEintrag(eintrag());
    const health = vi.fn().mockRejectedValueOnce(new ApiError(0, "x")).mockResolvedValue({ ok: true, stt_bereit: true });
    const { umg, api } = mitUmgebung({ health });
    const w = useWarteschlange(umg);
    await w.pruefeVerbindung();
    await w.pruefeVerbindung();
    expect(w.verbunden.value).toBe(true);
    expect(api.sende).not.toHaveBeenCalled();
    expect(api.transcribe).not.toHaveBeenCalled();
    expect(api.ladeFotoHoch).not.toHaveBeenCalled();
    expect(await leseEintrag((await alleEintraege())[0].sende_id)).toMatchObject({ zustand: "wartet" });
  });

  it("hält die Verbindung für erreichbar, wenn der Server mit einem Fehler antwortet", async () => {
    const { umg } = mitUmgebung({ health: vi.fn().mockRejectedValue(new ApiError(502, "Bad Gateway")) });
    verbunden.value = false;
    const w = useWarteschlange(umg);
    await w.pruefeVerbindung();
    expect(w.verbunden.value).toBe(true);
  });

  describe("Auslöser", () => {
    it("prüft beim Start, bei online und offline, beim Sichtbarwerden und alle 15 s, bis `stoppe`", async () => {
      vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
      const { umg, api } = mitUmgebung();
      const w = useWarteschlange(umg);
      const geprueft = async (n: number) => await vi.waitFor(() => expect(api.health).toHaveBeenCalledTimes(n));

      w.starte();
      await geprueft(1); // Start
      await w.pruefeVerbindung(); // wartet auf die laufende Prüfung

      window.dispatchEvent(new Event("online"));
      await geprueft(2);
      await w.pruefeVerbindung();

      window.dispatchEvent(new Event("offline")); // der Browser meldet den Wechsel: gleich nachfragen
      await geprueft(3);
      await w.pruefeVerbindung();

      vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
      document.dispatchEvent(new Event("visibilitychange"));
      vi.spyOn(document, "visibilityState", "get").mockReturnValue("visible");
      document.dispatchEvent(new Event("visibilitychange"));
      await geprueft(4);
      await w.pruefeVerbindung();

      // waitFor lässt die falsche Uhr ein wenig vorgehen, deshalb Abstand zur Grenze
      await vi.advanceTimersByTimeAsync(10_000);
      expect(api.health).toHaveBeenCalledTimes(4);
      await vi.advanceTimersByTimeAsync(5_000);
      await geprueft(5);

      w.stoppe();
      window.dispatchEvent(new Event("online"));
      window.dispatchEvent(new Event("offline"));
      await vi.advanceTimersByTimeAsync(60_000);
      expect(api.health).toHaveBeenCalledTimes(5);
    });

    it("prüft nach einem Ereignis noch einmal, wenn gerade eine ältere Prüfung läuft", async () => {
      vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
      let antworte!: () => void;
      const health = vi
        .fn()
        .mockImplementationOnce(() => new Promise((ok) => (antworte = () => ok({ ok: true, stt_bereit: true }))))
        .mockRejectedValue(new ApiError(0, "weg"));
      const { umg } = mitUmgebung({ health });
      verbunden.value = true;
      const w = useWarteschlange(umg);
      w.starte(); // Prüfung 1 läuft, bis `antworte` aufgerufen wird
      await vi.waitFor(() => expect(health).toHaveBeenCalledTimes(1));
      window.dispatchEvent(new Event("offline")); // wird nicht verschluckt
      antworte();
      await vi.waitFor(() => expect(health).toHaveBeenCalledTimes(2));
      await vi.waitFor(() => expect(verbunden.value).toBe(false));
      w.stoppe();
    });

    it("prüft nicht, wenn die Seite in den Hintergrund geht", async () => {
      vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
      const { umg, api } = mitUmgebung();
      const w = useWarteschlange(umg);
      w.starte();
      await vi.waitFor(() => expect(api.health).toHaveBeenCalledOnce());
      await w.pruefeVerbindung();
      vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
      document.dispatchEvent(new Event("visibilitychange"));
      await vi.advanceTimersByTimeAsync(10_000);
      expect(api.health).toHaveBeenCalledOnce();
      w.stoppe();
    });

    it("reagiert nach `stoppe` auch nicht mehr auf das Sichtbarwerden", async () => {
      vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
      const { umg, api } = mitUmgebung();
      const w = useWarteschlange(umg);
      w.starte();
      await vi.waitFor(() => expect(api.health).toHaveBeenCalledOnce());
      await w.pruefeVerbindung();
      w.stoppe();
      vi.spyOn(document, "visibilityState", "get").mockReturnValue("visible");
      document.dispatchEvent(new Event("visibilitychange"));
      await vi.advanceTimersByTimeAsync(10_000);
      expect(api.health).toHaveBeenCalledOnce();
    });

    it("hinterlässt nach zweimal `starte` und einmal `stoppe` keine Auslöser", async () => {
      vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
      const { umg, api } = mitUmgebung();
      const w = useWarteschlange(umg);
      w.starte();
      w.starte();
      await vi.waitFor(() => expect(api.health).toHaveBeenCalledOnce());
      await w.pruefeVerbindung();
      w.stoppe();
      w.stoppe(); // zweimal schadet nicht
      window.dispatchEvent(new Event("online"));
      await vi.advanceTimersByTimeAsync(60_000);
      expect(api.health).toHaveBeenCalledOnce();
    });

    it("hört auf, wenn die Komponente verschwindet", async () => {
      vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
      const { umg, api } = mitUmgebung();
      const scope = effectScope();
      const w = scope.run(() => useWarteschlange(umg))!;
      w.starte();
      await vi.waitFor(() => expect(api.health).toHaveBeenCalledOnce());
      await w.pruefeVerbindung();
      scope.stop();
      window.dispatchEvent(new Event("online"));
      await vi.advanceTimersByTimeAsync(60_000);
      expect(api.health).toHaveBeenCalledOnce();
    });

    it("startet nur einmal", async () => {
      vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
      const { umg, api } = mitUmgebung();
      const w = useWarteschlange(umg);
      w.starte();
      w.starte();
      await vi.waitFor(() => expect(api.health).toHaveBeenCalled());
      await w.pruefeVerbindung();
      window.dispatchEvent(new Event("online"));
      await vi.waitFor(() => expect(api.health).toHaveBeenCalledTimes(2));
      w.stoppe();
    });
  });
});
