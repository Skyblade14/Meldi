import { Blob as NodeBlob } from "node:buffer";
import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import "fake-indexeddb/auto";
import { IDBFactory } from "fake-indexeddb";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api, ApiError } from "@/shared/api";
import { bereiteFotoVor } from "@/shared/foto";
import type { Me, Nachricht, TranscribeResult, Vorschlag } from "@/shared/types";
import MessageForm from "./MessageForm.vue";
import { alleEintraege, type Eintrag, schliesse, schreibeEintrag, schreibeSitzung } from "./puffer";
import { verbunden, type VersandErgebnis } from "./useWarteschlange";

vi.mock("@/shared/api", async (original) => ({
  ...(await original<typeof import("@/shared/api")>()),
  api: { nachrichten: vi.fn(), sende: vi.fn(), transcribe: vi.fn(), ladeFotoHoch: vi.fn() },
}));
vi.mock("@/shared/foto", () => ({ bereiteFotoVor: vi.fn() }));

// happy-dom hat ein eigenes Blob, das structuredClone nicht kopiert. Der Browser speichert echte Blobs.
globalThis.Blob = NodeBlob as unknown as typeof Blob;
const blob = (inhalt = "x") => new NodeBlob([inhalt]) as unknown as Blob;

const ME: Me = { name: "Max", rolle: "melder", funktion: "EA Brand", einsatz: "E", einsatz_uid: "u" };

const ergebnis = (text: string, vorschlaege: Vorschlag[] = []): TranscribeResult =>
  ({ text, rohtext: text, modell: "m", vorschlaege, aufnahme_id: "a1", verarbeitung_sekunden: 1, warte_sekunden: 0 }) as TranscribeResult;
const v = (name: string, score: number): Vorschlag => ({ funktion_id: name.length, name, score }) as Vorschlag;

const OK = { id: 1, lfd_nr: 1, an: "ELW", eingang_at: "2026-11-08T10:00:00Z", anhaenge: [] } as unknown as Nachricht;

const offen: VueWrapper[] = [];
/** Ein Formular aus einem früheren Test darf nicht in den Puffer des nächsten schreiben. */
afterEach(() => offen.splice(0).forEach((w) => w.unmount()));

async function formular(props: Record<string, unknown> = {}): Promise<VueWrapper> {
  const w = mount(MessageForm, {
    props: { me: ME, ...props },
    global: { stubs: { RecordButton: { name: "RecordButton", props: ["offline", "feld"], template: "<i />" } } },
  });
  offen.push(w);
  await flushPromises();
  // Die Liste kommt aus dem Puffer, und der antwortet nicht im selben Takt.
  await new Promise((r) => setTimeout(r)); // lässt fake-indexeddb die ersten Lesezugriffe beenden
  await flushPromises();
  return w;
}

/** Wartet, bis die Schreibzugriffe auf den Puffer durch sind. */
const puffer = async (n: number) => {
  await vi.waitFor(async () => expect(await alleEintraege()).toHaveLength(n));
  return alleEintraege();
};

const mikrofone = (w: VueWrapper) => w.findAllComponents({ name: "RecordButton" });
const wert = (w: VueWrapper, id: string) => (w.get(id).element as HTMLInputElement).value;
const absenden = (w: VueWrapper) => w.get("button.primary");
const chips = (w: VueWrapper) => w.findAll(".vorschlaege .chip").map((c) => c.text());

async function sprichEmpfaenger(w: VueWrapper, r: TranscribeResult) {
  mikrofone(w)[0].vm.$emit("result", r);
  await flushPromises();
}

beforeEach(() => {
  schliesse();
  globalThis.indexedDB = new IDBFactory();
  verbunden.value = true;
  vi.mocked(api.nachrichten).mockReset().mockResolvedValue([]);
  vi.mocked(api.sende).mockReset();
  vi.mocked(api.ladeFotoHoch).mockReset();
  vi.mocked(bereiteFotoVor).mockReset();
  URL.createObjectURL = vi.fn(() => "blob:vorschau");
  URL.revokeObjectURL = vi.fn();
});

describe("Empfänger per Sprache", () => {
  it("übernimmt ab 80 Punkten direkt", async () => {
    const w = await formular();
    await sprichEmpfaenger(w, ergebnis("Einsatzleitug", [v("Einsatzleitung", 80)]));
    expect(wert(w, "#an")).toBe("Einsatzleitung");
    expect(chips(w)).toEqual([]);
  });

  it("nimmt unter 80 Punkten den erkannten Text ohne Satzzeichen", async () => {
    const w = await formular();
    await sprichEmpfaenger(w, ergebnis("Trupp zwei.", [v("EA Atemschutz", 79)]));
    expect(wert(w, "#an")).toBe("Trupp zwei");
    expect(chips(w)).toEqual(["EA Atemschutz"]);
  });

  it("bietet nach Übernahme nur Alternativen ab 50 Punkten an", async () => {
    const w = await formular();
    await sprichEmpfaenger(w, ergebnis("ELW", [v("ELW", 100), v("Einsatzleitung", 50), v("Polizei", 49)]));
    expect(chips(w)).toEqual(["Einsatzleitung"]);
  });

  it("bietet ohne Übernahme alles ab 40 Punkten an", async () => {
    const w = await formular();
    await sprichEmpfaenger(w, ergebnis("Etwas", [v("A", 79), v("BB", 40), v("CCC", 39)]));
    expect(chips(w)).toEqual(["A", "BB"]);
  });

  it("ein leeres Ergebnis ändert nichts", async () => {
    const w = await formular();
    await w.get("#an").setValue("Getippt");
    await sprichEmpfaenger(w, ergebnis(""));
    expect(wert(w, "#an")).toBe("Getippt");
  });

  it("merkt bei der Wahl eines Vorschlags die Tastatur als Eingabeart", async () => {
    vi.mocked(api.sende).mockResolvedValue({ id: 1, lfd_nr: 1, an: "ELW", eingang_at: "2026-11-08T10:00:00Z", anhaenge: [] } as unknown as Nachricht);
    const w = await formular();
    await sprichEmpfaenger(w, ergebnis("Etwas", [v("ELW", 60)]));
    await w.get(".vorschlaege .chip").trigger("click");
    await w.get("#inhalt").setValue("Text");
    await w.get("form").trigger("submit");
    await flushPromises();
    expect(vi.mocked(api.sende).mock.calls[0][0].eingabe.an).toEqual({ art: "text" });
  });
});

describe("Inhalt per Sprache", () => {
  it("hängt Etappen an und sammelt die Aufnahmen", async () => {
    vi.mocked(api.sende).mockResolvedValue({ id: 1, lfd_nr: 1, an: "ELW", eingang_at: "2026-11-08T10:00:00Z", anhaenge: [] } as unknown as Nachricht);
    const w = await formular();
    await w.get("#an").setValue("ELW");
    mikrofone(w)[1].vm.$emit("result", { ...ergebnis("Eins."), aufnahme_id: "a" });
    mikrofone(w)[1].vm.$emit("result", { ...ergebnis("Zwei."), aufnahme_id: "b" });
    await flushPromises();
    expect(wert(w, "#inhalt")).toBe("Eins. Zwei.");
    await w.get("form").trigger("submit");
    await flushPromises();
    const gesendet = vi.mocked(api.sende).mock.calls[0][0];
    expect(gesendet.anhaenge).toEqual(["a", "b"]);
    expect(gesendet.eingabe.inhalt).toEqual({ art: "sprache", rohtext: "Eins. Zwei.", modell: "m" });
  });
});

describe("Sperre beim Absenden", () => {
  async function gefuellt() {
    const w = await formular();
    await w.get("#an").setValue("ELW");
    await w.get("#inhalt").setValue("Text");
    return w;
  }

  it("ist ohne Hindernis frei", async () => {
    const w = await gefuellt();
    expect(absenden(w).attributes("disabled")).toBeUndefined();
    expect(w.find(".sperr-grund").exists()).toBe(false);
  });

  it.each([0, 1])("sperrt mit Grund, solange Mikrofon %i belegt ist", async (i) => {
    const w = await gefuellt();
    mikrofone(w)[i].vm.$emit("belegt", true);
    await flushPromises();
    expect(absenden(w).attributes("disabled")).toBeDefined();
    expect(w.get(".sperr-grund").text()).toContain("Spracheingabe läuft");
    mikrofone(w)[i].vm.$emit("belegt", false);
    await flushPromises();
    expect(absenden(w).attributes("disabled")).toBeUndefined();
  });

  it("gibt nach dem Absenden die Sperre frei, auch wenn das Mikrofon neu erzeugt wird", async () => {
    vi.mocked(api.sende).mockResolvedValue({ id: 1, lfd_nr: 1, an: "ELW", eingang_at: "2026-11-08T10:00:00Z", anhaenge: [] } as unknown as Nachricht);
    const w = await gefuellt();
    await w.get("form").trigger("submit");
    await flushPromises();
    await w.get("#an").setValue("ELW");
    await w.get("#inhalt").setValue("Noch eine");
    expect(absenden(w).attributes("disabled")).toBeUndefined();
  });
});

describe("Fehler beim Absenden", () => {
  it("behält den Text und meldet den Grund", async () => {
    vi.mocked(api.sende).mockRejectedValue(new ApiError(503, "NAS weg"));
    const w = await formular();
    await w.get("#an").setValue("ELW");
    await w.get("#inhalt").setValue("Wichtig");
    await w.get("form").trigger("submit");
    await flushPromises();
    expect(w.get("p.fehler").text()).toContain("NAS weg");
    expect(wert(w, "#inhalt")).toBe("Wichtig");
  });

  it("sendet beim Wiederholen dieselbe Sende-ID", async () => {
    vi.mocked(api.sende).mockRejectedValueOnce(new ApiError(503, "NAS weg")).mockResolvedValue(OK);
    const w = await formular();
    await w.get("#an").setValue("ELW");
    await w.get("#inhalt").setValue("Wichtig");
    await w.get("form").trigger("submit");
    await flushPromises();
    await w.get("form").trigger("submit");
    await flushPromises();
    const [erste, zweite] = vi.mocked(api.sende).mock.calls.map((c) => c[0].sende_id);
    expect(erste).toBe(zweite);
  });

  it("verwendet für die nächste Nachricht eine neue Sende-ID", async () => {
    vi.mocked(api.sende).mockResolvedValue({ id: 1, lfd_nr: 1, an: "ELW", eingang_at: "2026-11-08T10:00:00Z", anhaenge: [] } as unknown as Nachricht);
    const w = await formular();
    for (const text of ["Eins", "Zwei"]) {
      await w.get("#an").setValue("ELW");
      await w.get("#inhalt").setValue(text);
      await w.get("form").trigger("submit");
      await flushPromises();
    }
    const [erste, zweite] = vi.mocked(api.sende).mock.calls.map((c) => c[0].sende_id);
    expect(erste).not.toBe(zweite);
  });

  it("lädt die gesendeten Nachrichten nach einer neuen Anmeldung neu", async () => {
    const w = await formular();
    vi.mocked(api.nachrichten).mockClear();
    await w.setProps({ me: { ...ME, name: "Andere Person" } });
    await flushPromises();
    expect(api.nachrichten).toHaveBeenCalledWith({ nurEigene: true });
  });
});


describe("Zeitangaben beim Absenden", () => {
  it("schickt abgesendet_at und uhr_handy mit und löscht den Entwurf nach der Bestätigung", async () => {
    vi.mocked(api.sende).mockResolvedValue(OK);
    const w = await formular();
    await w.get("#an").setValue("ELW");
    await w.get("#inhalt").setValue("Text");
    await puffer(1); // der Entwurf liegt im Puffer
    await w.get("form").trigger("submit");
    await flushPromises();
    const n = vi.mocked(api.sende).mock.calls[0][0];
    expect(n.abgesendet_at).toBeTruthy();
    expect(n.uhr_handy).toBe(n.abgesendet_at);
    await puffer(0);
  });
});

describe("Entwurf im Puffer", () => {
  it("speichert das Formular nach einer Änderung, mit Absender und Einsatz", async () => {
    const w = await formular();
    await w.get("#an").setValue("ELW");
    await w.get("#inhalt").setValue("Lage ruhig");
    const [e] = await puffer(1);
    expect(e).toMatchObject({
      zustand: "entwurf",
      an: "ELW",
      inhalt: "Lage ruhig",
      einsatz_uid: "u",
      absender: { name: "Max", funktion: "EA Brand" },
    });
    expect(e.erfasst_at).toBeTruthy();
  });

  it("legt für ein leeres Formular nichts an und löscht den eigenen Entwurf", async () => {
    const w = await formular();
    await w.get("#an").setValue("ELW");
    await puffer(1);
    await w.get("#an").setValue("");
    await puffer(0);
  });

  it("speichert sofort bei pagehide", async () => {
    const w = await formular();
    await w.get("#an").setValue("ELW");
    window.dispatchEvent(new Event("pagehide"));
    await puffer(1);
    w.unmount();
  });
});

describe("Absenden ohne Verbindung", () => {
  async function gefuellt() {
    const w = await formular();
    await w.get("#an").setValue("ELW");
    await w.get("#inhalt").setValue("Text");
    return w;
  }

  it("legt einen wartenden Eintrag an und gibt das Formular frei", async () => {
    verbunden.value = false;
    const w = await gefuellt();
    await w.get("form").trigger("submit");
    await flushPromises();
    expect(api.sende).not.toHaveBeenCalled();
    const [e] = await puffer(1);
    await vi.waitFor(() => expect(e.zustand).toBe("wartet"));
    expect(e.abgesendet_at).toBeTruthy();
    expect(wert(w, "#an")).toBe("");
    expect(wert(w, "#inhalt")).toBe("");
    expect(w.get("[data-testid=meldung]").text()).toContain("Gespeichert, wird gesendet, sobald das ELW erreichbar ist");
    // und erscheint in der Liste
    expect(w.get("[data-testid=puffer-eintrag]").attributes("data-zustand")).toBe("wartet");
  });

  it("sperrt die Spracheingabe für „An“ und bietet die Funktionen des Einsatzes als Knöpfe an", async () => {
    await schreibeSitzung({ name: "Max", funktion: "EA Brand", einsatz: "E", einsatz_uid: "u", funktionen: ["EA Brand", "ELW", "Einsatzleitung"] });
    verbunden.value = false;
    const w = await formular();
    expect(mikrofone(w).map((m) => m.props("offline"))).toEqual([true, true]);
    const knoepfe = w.findAll("[data-testid=an-funktionen] .chip").map((c) => c.text());
    expect(knoepfe).toEqual(["ELW", "Einsatzleitung"]); // ohne die eigene Funktion
    await w.findAll("[data-testid=an-funktionen] .chip")[1].trigger("click");
    expect(wert(w, "#an")).toBe("Einsatzleitung");
    // Tippen geht weiter
    await w.get("#an").setValue("Polizei");
    expect(wert(w, "#an")).toBe("Polizei");
  });

  it("zeigt die Knöpfe nur ohne Verbindung", async () => {
    await schreibeSitzung({ name: "Max", funktion: "EA Brand", einsatz: "E", einsatz_uid: "u", funktionen: ["ELW"] });
    const w = await formular();
    expect(w.find("[data-testid=an-funktionen]").exists()).toBe(false);
    expect(mikrofone(w)[0].props("offline")).toBe(false);
  });

  it("wird bei Status 0 zum wartenden Eintrag, mit derselben Sende-ID", async () => {
    vi.mocked(api.sende).mockRejectedValue(new ApiError(0, "Keine Verbindung zum ELW"));
    const w = await gefuellt();
    await w.get("form").trigger("submit");
    await flushPromises();
    const gesendet = vi.mocked(api.sende).mock.calls[0][0];
    const [e] = await puffer(1);
    await vi.waitFor(async () => expect((await alleEintraege())[0].zustand).toBe("wartet"));
    expect(e.sende_id).toBe(gesendet.sende_id);
    expect(w.find("p.fehler").exists()).toBe(false);
    expect(w.get("[data-testid=meldung]").text()).toContain("Gespeichert");
    expect(verbunden.value).toBe(false);
    expect(wert(w, "#inhalt")).toBe("");
  });

  it("nimmt eine Aufnahme ohne Erkennung als Platzhalter in den Text und in den Puffer", async () => {
    verbunden.value = false;
    const w = await formular();
    await w.get("#an").setValue("ELW");
    await w.get("#inhalt").setValue("Vorher");
    mikrofone(w)[1].vm.$emit("aufgenommen", blob("audio"), "roh");
    await flushPromises();
    expect(wert(w, "#inhalt")).toBe("Vorher [Aufnahme 1]");
    mikrofone(w)[1].vm.$emit("aufgenommen", blob("audio2"), "roh");
    await flushPromises();
    expect(wert(w, "#inhalt")).toBe("Vorher [Aufnahme 1] [Aufnahme 2]");
    await w.get("form").trigger("submit");
    await flushPromises();
    expect(api.sende).not.toHaveBeenCalled();
    await vi.waitFor(async () => expect((await puffer(1))[0].zustand).toBe("wartet"));
    const [e] = await alleEintraege();
    expect(e.aufnahmen.map((a) => [a.nr, a.feld, a.spur, a.text])).toEqual([
      [1, "inhalt", "roh", undefined],
      [2, "inhalt", "roh", undefined],
    ]);
  });

  it("schickt auch mit Verbindung über die Warteschlange, solange eine Aufnahme nicht erkannt ist", async () => {
    const versende = vi.fn().mockResolvedValue(null);
    const w = await formular({ versende });
    await w.get("#an").setValue("ELW");
    mikrofone(w)[1].vm.$emit("aufgenommen", blob("audio"), "roh");
    await flushPromises();
    await w.get("form").trigger("submit");
    await flushPromises();
    expect(api.sende).not.toHaveBeenCalled();
    await vi.waitFor(() => expect(versende).toHaveBeenCalled());
    await vi.waitFor(async () => expect((await puffer(1))[0].zustand).toBe("wartet"));
  });

  it("behält ein Foto im Puffer, wenn der Upload keine Antwort bekommt, ohne Fehler und Sperre", async () => {
    vi.mocked(bereiteFotoVor).mockResolvedValue({ blob: blob("jpeg"), gps: { lat: 1, lon: 2 } });
    vi.mocked(api.ladeFotoHoch).mockRejectedValue(new ApiError(0, "Keine Verbindung zum ELW"));
    const w = await formular();
    await w.get("#an").setValue("ELW");
    await w.get("#inhalt").setValue("Mit Foto");
    const input = w.get("input[type=file]");
    Object.defineProperty(input.element, "files", { value: [new File(["x"], "a.jpg")], configurable: true });
    await input.trigger("change");
    await flushPromises();
    expect(w.findAll("[data-testid=foto-kachel]")).toHaveLength(1);
    expect(w.find(".fotos li.fehler").exists()).toBe(false);
    expect(w.find(".sperr-grund").exists()).toBe(false);
    expect(absenden(w).attributes("disabled")).toBeUndefined();
    const [e] = await puffer(1);
    expect(e.fotos).toHaveLength(1);
    expect(e.fotos[0]).toMatchObject({ gps: { lat: 1, lon: 2 } });
    expect(e.fotos[0].foto_id).toBeUndefined();
  });
});

describe("Liste „Nicht übermittelt“", () => {
  const eintrag = (id: string, e: Partial<Eintrag> = {}): Eintrag => ({
    sende_id: id,
    zustand: "wartet",
    einsatz_uid: "u",
    absender: { name: "Max", funktion: "EA Brand" },
    an: "Einsatzleitung",
    inhalt: "Aus dem Funkloch",
    eingabe: { inhalt: { art: "text" } },
    aufnahmen: [],
    fotos: [],
    erfasst_at: "2026-12-17T11:00:00Z",
    abgesendet_at: "2026-12-17T11:05:00Z",
    aktualisiert_at: "",
    ...e,
  });

  it("zeigt nur Einträge der angemeldeten Person im selben Einsatz", async () => {
    await schreibeEintrag(eintrag("a"));
    await schreibeEintrag(eintrag("b", { absender: { name: "Anna", funktion: "EA Brand" } }));
    await schreibeEintrag(eintrag("c", { einsatz_uid: "anderer" }));
    const w = await formular();
    expect(w.findAll("[data-testid=puffer-eintrag]")).toHaveLength(1);
  });

  it("öffnet einen Eintrag, sichert vorher das Formular als Entwurf und macht den Eintrag zum Entwurf", async () => {
    await schreibeEintrag(eintrag("a"));
    const w = await formular();
    await w.get("#an").setValue("Polizei");
    await w.get("#inhalt").setValue("Halber Gedanke");
    await w.findAll("[data-testid=puffer-eintrag] button").find((b) => b.text() === "Öffnen")!.trigger("click");
    await vi.waitFor(() => expect(wert(w, "#an")).toBe("Einsatzleitung"));
    expect(wert(w, "#inhalt")).toBe("Aus dem Funkloch");
    const alle = await alleEintraege();
    expect(alle.map((e) => [e.sende_id === "a", e.zustand, e.an])).toEqual(
      expect.arrayContaining([
        [true, "entwurf", "Einsatzleitung"],
        [false, "entwurf", "Polizei"],
      ]),
    );
    // Der gesicherte Entwurf steht jetzt in der Liste, der geöffnete nicht mehr.
    const zeilen = w.findAll("[data-testid=puffer-eintrag]");
    expect(zeilen).toHaveLength(1);
    expect(zeilen[0].text()).toContain("Polizei");
  });

  it("sendet einen geöffneten Eintrag mit seiner Sende-ID und löscht ihn danach", async () => {
    vi.mocked(api.sende).mockResolvedValue(OK);
    await schreibeEintrag(eintrag("a"));
    const w = await formular();
    await w.findAll("[data-testid=puffer-eintrag] button").find((b) => b.text() === "Öffnen")!.trigger("click");
    await vi.waitFor(() => expect(wert(w, "#inhalt")).toBe("Aus dem Funkloch"));
    await w.get("form").trigger("submit");
    await flushPromises();
    expect(vi.mocked(api.sende).mock.calls[0][0]).toMatchObject({ sende_id: "a", erfasst_at: "2026-12-17T11:00:00Z" });
    await puffer(0);
  });

  it("löscht aus der Liste erst nach Rückfrage", async () => {
    await schreibeEintrag(eintrag("a"));
    const w = await formular();
    const zeile = () => w.get("[data-testid=puffer-eintrag]");
    await zeile().findAll("button").find((b) => b.text() === "Löschen")!.trigger("click");
    expect(await alleEintraege()).toHaveLength(1);
    await zeile().findAll("button").find((b) => b.text() === "Ja, löschen")!.trigger("click");
    await flushPromises();
    await puffer(0);
    expect(w.find("[data-testid=puffer-eintrag]").exists()).toBe(false);
  });

  it("bestätigt einen Versand der Warteschlange und lädt die Listen neu", async () => {
    const w = await formular();
    vi.mocked(api.nachrichten).mockClear();
    const ergebnis = { gesendet: [{ lfd_nr: 17 }, { lfd_nr: 18 }], abgelehnt: 0, entwuerfe: 0, offen: 0, abgebrochen: null } as unknown as VersandErgebnis;
    await w.setProps({ versand: ergebnis });
    await flushPromises();
    expect(w.get("[data-testid=meldung]").text()).toContain("2 Nachrichten nachgereicht (Nr. 17, 18)");
    expect(api.nachrichten).toHaveBeenCalled();
  });
});
