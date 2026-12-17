import { Blob as NodeBlob } from "node:buffer";
import "fake-indexeddb/auto";
import { IDBFactory } from "fake-indexeddb";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "@/shared/api";
import type { Nachricht, NachrichtCreate, TranscribeResult } from "@/shared/types";
import { alleEintraege, type Eintrag, leseEintrag, loescheEintrag, schliesse, schreibeEintrag } from "./puffer";
import {
  erkenneAufnahmenImEntwurf,
  formatiereFehlende,
  formatiereNachgereicht,
  hinweisNichtErkannt,
  HINWEIS_ERKENNUNG_AUS,
  type Kontext,
  ordneZu,
  platzhalter,
  setzeTexteEin,
  type Umgebung,
  useWarteschlange,
  verbunden,
  versendeAlle,
  wirdGesendet,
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
const ids = async () => (await alleEintraege()).map((e) => e.sende_id);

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

describe("Reihenfolge und Löschen", () => {
  it("sendet die ältesten zuerst und löscht, was bestätigt ist", async () => {
    const spaet = eintrag({ abgesendet_at: "2026-12-17T11:50:00.000Z" });
    const frueh = eintrag({ abgesendet_at: "2026-12-17T11:10:00.000Z" });
    const mitte = eintrag({ abgesendet_at: "2026-12-17T11:30:00.000Z" });
    for (const e of [spaet, frueh, mitte]) await schreibeEintrag(e);
    const { umg, api } = fakeUmgebung();

    const ergebnis = await versendeAlle(ICH, umg);

    expect(gesendet(api).map((n) => n.sende_id)).toEqual([frueh.sende_id, mitte.sende_id, spaet.sende_id]);
    expect(ergebnis.gesendet.map((n) => n.lfd_nr)).toEqual([17, 18, 19]);
    expect(ergebnis.abgebrochen).toBeNull();
    expect(await ids()).toEqual([]);
  });

  it("sendet keine Entwürfe und keine abgelehnten Einträge", async () => {
    await schreibeEintrag(eintrag({ zustand: "entwurf" }));
    await schreibeEintrag(eintrag({ zustand: "fehler", fehler: "Nein" }));
    const { umg, api } = fakeUmgebung();
    await versendeAlle(ICH, umg);
    expect(api.sende).not.toHaveBeenCalled();
    expect(await alleEintraege()).toHaveLength(2);
  });

  it("schickt eine einfache Nachricht mit Zeiten, Sende-ID und Eingabeart Text", async () => {
    const e = eintrag({ erfasst_at: "2026-12-17T11:00:00.000Z", abgesendet_at: "2026-12-17T11:05:00.000Z" });
    await schreibeEintrag(e);
    const { umg, api } = fakeUmgebung();
    await versendeAlle(ICH, umg);
    expect(gesendet(api)[0]).toEqual({
      an: "Einsatzleitung",
      inhalt: "Feuer im Keller",
      erfasst_at: "2026-12-17T11:00:00.000Z",
      abgesendet_at: "2026-12-17T11:05:00.000Z",
      uhr_handy: JETZT.toISOString(),
      eingabe: { an: { art: "text" }, inhalt: { art: "text" } },
      anhaenge: [],
      sende_id: e.sende_id,
      anhaenge_streng: true,
    });
  });

  it("setzt abgesendet_at nie nach uhr_handy (Uhr zurückgestellt)", async () => {
    await schreibeEintrag(eintrag({ abgesendet_at: "2026-12-17T13:00:00.000Z" }));
    const { umg, api } = fakeUmgebung();
    await versendeAlle(ICH, umg);
    expect(gesendet(api)[0]).toMatchObject({ abgesendet_at: JETZT.toISOString(), uhr_handy: JETZT.toISOString() });
  });

  it("nimmt abgesendet_at aus dem Eintrag, nicht die Zeit des Nachreichens", async () => {
    await schreibeEintrag(eintrag({ abgesendet_at: "2026-12-17T08:00:00.000Z" }));
    const { umg, api } = fakeUmgebung();
    await versendeAlle(ICH, umg);
    expect(gesendet(api)[0]).toMatchObject({ abgesendet_at: "2026-12-17T08:00:00.000Z", uhr_handy: JETZT.toISOString() });
  });
});

describe("Verbindung und Fehler", () => {
  it("bricht bei Status 0 ab, behält alles und versucht die übrigen nicht", async () => {
    await schreibeEintrag(eintrag());
    await schreibeEintrag(eintrag());
    const { umg, api, verbindung } = fakeUmgebung({
      sende: vi.fn(async () => {
        throw new ApiError(0, "Keine Verbindung zum ELW");
      }),
    });
    const ergebnis = await versendeAlle(ICH, umg);
    expect(ergebnis).toMatchObject({ abgebrochen: "keine_verbindung", gesendet: [] });
    expect(api.sende).toHaveBeenCalledOnce();
    expect(verbindung).toHaveBeenLastCalledWith(false);
    expect((await alleEintraege()).map((e) => e.zustand)).toEqual(["wartet", "wartet"]);
  });

  it("meldet die Verbindung nach einer Antwort als erreichbar", async () => {
    await schreibeEintrag(eintrag());
    const { umg, verbindung } = fakeUmgebung();
    await versendeAlle(ICH, umg);
    expect(verbindung).toHaveBeenLastCalledWith(true);
  });

  it("setzt bei 4xx den Zustand fehler mit der Meldung des Servers und macht mit dem nächsten weiter", async () => {
    const schlecht = eintrag();
    const gut = eintrag();
    await schreibeEintrag(schlecht);
    await schreibeEintrag(gut);
    const sende = vi.fn(async (n: NachrichtCreate) => {
      if (n.sende_id === schlecht.sende_id) throw new ApiError(422, "Einsatz beendet");
      return antwort(n);
    });
    const { umg } = fakeUmgebung({ sende });
    const ergebnis = await versendeAlle(ICH, umg);

    expect(ergebnis).toMatchObject({ abgelehnt: 1, abgebrochen: null });
    expect(ergebnis.gesendet).toHaveLength(1);
    expect(await leseEintrag(schlecht.sende_id)).toMatchObject({ zustand: "fehler", fehler: "Einsatz beendet" });
    expect(await leseEintrag(gut.sende_id)).toBeUndefined();

    // nicht wiederholt
    await versendeAlle(ICH, umg);
    expect(sende).toHaveBeenCalledTimes(2);
  });

  it("bricht bei 401 ab und lässt alles unverändert", async () => {
    await schreibeEintrag(eintrag());
    await schreibeEintrag(eintrag());
    const { umg, api } = fakeUmgebung({
      sende: vi.fn(async () => {
        throw new ApiError(401, "Nicht angemeldet");
      }),
    });
    const ergebnis = await versendeAlle(ICH, umg);
    expect(ergebnis.abgebrochen).toBe("abgemeldet");
    expect(api.sende).toHaveBeenCalledOnce();
    expect((await alleEintraege()).map((e) => e.zustand)).toEqual(["wartet", "wartet"]);
  });

  it("lässt bei Serverfehler 5xx den Eintrag wartend und macht mit dem nächsten weiter", async () => {
    const kaputt = eintrag();
    const gut = eintrag();
    await schreibeEintrag(kaputt);
    await schreibeEintrag(gut);
    const sende = vi.fn(async (n: NachrichtCreate) => {
      if (n.sende_id === kaputt.sende_id) throw new ApiError(503, "NAS weg");
      return antwort(n);
    });
    const { umg } = fakeUmgebung({ sende });
    const ergebnis = await versendeAlle(ICH, umg);
    expect(ergebnis).toMatchObject({ offen: 1, abgebrochen: null });
    expect(await leseEintrag(kaputt.sende_id)).toMatchObject({ zustand: "wartet" });
    expect(await leseEintrag(gut.sende_id)).toBeUndefined();
  });

  it("setzt bei abgelehnter Erkennung (4xx) den Eintrag auf fehler", async () => {
    const e = eintrag({ inhalt: "[Aufnahme 1]", aufnahmen: [aufnahme(1)] });
    await schreibeEintrag(e);
    const { umg, api } = fakeUmgebung({
      transcribe: vi.fn(async () => {
        throw new ApiError(400, "Audioformat nicht lesbar");
      }),
    });
    await versendeAlle(ICH, umg);
    expect(await leseEintrag(e.sende_id)).toMatchObject({ zustand: "fehler", fehler: "Audioformat nicht lesbar" });
    expect(api.sende).not.toHaveBeenCalled();
  });
});

describe("Fortsetzen ohne erneuten Upload", () => {
  it("merkt sich Erkennung und Foto, wenn das Senden an der Verbindung scheitert", async () => {
    const e = eintrag({
      inhalt: "Lage: [Aufnahme 1]",
      aufnahmen: [aufnahme(1)],
      fotos: [{ blob: blob("jpg1") }, { blob: blob("jpg2") }],
    });
    await schreibeEintrag(e);
    let versuch = 0;
    const { umg, api } = fakeUmgebung({
      transcribe: vi.fn(async () => erkennung("Rauch aus dem Fenster", "auf-1")),
      ladeFotoHoch: vi.fn(async () => ({ foto_id: `foto-${++versuch}`, breite: 1, hoehe: 1 })),
      sende: vi
        .fn()
        .mockRejectedValueOnce(new ApiError(0, "Keine Verbindung zum ELW"))
        .mockImplementation(async (n: NachrichtCreate) => antwort(n)),
    });

    expect((await versendeAlle(ICH, umg)).abgebrochen).toBe("keine_verbindung");
    expect(await leseEintrag(e.sende_id)).toMatchObject({
      aufnahmen: [{ nr: 1, text: "Rauch aus dem Fenster", aufnahme_id: "auf-1" }],
      fotos: [{ foto_id: "foto-1" }, { foto_id: "foto-2" }],
    });

    const ergebnis = await versendeAlle(ICH, umg);
    expect(ergebnis.gesendet).toHaveLength(1);
    expect(api.transcribe).toHaveBeenCalledOnce();
    expect(api.ladeFotoHoch).toHaveBeenCalledTimes(2);
    const [erster, zweiter] = gesendet(api);
    expect(zweiter).toEqual(erster); // gleiche IDs, gleicher Inhalt, gleiche sende_id
    expect(zweiter).toMatchObject({ sende_id: e.sende_id, anhaenge: ["auf-1", "foto-1", "foto-2"] });
  });

  it("lädt nach einem Abbruch mitten im Foto-Upload nur die fehlenden Fotos hoch", async () => {
    const e = eintrag({ fotos: [{ blob: blob("1") }, { blob: blob("2") }, { blob: blob("3") }] });
    await schreibeEintrag(e);
    let n = 0;
    const { umg, api } = fakeUmgebung({
      ladeFotoHoch: vi.fn(async () => {
        n++;
        if (n === 2) throw new ApiError(0, "Zeitüberschreitung, keine Antwort vom ELW");
        return { foto_id: `foto-${n}`, breite: 1, hoehe: 1 };
      }),
    });
    expect((await versendeAlle(ICH, umg)).abgebrochen).toBe("keine_verbindung");
    expect(api.sende).not.toHaveBeenCalled();
    await versendeAlle(ICH, umg);
    // 1 ok und gemerkt, 2 scheitert, im zweiten Lauf nur noch 2 und 3, nicht wieder 1
    expect(api.ladeFotoHoch).toHaveBeenCalledTimes(4);
    expect(gesendet(api)[0].anhaenge).toEqual(["foto-1", "foto-3", "foto-4"]);
  });

  it("gibt den Eintrag frei, wenn der Melder ihn währenddessen löscht", async () => {
    const e = eintrag({ aufnahmen: [aufnahme(1)], inhalt: "[Aufnahme 1]" });
    await schreibeEintrag(e);
    const { umg, api } = fakeUmgebung({
      transcribe: vi.fn(async () => {
        await loescheEintrag(e.sende_id);
        return erkennung("Text");
      }),
    });
    const ergebnis = await versendeAlle(ICH, umg);
    expect(ergebnis).toMatchObject({ offen: 1, gesendet: [] });
    expect(api.sende).not.toHaveBeenCalled();
    expect(await ids()).toEqual([]);
  });

  it("überschreibt nicht, was der Melder währenddessen am Eintrag geändert hat", async () => {
    const e = eintrag({ aufnahmen: [aufnahme(1)], inhalt: "[Aufnahme 1]" });
    await schreibeEintrag(e);
    const { umg, api } = fakeUmgebung({
      transcribe: vi.fn(async () => {
        await schreibeEintrag({ ...e, zustand: "entwurf", inhalt: "[Aufnahme 1] und mehr" });
        return erkennung("Text");
      }),
    });
    await versendeAlle(ICH, umg);
    expect(api.sende).not.toHaveBeenCalled();
    expect(await leseEintrag(e.sende_id)).toMatchObject({ zustand: "entwurf", inhalt: "[Aufnahme 1] und mehr" });
  });
});

describe("Aufnahmen", () => {
  it("ersetzt den Platzhalter und markiert den Text als ungeprüft", async () => {
    await schreibeEintrag(eintrag({ inhalt: "Lage: [Aufnahme 1] bitte kommen", aufnahmen: [aufnahme(1)] }));
    const { umg, api } = fakeUmgebung({
      transcribe: vi.fn(async () => ({ ...erkennung("Rauch im Keller", "auf-1"), rohtext: "rauch im keller", modell: "small" })),
    });
    await versendeAlle(ICH, umg);
    expect(api.transcribe).toHaveBeenCalledWith(expect.anything(), "inhalt", "roh", expect.any(String));
    expect(gesendet(api)[0]).toMatchObject({
      inhalt: "Lage: Rauch im Keller bitte kommen",
      eingabe: {
        an: { art: "text" },
        inhalt: { art: "sprache", rohtext: "rauch im keller", modell: "small", geprueft: false },
      },
      anhaenge: ["auf-1"],
    });
  });

  it("hängt den Text an, wenn der Melder den Platzhalter gelöscht hat", async () => {
    await schreibeEintrag(eintrag({ inhalt: "Lage unklar", aufnahmen: [aufnahme(1)] }));
    const { umg, api } = fakeUmgebung({ transcribe: vi.fn(async () => erkennung("Rauch")) });
    await versendeAlle(ICH, umg);
    expect(gesendet(api)[0].inhalt).toBe("Lage unklar Rauch");
  });

  it("setzt mehrere Aufnahmen in ihre Platzhalter und fasst den Rohtext zusammen", async () => {
    await schreibeEintrag(
      eintrag({ inhalt: "[Aufnahme 2] / [Aufnahme 1]", aufnahmen: [aufnahme(1), aufnahme(2)] }),
    );
    const texte = ["eins", "zwei"];
    const { umg, api } = fakeUmgebung({ transcribe: vi.fn(async () => erkennung(texte.shift()!)) });
    await versendeAlle(ICH, umg);
    expect(gesendet(api)[0]).toMatchObject({
      inhalt: "zwei / eins",
      eingabe: { inhalt: { rohtext: "roh eins roh zwei", geprueft: false } },
      anhaenge: ["auf-eins", "auf-zwei"],
    });
  });

  it("erkennt auch Aufnahmen für das Feld An und setzt dort ein", async () => {
    await schreibeEintrag(eintrag({ an: "[Aufnahme 1]", aufnahmen: [aufnahme(1, { feld: "an" })] }));
    const { umg, api } = fakeUmgebung({ transcribe: vi.fn(async () => erkennung("EA Wasser")) });
    await versendeAlle(ICH, umg);
    expect(api.transcribe).toHaveBeenCalledWith(expect.anything(), "an", "roh", expect.any(String));
    expect(gesendet(api)[0]).toMatchObject({ an: "EA Wasser", eingabe: { an: { art: "sprache", geprueft: false }, inhalt: { art: "text" } } });
  });

  it("macht den Eintrag zum Entwurf, wenn nichts erkannt wurde, und sendet ihn nicht", async () => {
    const e = eintrag({ inhalt: "[Aufnahme 1]", aufnahmen: [aufnahme(1)], fotos: [{ blob: blob() }] });
    await schreibeEintrag(e);
    const { umg, api } = fakeUmgebung({ transcribe: vi.fn(async () => erkennung("")) });
    const ergebnis = await versendeAlle(ICH, umg);
    expect(ergebnis).toMatchObject({ entwuerfe: 1, gesendet: [] });
    expect(api.sende).not.toHaveBeenCalled();
    expect(api.ladeFotoHoch).not.toHaveBeenCalled();
    expect(await leseEintrag(e.sende_id)).toMatchObject({
      zustand: "entwurf",
      hinweis: "Aufnahme 1 nicht erkannt, bitte prüfen",
      inhalt: "[Aufnahme 1]",
      aufnahmen: [{ nr: 1, text: "" }],
    });
  });

  it("macht den Eintrag auch dann zum Entwurf, wenn nur eine von zwei Aufnahmen leer blieb", async () => {
    const e = eintrag({ inhalt: "[Aufnahme 1] [Aufnahme 2]", aufnahmen: [aufnahme(1), aufnahme(2)] });
    await schreibeEintrag(e);
    const antworten = [erkennung("Text"), erkennung("")];
    const { umg } = fakeUmgebung({ transcribe: vi.fn(async () => antworten.shift()!) });
    await versendeAlle(ICH, umg);
    expect(await leseEintrag(e.sende_id)).toMatchObject({ zustand: "entwurf", hinweis: "Aufnahme 2 nicht erkannt, bitte prüfen" });
  });

  it("ein Eintrag mit leerem Rest nach dem Entfernen des Platzhalters wird Entwurf, nicht gesendet", async () => {
    // Der Melder hat den Entwurf zurück auf „wartet“ gesetzt, obwohl die Erkennung nichts ergab.
    const e = eintrag({ inhalt: "[Aufnahme 1]", aufnahmen: [aufnahme(1, { text: "" })] });
    await schreibeEintrag(e);
    const { umg, api } = fakeUmgebung();
    await versendeAlle(ICH, umg);
    expect(api.sende).not.toHaveBeenCalled();
    expect(await leseEintrag(e.sende_id)).toMatchObject({ zustand: "entwurf", hinweis: "Aufnahme 1 nicht erkannt, bitte prüfen" });
  });

  it("sendet eine leere Aufnahme neben getipptem Text ohne Platzhalter", async () => {
    await schreibeEintrag(eintrag({ inhalt: "Getippt [Aufnahme 1]", aufnahmen: [aufnahme(1, { text: "" })] }));
    const { umg, api } = fakeUmgebung();
    await versendeAlle(ICH, umg);
    expect(gesendet(api)[0]).toMatchObject({ inhalt: "Getippt", eingabe: { inhalt: { art: "text" } } });
  });
});

describe("Uploads gehören zum Formular", () => {
  it("schickt die Sende-ID bei Erkennung und Foto mit", async () => {
    const e = eintrag({ inhalt: "[Aufnahme 1]", aufnahmen: [aufnahme(1)], fotos: [{ blob: blob("jpg") }] });
    await schreibeEintrag(e);
    const { umg, api } = fakeUmgebung();
    await versendeAlle(ICH, umg);
    expect(api.transcribe).toHaveBeenCalledWith(expect.anything(), "inhalt", "roh", e.sende_id);
    expect(api.ladeFotoHoch).toHaveBeenCalledWith(expect.objectContaining({ blob: expect.anything() }), e.sende_id);
  });

  it("erkennt die Aufnahmen eines geöffneten Entwurfs mit der Sende-ID des Eintrags", async () => {
    const e = await schreibeEintrag(eintrag({ zustand: "entwurf", inhalt: "[Aufnahme 1]", aufnahmen: [aufnahme(1)] }));
    const { umg, api } = fakeUmgebung();
    await erkenneAufnahmenImEntwurf(e, umg);
    expect(api.transcribe).toHaveBeenCalledWith(expect.anything(), "inhalt", "roh", e.sende_id);
  });
});

describe("Anhänge fehlen auf dem ELW (409)", () => {
  const fehlen = (...ids: string[]) => new ApiError(409, "Anhänge nicht auf dem ELW", ids);

  /** Der ELW kennt nur Uploads, die er nach `kennt` bekommen hat: Alte IDs führen bei `streng` zu 409. */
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
    eintrag({
      inhalt: "Lage: Rauch",
      aufnahmen: [aufnahme(1, { text: "Rauch", aufnahme_id: "alt-a", eingesetzt: true })],
      fotos: [{ blob: blob("jpg"), foto_id: "alt-f" }],
    });

  it("lädt Foto und Aufnahme neu hoch, behält den Text und sendet mit den neuen IDs", async () => {
    const e = mitAlten();
    await schreibeEintrag(e);
    const { umg, api } = elwOhneAlteUploads(["alt-a", "alt-f"]);

    const ergebnis = await versendeAlle(ICH, umg);

    expect(ergebnis.gesendet).toHaveLength(1);
    expect(api.ladeFotoHoch).toHaveBeenCalledOnce();
    expect(api.transcribe).toHaveBeenCalledWith(expect.anything(), "inhalt", "roh", e.sende_id);
    const [erster, zweiter] = gesendet(api);
    expect(erster).toMatchObject({ anhaenge: ["alt-a", "alt-f"], anhaenge_streng: true });
    // Der Text bleibt, wie der Melder ihn gesehen hat: nicht der neu erkannte, kein zweites Mal eingesetzt
    expect(zweiter).toMatchObject({ inhalt: "Lage: Rauch", anhaenge: ["neu-a", "neu-f"], anhaenge_streng: true, sende_id: e.sende_id });
    expect(zweiter.eingabe.inhalt).toEqual({ art: "text" });
    expect(await ids()).toEqual([]);
  });

  it("erneuert nur, was fehlt", async () => {
    const e = eintrag({
      fotos: [
        { blob: blob("1"), foto_id: "ok-1" },
        { blob: blob("2"), foto_id: "alt-2" },
      ],
    });
    await schreibeEintrag(e);
    const { umg, api } = elwOhneAlteUploads(["alt-2"]);
    await versendeAlle(ICH, umg);
    expect(api.ladeFotoHoch).toHaveBeenCalledOnce();
    expect(gesendet(api)[1].anhaenge).toEqual(["ok-1", "neu-f"]);
  });

  it("merkt sich die neue Aufnahme-ID, auch wenn danach die Verbindung abbricht", async () => {
    const e = mitAlten();
    await schreibeEintrag(e);
    const { umg, api } = elwOhneAlteUploads(["alt-a", "alt-f"]);
    api.ladeFotoHoch.mockRejectedValueOnce(new ApiError(0, "weg"));
    expect((await versendeAlle(ICH, umg)).abgebrochen).toBe("keine_verbindung");
    expect(await leseEintrag(e.sende_id)).toMatchObject({
      zustand: "wartet",
      aufnahmen: [{ aufnahme_id: "neu-a", text: "Rauch" }],
      fotos: [{ foto_id: undefined }],
    });
    // Der nächste Lauf lädt nur noch das Foto hoch
    api.transcribe.mockClear();
    await versendeAlle(ICH, umg);
    expect(api.transcribe).not.toHaveBeenCalled();
    expect(gesendet(api).at(-1)).toMatchObject({ anhaenge: ["neu-a", "neu-f"] });
  });

  it("sendet nach zwei Runden ohne `anhaenge_streng`", async () => {
    await schreibeEintrag(mitAlten());
    const { umg, api } = fakeUmgebung({
      sende: vi.fn(async (n: NachrichtCreate) => {
        if (n.anhaenge_streng) throw fehlen(...n.anhaenge);
        return antwort(n);
      }),
    });
    const ergebnis = await versendeAlle(ICH, umg);
    expect(ergebnis.gesendet).toHaveLength(1);
    expect(gesendet(api).map((n) => n.anhaenge_streng)).toEqual([true, true, undefined]);
    expect(api.ladeFotoHoch).toHaveBeenCalledTimes(2);
    expect(await ids()).toEqual([]);
  });

  it("sendet ohne `anhaenge_streng`, wenn eine fehlende Aufnahme nicht mehr hochgeladen werden kann", async () => {
    // Online erkannt: Das Audio liegt nicht auf dem Handy, nur Text und ID
    const e = eintrag({ aufnahmen: [aufnahme(1, { blob: blob(""), text: "Rauch", aufnahme_id: "alt-a", eingesetzt: true })] });
    await schreibeEintrag(e);
    const { umg, api } = elwOhneAlteUploads(["alt-a"]);
    const ergebnis = await versendeAlle(ICH, umg);
    expect(ergebnis.gesendet).toHaveLength(1);
    expect(api.transcribe).not.toHaveBeenCalled();
    expect(gesendet(api).map((n) => n.anhaenge_streng)).toEqual([true, undefined]);
    expect(gesendet(api)[1].anhaenge).toEqual(["alt-a"]); // der Server meldet `fehlende_anhaenge`
  });

  it("sendet ohne `anhaenge_streng`, wenn der ELW keine fehlenden IDs nennt", async () => {
    await schreibeEintrag(mitAlten());
    const { umg, api } = fakeUmgebung({
      sende: vi.fn(async (n: NachrichtCreate) => {
        if (n.anhaenge_streng) throw new ApiError(409, "Anhänge fehlen");
        return antwort(n);
      }),
    });
    expect((await versendeAlle(ICH, umg)).gesendet).toHaveLength(1);
    expect(api.sende).toHaveBeenCalledTimes(2);
  });

  it("lässt den Eintrag unverändert, wenn der Melder ihn währenddessen geöffnet hat", async () => {
    const e = mitAlten();
    await schreibeEintrag(e);
    const { umg } = fakeUmgebung({
      sende: vi.fn(async () => {
        await schreibeEintrag({ ...e, zustand: "entwurf", inhalt: "Lage: Rauch, geändert" });
        throw fehlen("alt-a", "alt-f");
      }),
    });
    const ergebnis = await versendeAlle(ICH, umg);
    expect(ergebnis).toMatchObject({ offen: 1, gesendet: [] });
    expect(await leseEintrag(e.sende_id)).toMatchObject({ zustand: "entwurf", fotos: [{ foto_id: "alt-f" }] });
  });
});

describe("Eintrag wird gerade gesendet", () => {
  it("meldet die Sende-ID des laufenden Eintrags und danach null", async () => {
    const a = eintrag();
    const b = eintrag();
    await schreibeEintrag(a);
    await schreibeEintrag(b);
    const aktuell = vi.fn();
    let waehrend: (string | null)[] = [];
    const { umg } = fakeUmgebung({
      sende: vi.fn(async (n: NachrichtCreate) => {
        waehrend.push(wirdGesendet.value);
        return antwort(n);
      }),
    });
    umg.aktuell = aktuell;
    const w = useWarteschlange(() => ICH, { umgebung: umg });
    await w.versende();
    expect(waehrend).toEqual([a.sende_id, b.sende_id]);
    expect(aktuell.mock.calls.map((c) => c[0])).toEqual([a.sende_id, null, b.sende_id, null]);
    expect(wirdGesendet.value).toBeNull();
    waehrend = [];
  });

  it("gibt die Sende-ID auch nach einem Abbruch wieder frei", async () => {
    await schreibeEintrag(eintrag());
    const { umg } = fakeUmgebung({
      sende: vi.fn(async () => {
        throw new ApiError(0, "weg");
      }),
    });
    await useWarteschlange(() => ICH, { umgebung: umg }).versende();
    expect(wirdGesendet.value).toBeNull();
  });

  it("löscht nach dem Senden nur, was noch wartet: ein inzwischen geöffneter Eintrag bleibt mit Hinweis", async () => {
    const e = eintrag();
    await schreibeEintrag(e);
    const { umg } = fakeUmgebung({
      sende: vi.fn(async (n: NachrichtCreate) => {
        await schreibeEintrag({ ...e, zustand: "entwurf", inhalt: "Der Melder ändert" });
        return antwort(n);
      }),
    });
    const ergebnis = await versendeAlle(ICH, umg);
    expect(ergebnis.gesendet).toHaveLength(1); // beim ELW ist die Nachricht angekommen
    expect(await leseEintrag(e.sende_id)).toMatchObject({
      zustand: "entwurf",
      inhalt: "Der Melder ändert",
      hinweis: expect.stringContaining("Nr. 17"),
    });
  });

  it("löscht auch, wenn der Eintrag währenddessen gelöscht wurde, ohne Fehler", async () => {
    const e = eintrag();
    await schreibeEintrag(e);
    const { umg } = fakeUmgebung({
      sende: vi.fn(async (n: NachrichtCreate) => {
        await loescheEintrag(e.sende_id);
        return antwort(n);
      }),
    });
    expect((await versendeAlle(ICH, umg)).gesendet).toHaveLength(1);
    expect(await ids()).toEqual([]);
  });
});

describe("Spracherkennung im ELW nicht verfügbar (5xx)", () => {
  const ausgefallen = () =>
    vi.fn(async () => {
      throw new ApiError(503, "Spracherkennung nicht verfügbar");
    });

  it("setzt einen sichtbaren Hinweis, der Eintrag bleibt wartend", async () => {
    const e = eintrag({ inhalt: "[Aufnahme 1]", aufnahmen: [aufnahme(1)] });
    await schreibeEintrag(e);
    const { umg, api } = fakeUmgebung({ transcribe: ausgefallen() });
    const ergebnis = await versendeAlle(ICH, umg);
    expect(ergebnis).toMatchObject({ offen: 1, entwuerfe: 0, abgelehnt: 0 });
    expect(api.sende).not.toHaveBeenCalled();
    expect(await leseEintrag(e.sende_id)).toMatchObject({ zustand: "wartet", hinweis: HINWEIS_ERKENNUNG_AUS });
    expect(HINWEIS_ERKENNUNG_AUS).toBe("Spracherkennung im ELW nicht verfügbar, wird erneut versucht");
  });

  it("schreibt den Hinweis nur, wenn er sich ändert (sonst verlängert jeder Lauf die 48 Stunden)", async () => {
    const e = eintrag({ inhalt: "[Aufnahme 1]", aufnahmen: [aufnahme(1)] });
    await schreibeEintrag(e);
    const { umg } = fakeUmgebung({ transcribe: ausgefallen() });
    await versendeAlle(ICH, umg);
    const erster = (await leseEintrag(e.sende_id))!.aktualisiert_at;
    await new Promise((r) => setTimeout(r, 5));
    await versendeAlle(ICH, umg);
    expect((await leseEintrag(e.sende_id))!.aktualisiert_at).toBe(erster);
  });

  it("meldet nur einen neuen Hinweis an die Oberfläche, damit die Liste ihn zeigt", async () => {
    await schreibeEintrag(eintrag({ inhalt: "[Aufnahme 1]", aufnahmen: [aufnahme(1)] }));
    const nachVersand = vi.fn();
    const { umg } = fakeUmgebung({ transcribe: ausgefallen() });
    const w = useWarteschlange(() => ICH, { umgebung: umg, nachVersand });
    await w.versende();
    expect(nachVersand).toHaveBeenCalledOnce();
    expect(nachVersand.mock.calls[0][0]).toMatchObject({ offen: 1, hinweisNeu: 1, gesendet: [] });
    await w.versende();
    expect(nachVersand).toHaveBeenCalledOnce(); // gleicher Hinweis: nichts Neues
  });

  it("nimmt den Hinweis zurück, sobald die Erkennung wieder antwortet", async () => {
    const e = eintrag({ inhalt: "[Aufnahme 1]", aufnahmen: [aufnahme(1)] });
    await schreibeEintrag(e);
    const { umg, api } = fakeUmgebung({ transcribe: ausgefallen() });
    await versendeAlle(ICH, umg);
    api.transcribe.mockResolvedValue(erkennung("Rauch"));
    api.sende.mockRejectedValueOnce(new ApiError(0, "weg"));
    await versendeAlle(ICH, umg);
    expect((await leseEintrag(e.sende_id))!.hinweis).toBeUndefined();
  });

  it("macht mit den übrigen Einträgen weiter", async () => {
    await schreibeEintrag(eintrag({ inhalt: "[Aufnahme 1]", aufnahmen: [aufnahme(1)] }));
    const ohne = eintrag();
    await schreibeEintrag(ohne);
    const { umg } = fakeUmgebung({ transcribe: ausgefallen() });
    const ergebnis = await versendeAlle(ICH, umg);
    expect(ergebnis.gesendet).toHaveLength(1);
    expect(await leseEintrag(ohne.sende_id)).toBeUndefined();
  });
});

describe("Fremde Einträge", () => {
  it("sendet nichts von anderen Personen und anderen Einsätzen und lässt sie unverändert", async () => {
    const meiner = eintrag();
    const andere = eintrag({ absender: { name: "Erika Muster", funktion: "EA Brand" } });
    const andereFunktion = eintrag({ absender: { name: ICH.name, funktion: "EA Wasser" } });
    const fremd = eintrag({ einsatz_uid: "einsatz-0" });
    for (const e of [andere, andereFunktion, fremd, meiner]) await schreibeEintrag(e);
    const { umg, api } = fakeUmgebung();

    await versendeAlle(ICH, umg);

    expect(gesendet(api).map((n) => n.sende_id)).toEqual([meiner.sende_id]);
    expect((await ids()).sort()).toEqual([andere.sende_id, andereFunktion.sende_id, fremd.sende_id].sort());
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
  const opt = { ungeprueft: true, leereEntfernen: true };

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

  it("lässt leere Aufnahmen im Entwurf stehen und entfernt sie beim Senden", () => {
    const e = { ...basis, inhalt: "x [Aufnahme 1] y", aufnahmen: [aufnahme(1, { text: "" })] };
    expect(setzeTexteEin(e, { ungeprueft: false, leereEntfernen: false }).inhalt).toBe("x [Aufnahme 1] y");
    expect(setzeTexteEin(e, opt).inhalt).toBe("x y");
  });

  it("lässt `geprueft` im Entwurf weg und behält Rohtext und Modell früherer Spracheingabe", () => {
    const r = setzeTexteEin(
      {
        ...basis,
        inhalt: "vorher [Aufnahme 1]",
        eingabe: { inhalt: { art: "sprache", rohtext: "vorher roh", modell: "small" } },
        aufnahmen: [aufnahme(1, { text: "dann", rohtext: "dann roh", modell: "base" })],
      },
      { ungeprueft: false, leereEntfernen: false },
    );
    expect(r.eingabe.inhalt).toEqual({ art: "sprache", rohtext: "vorher roh dann roh", modell: "small" });
  });

  it("formuliert Hinweise und Rückmeldungen", () => {
    expect(hinweisNichtErkannt([1])).toBe("Aufnahme 1 nicht erkannt, bitte prüfen");
    expect(hinweisNichtErkannt([1, 3])).toBe("Aufnahmen 1 und 3 nicht erkannt, bitte prüfen");
    expect(hinweisNichtErkannt([1, 2, 3])).toBe("Aufnahmen 1, 2 und 3 nicht erkannt, bitte prüfen");
    expect(platzhalter(4)).toBe("[Aufnahme 4]");
    expect(formatiereNachgereicht([])).toBeNull();
    expect(formatiereNachgereicht([{ lfd_nr: 17 }])).toBe("1 Nachricht nachgereicht (Nr. 17)");
    expect(formatiereNachgereicht([{ lfd_nr: 17 }, { lfd_nr: 18 }])).toBe("2 Nachrichten nachgereicht (Nr. 17, 18)");
  });

  it("nennt Nachrichten, bei denen Anhänge nicht angekommen sind", () => {
    expect(formatiereFehlende([{ lfd_nr: 17 }, { lfd_nr: 18, fehlende_anhaenge: 0 }])).toBeNull();
    expect(formatiereFehlende([{ lfd_nr: 17, fehlende_anhaenge: 1 }])).toBe(
      "Nicht angekommen: 1 Aufnahme oder Foto bei Nr. 17. Fotos bitte in einer neuen Nachricht erneut senden.",
    );
    expect(formatiereFehlende([{ lfd_nr: 17, fehlende_anhaenge: 2 }, { lfd_nr: 19, fehlende_anhaenge: 1 }])).toBe(
      "Nicht angekommen: 2 Aufnahmen oder Fotos bei Nr. 17, 1 Aufnahme oder Foto bei Nr. 19. Fotos bitte in einer neuen Nachricht erneut senden.",
    );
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

  it("setzt den Text nicht ein zweites Mal ein, wenn der Melder ihn danach löscht und absendet", async () => {
    const e = await schreibeEintrag(eintrag({ zustand: "entwurf", inhalt: "[Aufnahme 1]", aufnahmen: [aufnahme(1)] }));
    const { umg, api } = fakeUmgebung({ transcribe: vi.fn(async () => erkennung("Rauch")) });
    const { eintrag: geoeffnet } = await erkenneAufnahmenImEntwurf(e, umg);
    await schreibeEintrag({ ...geoeffnet, zustand: "wartet", inhalt: "Lage ruhig" });
    await versendeAlle(ICH, umg);
    expect(gesendet(api)[0]).toMatchObject({ inhalt: "Lage ruhig", anhaenge: ["auf-Rauch"] });
    expect(gesendet(api)[0].eingabe.inhalt).toEqual({ art: "sprache", rohtext: "roh Rauch", modell: "fake" });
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

  it("sendet über die Web-Locks-Sperre `meldi-versand`", async () => {
    await schreibeEintrag(eintrag());
    const request = vi.fn(async (_name: string, cb: () => Promise<unknown>) => cb());
    vi.stubGlobal("navigator", { ...navigator, locks: { request } });
    const { umg, api } = mitUmgebung();
    const ergebnis = await useWarteschlange(() => ICH, { umgebung: umg }).versende();
    expect(request).toHaveBeenCalledWith("meldi-versand", expect.any(Function));
    expect(ergebnis!.gesendet).toHaveLength(1);
    expect(api.sende).toHaveBeenCalledOnce();
  });

  it("sendet auch ohne Web Locks, nur ein Lauf gleichzeitig, ein zweiter Aufruf läuft danach nach", async () => {
    vi.stubGlobal("navigator", { ...navigator, locks: undefined });
    await schreibeEintrag(eintrag());
    let frei!: () => void;
    const sperre = new Promise<void>((r) => (frei = r));
    const { umg, api } = mitUmgebung({
      sende: vi.fn(async (n: NachrichtCreate) => {
        await sperre;
        return antwort(n);
      }),
    });
    const w = useWarteschlange(() => ICH, { umgebung: umg });
    const erster = w.versende();
    expect(w.laeuft.value).toBe(true);
    await vi.waitFor(() => expect(api.sende).toHaveBeenCalledOnce());
    const zweiter = w.versende();
    expect(zweiter).toBe(erster);
    await schreibeEintrag(eintrag()); // kommt während des Laufs dazu
    frei();
    await erster;
    expect(api.sende).toHaveBeenCalledTimes(2);
    expect(await ids()).toEqual([]);
    expect(w.laeuft.value).toBe(false);
  });

  it("tut ohne Anmeldung nichts", async () => {
    await schreibeEintrag(eintrag());
    const { umg, api } = mitUmgebung();
    expect(await useWarteschlange(() => null, { umgebung: umg }).versende()).toBeNull();
    expect(api.sende).not.toHaveBeenCalled();
  });

  it("meldet nach dem Lauf, was nachgereicht wurde", async () => {
    await schreibeEintrag(eintrag());
    await schreibeEintrag(eintrag());
    const nachVersand = vi.fn();
    const { umg } = mitUmgebung();
    const w = useWarteschlange(() => ICH, { umgebung: umg, nachVersand });
    await w.versende();
    expect(nachVersand).toHaveBeenCalledOnce();
    expect(formatiereNachgereicht(w.letztesErgebnis.value!.gesendet)).toBe("2 Nachrichten nachgereicht (Nr. 17, 18)");
    await w.versende();
    expect(nachVersand).toHaveBeenCalledOnce(); // leerer Lauf: keine Meldung
  });

  it("schaltet verbunden aus bei Status 0 und nach der nächsten Antwort wieder ein", async () => {
    const health = vi
      .fn()
      .mockRejectedValueOnce(new ApiError(0, "Zeitüberschreitung, keine Antwort vom ELW"))
      .mockResolvedValue({ ok: true, stt_bereit: true });
    const { umg } = mitUmgebung({ health });
    const w = useWarteschlange(() => ICH, { umgebung: umg });
    expect(await w.pruefeVerbindung()).toBe(false);
    expect(w.verbunden.value).toBe(false);
    expect(await w.pruefeVerbindung()).toBe(true);
    expect(w.verbunden.value).toBe(true);
  });

  it("sendet nach der Rückkehr der Verbindung von selbst", async () => {
    await schreibeEintrag(eintrag());
    const health = vi.fn().mockRejectedValueOnce(new ApiError(0, "x")).mockResolvedValue({ ok: true, stt_bereit: true });
    const { umg, api } = mitUmgebung({ health });
    const w = useWarteschlange(() => ICH, { umgebung: umg });
    await w.pruefeVerbindung();
    expect(api.sende).not.toHaveBeenCalled();
    await w.pruefeVerbindung();
    expect(api.sende).toHaveBeenCalledOnce();
    expect(await ids()).toEqual([]);
  });

  it("hält die Verbindung für erreichbar, wenn der Server mit einem Fehler antwortet", async () => {
    const { umg } = mitUmgebung({ health: vi.fn().mockRejectedValue(new ApiError(502, "Bad Gateway")) });
    verbunden.value = false;
    const w = useWarteschlange(() => ICH, { umgebung: umg });
    await w.pruefeVerbindung();
    expect(w.verbunden.value).toBe(true);
  });

  describe("Auslöser", () => {
    it("prüft beim Start, bei online und offline, beim Sichtbarwerden und alle 15 s, bis `stoppe`", async () => {
      vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
      const { umg, api } = mitUmgebung();
      const w = useWarteschlange(() => ICH, { umgebung: umg });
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
      const w = useWarteschlange(() => ICH, { umgebung: umg });
      w.starte(); // Prüfung 1 läuft, bis `antworte` aufgerufen wird
      await vi.waitFor(() => expect(health).toHaveBeenCalledTimes(1));
      window.dispatchEvent(new Event("offline")); // wird nicht verschluckt
      antworte();
      await vi.waitFor(() => expect(health).toHaveBeenCalledTimes(2));
      await vi.waitFor(() => expect(verbunden.value).toBe(false));
      w.stoppe();
    });

    it("startet nur einmal", async () => {
      vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
      const { umg, api } = mitUmgebung();
      const w = useWarteschlange(() => ICH, { umgebung: umg });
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
