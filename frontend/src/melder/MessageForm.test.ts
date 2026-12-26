import { Blob as NodeBlob } from "node:buffer";
import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import "fake-indexeddb/auto";
import { IDBFactory } from "fake-indexeddb";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api, ApiError } from "@/shared/api";
import { bereiteFotoVor } from "@/shared/foto";
import type { Me, Nachricht, NachrichtCreate, TranscribeResult, Vorschlag } from "@/shared/types";
import MessageForm from "./MessageForm.vue";
import { alleEintraege, type Eintrag, leereAlles, loescheEintrag, schliesse, schreibeEintrag, schreibeSitzung } from "./puffer";
import { verbunden } from "./useWarteschlange";

vi.mock("@/shared/api", async (original) => ({
  ...(await original<typeof import("@/shared/api")>()),
  api: { nachrichten: vi.fn(), sende: vi.fn(), transcribe: vi.fn(), ladeFotoHoch: vi.fn(), health: vi.fn() },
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
/** Der ELW antwortet mit dem Text, den er bekommen hat. */
const antwortOK = async (n: NachrichtCreate) => ({ ...OK, an: n.an, inhalt: n.inhalt });

/** Abgesendet getippt, aber nicht angekommen: Die aktuelle Version speichert es als Entwurf mit `abgesendet_at`, nie als „wartet“. */
const NICHT_GESENDET = { zustand: "entwurf", abgesendet_at: expect.any(String) };

const offen: VueWrapper[] = [];
/** Ein Formular aus einem früheren Test darf nicht in den Puffer des nächsten schreiben. */
afterEach(() => offen.splice(0).forEach((w) => w.unmount()));

async function formular(props: Record<string, unknown> = {}): Promise<VueWrapper> {
  const w = mount(MessageForm, {
    props: { me: ME, ...props },
    global: { stubs: { RecordButton: { name: "RecordButton", props: ["offline", "feld", "sendeId", "deaktiviert"], template: "<i />" } } },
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
  vi.mocked(api.transcribe).mockReset();
  vi.mocked(api.nachrichten).mockReset().mockResolvedValue([]);
  vi.mocked(api.sende).mockReset().mockImplementation(antwortOK);
  vi.mocked(api.ladeFotoHoch).mockReset();
  vi.mocked(api.health).mockReset().mockRejectedValue(new ApiError(0, "Keine Verbindung zum ELW"));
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

  it("sagt bei vollem Speicher (507), was der Melder tun kann, und behält den Text", async () => {
    vi.mocked(api.sende).mockRejectedValue(new ApiError(507, "Speicher im ELW voll"));
    const w = await formular();
    await w.get("#an").setValue("ELW");
    await w.get("#inhalt").setValue("Wichtig");
    await w.get("form").trigger("submit");
    await flushPromises();
    expect(w.get("p.fehler").text()).toBe(
      "Nicht übermittelt: Speicher im ELW voll. Bitte erst andere offene Nachrichten senden, es später erneut " +
        "versuchen oder nur den Text ohne Anhänge senden.",
    );
    expect(wert(w, "#inhalt")).toBe("Wichtig");
  });

  it("sendet beim Wiederholen dieselbe Sende-ID", async () => {
    vi.mocked(api.sende).mockRejectedValueOnce(new ApiError(503, "NAS weg"));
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
    const w = await formular();
    await w.get("#an").setValue("ELW");
    await w.get("#inhalt").setValue("Text");
    await puffer(1); // der Entwurf liegt im Puffer
    await w.get("form").trigger("submit");
    await flushPromises();
    const n = vi.mocked(api.sende).mock.calls[0][0];
    expect(n.abgesendet_at).toBeTruthy();
    expect(Date.parse(String(n.uhr_handy))).toBeGreaterThanOrEqual(Date.parse(String(n.abgesendet_at)));
    await puffer(0);
  });
});

describe("Zeit der Meldung", () => {
  // Vue ignoriert Ereignisse, die älter wirken als der Zeitpunkt, an dem der Handler angehängt wurde: Die falsche Uhr liegt in der Zukunft.
  afterEach(() => vi.useRealTimers());

  it("beginnt mit dem Druck auf das Mikrofon, nicht erst mit dem erkannten Text", async () => {
    const w = await formular();
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date("2030-01-01T10:00:00.000Z"));
    mikrofone(w)[1].vm.$emit("belegt", true); // Aufnahme beginnt
    vi.setSystemTime(new Date("2030-01-01T10:00:20.000Z")); // 20 s sprechen, Erkennung dauert
    mikrofone(w)[1].vm.$emit("result", ergebnis("Rauch im Keller"));
    mikrofone(w)[1].vm.$emit("belegt", false);
    await flushPromises();
    await w.get("#an").setValue("ELW");
    vi.setSystemTime(new Date("2030-01-01T10:05:00.000Z"));
    await w.get("form").trigger("submit");
    await flushPromises();
    expect(vi.mocked(api.sende).mock.calls[0][0]).toMatchObject({
      erfasst_at: "2030-01-01T10:00:00.000Z",
      abgesendet_at: "2030-01-01T10:05:00.000Z",
    });
  });

  it("beginnt beim Empfänger ebenfalls mit dem Druck auf das Mikrofon", async () => {
    const w = await formular();
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date("2030-01-01T10:00:00.000Z"));
    mikrofone(w)[0].vm.$emit("belegt", true);
    vi.setSystemTime(new Date("2030-01-01T10:00:05.000Z"));
    mikrofone(w)[0].vm.$emit("result", ergebnis("ELW"));
    mikrofone(w)[0].vm.$emit("belegt", false);
    await flushPromises();
    await w.get("#inhalt").setValue("Text");
    await w.get("form").trigger("submit");
    await flushPromises();
    expect(vi.mocked(api.sende).mock.calls[0][0].erfasst_at).toBe("2030-01-01T10:00:00.000Z");
  });

  it("verwirft die Zeit eines Mikrofondrucks, aus dem nichts wurde: Später getippt zählt die Zeit des Tippens", async () => {
    const w = await formular();
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date("2030-01-01T10:00:00.000Z"));
    mikrofone(w)[1].vm.$emit("belegt", true);
    mikrofone(w)[1].vm.$emit("belegt", false); // nichts erkannt, Formular bleibt leer
    await flushPromises();
    vi.setSystemTime(new Date("2030-01-01T10:40:00.000Z"));
    await w.get("#an").setValue("ELW");
    await w.get("#inhalt").setValue("Text");
    await w.get("form").trigger("submit");
    await flushPromises();
    expect(vi.mocked(api.sende).mock.calls[0][0].erfasst_at).toBe("2030-01-01T10:40:00.000Z");
  });

  it("behält die Zeit der ersten Eingabe nicht, wenn der Melder alles wieder löscht", async () => {
    const w = await formular();
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date("2030-01-01T10:00:00.000Z"));
    await w.get("#inhalt").setValue("Falsch angefangen");
    await w.get("#inhalt").setValue("");
    window.dispatchEvent(new Event("pagehide")); // der Entwurf eines leeren Formulars wird gelöscht
    await flushPromises();
    vi.setSystemTime(new Date("2030-01-01T10:40:00.000Z"));
    await w.get("#an").setValue("ELW");
    await w.get("#inhalt").setValue("Text");
    await w.get("form").trigger("submit");
    await flushPromises();
    expect(vi.mocked(api.sende).mock.calls[0][0].erfasst_at).toBe("2030-01-01T10:40:00.000Z");
  });

  it("behält die Zeit des Mikrofondrucks, solange ein anderes Mikrofon belegt ist", async () => {
    const w = await formular();
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date("2030-01-01T10:00:00.000Z"));
    mikrofone(w)[0].vm.$emit("belegt", true);
    mikrofone(w)[1].vm.$emit("belegt", true);
    vi.setSystemTime(new Date("2030-01-01T10:00:05.000Z"));
    mikrofone(w)[1].vm.$emit("belegt", false);
    await flushPromises();
    mikrofone(w)[0].vm.$emit("result", ergebnis("ELW"));
    mikrofone(w)[0].vm.$emit("belegt", false);
    await w.get("#inhalt").setValue("Text");
    await w.get("form").trigger("submit");
    await flushPromises();
    expect(vi.mocked(api.sende).mock.calls[0][0].erfasst_at).toBe("2030-01-01T10:00:00.000Z");
  });

  it("bleibt beim Speichern ohne Verbindung und beim späteren Absenden die Zeit der ersten Eingabe", async () => {
    verbunden.value = false;
    const w = await formular();
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date("2030-01-01T10:00:00.000Z"));
    await w.get("#an").setValue("ELW");
    await w.get("#inhalt").setValue("Text");
    vi.setSystemTime(new Date("2030-01-01T10:01:00.000Z"));
    await w.get("form").trigger("submit");
    await vi.waitFor(async () => expect((await puffer(1))[0]).toMatchObject({ zustand: "entwurf", abgesendet_at: expect.any(String), erfasst_at: "2030-01-01T10:00:00.000Z" }));

    vi.setSystemTime(new Date("2030-01-01T12:00:00.000Z"));
    verbunden.value = true;
    await flushPromises();
    await vi.waitFor(() => expect(w.find("[data-testid=puffer-eintrag] button").exists()).toBe(true));
    await knopf(w, "Öffnen").trigger("click");
    await vi.waitFor(() => expect(wert(w, "#inhalt")).toBe("Text"));
    vi.setSystemTime(new Date("2030-01-01T12:05:00.000Z"));
    await w.get("form").trigger("submit");
    await flushPromises();
    expect(vi.mocked(api.sende).mock.calls[0][0]).toMatchObject({
      erfasst_at: "2030-01-01T10:00:00.000Z",
      abgesendet_at: "2030-01-01T10:01:00.000Z", // der erste Versuch, nicht der von jetzt
      uhr_handy: "2030-01-01T12:05:00.000Z",
    });
  });
});

describe("Liste „Gesendet“", () => {
  const nachricht = (n: Partial<Nachricht>) =>
    ({ id: 1, lfd_nr: 1, an: "ELW", inhalt: "Text", eingang_at: "2026-12-17T10:30:00Z", erfasst_at: "2026-12-17T10:00:00Z", nachgereicht: false, anhaenge: [], ...n }) as Nachricht;
  const zeit = (iso: string) => new Intl.DateTimeFormat("de-DE", { hour: "2-digit", minute: "2-digit", second: "2-digit" }).format(new Date(iso));

  it("zeigt die Zeit der Aufnahme, bei nachgereichten Nachrichten dahinter den Eingang", async () => {
    vi.mocked(api.nachrichten).mockResolvedValue([
      nachricht({ id: 2, lfd_nr: 2, nachgereicht: true }),
      nachricht({ id: 1, lfd_nr: 1, eingang_at: "2026-12-17T10:00:02Z" }),
    ]);
    const w = await formular();
    await vi.waitFor(() => expect(w.findAll(".gesendet article")).toHaveLength(2));
    const [nachgereicht, normal] = w.findAll(".gesendet article");
    expect(nachgereicht.get("[data-testid=gesendet-zeit]").text()).toBe(`aufgenommen ${zeit("2026-12-17T10:00:00Z")}`);
    expect(nachgereicht.text()).toContain(`Eingang ${zeit("2026-12-17T10:30:00Z")}`);
    expect(normal.get("[data-testid=gesendet-zeit]").text()).toBe(`aufgenommen ${zeit("2026-12-17T10:00:00Z")}`);
    expect(normal.text()).not.toContain("Eingang");
  });

  it("fällt ohne Zeit der Aufnahme auf den Eingang zurück", async () => {
    vi.mocked(api.nachrichten).mockResolvedValue([nachricht({ erfasst_at: null })]);
    const w = await formular();
    await vi.waitFor(() => expect(w.findAll(".gesendet article")).toHaveLength(1));
    expect(w.get("[data-testid=gesendet-zeit]").text()).toBe(`Eingang ${zeit("2026-12-17T10:30:00Z")}`);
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

  it("speichert einen nicht gesendeten Eintrag und gibt das Formular frei", async () => {
    verbunden.value = false;
    const w = await gefuellt();
    await w.get("form").trigger("submit");
    await flushPromises();
    expect(api.sende).not.toHaveBeenCalled();
    const [e] = await puffer(1);
    await vi.waitFor(() => expect(e.zustand).toBe("entwurf"));
    expect(e.abgesendet_at).toBeTruthy();
    expect(wert(w, "#an")).toBe("");
    expect(wert(w, "#inhalt")).toBe("");
    expect(w.get("[data-testid=meldung]").text()).toContain("Sobald das ELW erreichbar ist: unter „Nicht übermittelt“ öffnen, prüfen und absenden.");
    // und erscheint in der Liste
    expect(w.get("[data-testid=puffer-eintrag]").text()).toContain("Nicht gesendet");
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

  it("wird bei Status 0 zum nicht gesendeten Eintrag, mit derselben Sende-ID", async () => {
    vi.mocked(api.sende).mockRejectedValue(new ApiError(0, "Keine Verbindung zum ELW"));
    const w = await gefuellt();
    await w.get("form").trigger("submit");
    await flushPromises();
    const gesendet = vi.mocked(api.sende).mock.calls[0][0];
    const [e] = await puffer(1);
    await vi.waitFor(async () => expect((await alleEintraege())[0]).toMatchObject(NICHT_GESENDET));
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
    await vi.waitFor(async () => expect((await puffer(1))[0]).toMatchObject(NICHT_GESENDET));
    const [e] = await alleEintraege();
    expect(e.aufnahmen.map((a) => [a.nr, a.feld, a.spur, a.text])).toEqual([
      [1, "inhalt", "roh", undefined],
      [2, "inhalt", "roh", undefined],
    ]);
  });

  it("erkennt mit Verbindung erst die Aufnahme und sendet dabei nichts: Der Melder prüft den Text und sendet erneut", async () => {
    vi.mocked(api.transcribe).mockResolvedValue(ergebnis("Rauch"));
    const w = await formular();
    await w.get("#an").setValue("ELW");
    mikrofone(w)[1].vm.$emit("aufgenommen", blob("audio"), "roh");
    await flushPromises();
    expect(wert(w, "#inhalt")).toBe("[Aufnahme 1]");
    await w.get("form").trigger("submit");
    await vi.waitFor(() => expect(wert(w, "#inhalt")).toBe("Rauch"));
    await flushPromises();
    expect(api.transcribe).toHaveBeenCalledOnce();
    expect(api.sende).not.toHaveBeenCalled();
    expect(w.get("[data-testid=absende-hinweis]").text()).toBe("Text erkannt, bitte prüfen und erneut absenden");
    expect(await puffer(1)).toMatchObject([{ zustand: "entwurf", inhalt: "Rauch" }]);

    await w.get("form").trigger("submit");
    await flushPromises();
    expect(api.sende).toHaveBeenCalledOnce();
    expect(vi.mocked(api.sende).mock.calls[0][0]).toMatchObject({
      inhalt: "Rauch",
      anhaenge: ["a1"],
      anhaenge_streng: true,
      eingabe: { inhalt: { art: "sprache", rohtext: "Rauch", modell: "m" } },
    });
    expect(vi.mocked(api.sende).mock.calls[0][0].eingabe.inhalt).not.toHaveProperty("geprueft");
    expect(w.find("[data-testid=absende-hinweis]").exists()).toBe(false);
    await puffer(0);
  });

  it("speichert beim Absenden, wenn die Erkennung keine Verbindung bekommt, und sendet nichts", async () => {
    vi.mocked(api.transcribe).mockRejectedValue(new ApiError(0, "Keine Verbindung zum ELW"));
    const w = await formular();
    await w.get("#an").setValue("ELW");
    mikrofone(w)[1].vm.$emit("aufgenommen", blob("audio"), "roh");
    await flushPromises();
    await w.get("form").trigger("submit");
    await flushPromises();
    expect(api.sende).not.toHaveBeenCalled();
    await vi.waitFor(async () => expect((await puffer(1))[0]).toMatchObject(NICHT_GESENDET));
    expect(w.get("[data-testid=meldung]").text()).toContain("öffnen, prüfen und absenden");
    expect(verbunden.value).toBe(false);
  });

  it("zeigt einen Fehler der Erkennung am Formular und sendet nichts", async () => {
    vi.mocked(api.transcribe).mockRejectedValue(new ApiError(503, "Spracherkennung nicht verfügbar"));
    const w = await formular();
    await w.get("#an").setValue("ELW");
    mikrofone(w)[1].vm.$emit("aufgenommen", blob("audio"), "roh");
    await flushPromises();
    await w.get("form").trigger("submit");
    await vi.waitFor(() => expect(w.get("p.fehler").text()).toContain("Spracherkennung nicht verfügbar"));
    expect(api.sende).not.toHaveBeenCalled();
    expect(wert(w, "#inhalt")).toBe("[Aufnahme 1]");
    await vi.waitFor(() => expect(w.get("button.primary").attributes("disabled")).toBeUndefined());
  });

  it("erkennt bei der Rückkehr der Verbindung die Aufnahmen im Formular und sendet nichts", async () => {
    verbunden.value = false;
    vi.mocked(api.transcribe).mockResolvedValue(ergebnis("Rauch"));
    const w = await formular();
    await w.get("#an").setValue("ELW");
    mikrofone(w)[1].vm.$emit("aufgenommen", blob("audio"), "roh");
    await flushPromises();
    expect(api.transcribe).not.toHaveBeenCalled();

    verbunden.value = true;
    await vi.waitFor(() => expect(wert(w, "#inhalt")).toBe("Rauch"));
    await flushPromises();
    expect(api.sende).not.toHaveBeenCalled();
    expect(await puffer(1)).toMatchObject([{ zustand: "entwurf", inhalt: "Rauch" }]);
  });

  it("verliert bei der Erkennung nach der Rückkehr nicht, was zuletzt getippt wurde", async () => {
    verbunden.value = false;
    vi.mocked(api.transcribe).mockResolvedValue(ergebnis("Rauch"));
    const w = await formular();
    mikrofone(w)[1].vm.$emit("aufgenommen", blob("audio"), "roh");
    await flushPromises();
    await w.get("#an").setValue("Einsatzleitung"); // noch nicht im Puffer (Verzögerung)
    verbunden.value = true;
    await vi.waitFor(() => expect(wert(w, "#inhalt")).toBe("Rauch"));
    expect(wert(w, "#an")).toBe("Einsatzleitung");
  });

  it("sperrt die Aufnahmeknöpfe und alles, was Felder ändert, solange die Aufnahmen des Formulars erkannt werden", async () => {
    let fertig!: (r: TranscribeResult) => void;
    vi.mocked(api.transcribe).mockReturnValue(new Promise((ok) => (fertig = ok)));
    const w = await formular();
    await w.get("#an").setValue("ELW");
    await w.get("#inhalt").setValue("Lage:");
    mikrofone(w)[1].vm.$emit("aufgenommen", blob("audio"), "roh");
    await flushPromises();
    expect(mikrofone(w).map((m) => m.props("deaktiviert"))).toEqual([false, false]);
    await w.get("form").trigger("submit");
    await vi.waitFor(() => expect(api.transcribe).toHaveBeenCalled());
    expect(mikrofone(w).map((m) => m.props("deaktiviert"))).toEqual([true, true]);
    expect(w.get("button.link").attributes("disabled")).toBeDefined(); // „Inhalt leeren“
    fertig(ergebnis("Rauch"));
    await vi.waitFor(() => expect(wert(w, "#inhalt")).toBe("Lage: Rauch"));
    await vi.waitFor(() => expect(mikrofone(w).map((m) => m.props("deaktiviert"))).toEqual([false, false]));
  });

  it("entfernt den Platzhalter einer leeren Aufnahme erst beim Absenden", async () => {
    vi.mocked(api.transcribe).mockResolvedValue({ ...ergebnis(""), aufnahme_id: null });
    const w = await formular();
    await w.get("#an").setValue("ELW");
    await w.get("#inhalt").setValue("Lage:");
    mikrofone(w)[1].vm.$emit("aufgenommen", blob("audio"), "roh");
    await flushPromises();
    expect(wert(w, "#inhalt")).toBe("Lage: [Aufnahme 1]");
    await w.get("form").trigger("submit"); // erkennt: nichts verstanden
    await vi.waitFor(() => expect(w.get("[data-testid=entwurf-hinweis]").text()).toBe("Aufnahme 1 nicht erkannt, bitte prüfen"));
    expect(wert(w, "#inhalt")).toBe("Lage: [Aufnahme 1]");
    expect(api.sende).not.toHaveBeenCalled();

    await vi.waitFor(() => expect(w.get("button.primary").attributes("disabled")).toBeUndefined());
    await w.get("form").trigger("submit");
    await vi.waitFor(() => expect(api.sende).toHaveBeenCalled());
    expect(vi.mocked(api.sende).mock.calls[0][0]).toMatchObject({ inhalt: "Lage:", anhaenge: [] });
  });

  it("sendet nicht, wenn nach dem Entfernen des Platzhalters der Inhalt leer ist", async () => {
    vi.mocked(api.transcribe).mockResolvedValue({ ...ergebnis(""), aufnahme_id: null });
    const w = await formular();
    await w.get("#an").setValue("ELW");
    mikrofone(w)[1].vm.$emit("aufgenommen", blob("audio"), "roh");
    await flushPromises();
    await w.get("form").trigger("submit");
    await vi.waitFor(() => expect(w.find("[data-testid=entwurf-hinweis]").exists()).toBe(true));
    await vi.waitFor(() => expect(w.get("button.primary").attributes("disabled")).toBeUndefined());
    await w.get("form").trigger("submit");
    await vi.waitFor(() => expect(w.get("p.fehler").text()).toContain("Der Inhalt fehlt"));
    expect(api.sende).not.toHaveBeenCalled();
    expect(wert(w, "#inhalt")).toBe("");
  });

  it("verwirft eine unerkannte Aufnahme, deren Platzhalter der Melder gelöscht hat, und sendet den getippten Text", async () => {
    vi.mocked(api.transcribe).mockRejectedValue(new ApiError(503, "Spracherkennung nicht verfügbar"));
    const w = await formular();
    await w.get("#an").setValue("ELW");
    mikrofone(w)[1].vm.$emit("aufgenommen", blob("audio"), "roh"); // die Erkennung fiel aus: Platzhalter im Feld
    await flushPromises();
    expect(wert(w, "#inhalt")).toBe("[Aufnahme 1]");
    await w.get("#inhalt").setValue("Getippt");
    await w.get("form").trigger("submit");
    await vi.waitFor(() => expect(api.sende).toHaveBeenCalledOnce());
    expect(api.transcribe).not.toHaveBeenCalled();
    expect(vi.mocked(api.sende).mock.calls[0][0]).toMatchObject({ inhalt: "Getippt", anhaenge: [] });
    await puffer(0);
  });

  it("erkennt eine unerkannte Aufnahme weiter, solange ihr Platzhalter im Feld steht", async () => {
    vi.mocked(api.transcribe).mockResolvedValue(ergebnis("Rauch"));
    const w = await formular();
    await w.get("#an").setValue("ELW");
    mikrofone(w)[1].vm.$emit("aufgenommen", blob("audio"), "roh");
    mikrofone(w)[1].vm.$emit("aufgenommen", blob("audio2"), "roh");
    await flushPromises();
    await w.get("#inhalt").setValue("Getippt [Aufnahme 2]"); // Aufnahme 1 gelöscht, Aufnahme 2 bleibt
    await w.get("form").trigger("submit");
    await vi.waitFor(() => expect(wert(w, "#inhalt")).toBe("Getippt Rauch"));
    expect(api.transcribe).toHaveBeenCalledOnce();
    expect(api.sende).not.toHaveBeenCalled();
  });

  it("prüft beim Absenden noch einmal die Verbindung, wenn sie als unterbrochen gilt, und sendet, wenn der ELW antwortet", async () => {
    verbunden.value = false;
    vi.mocked(api.health).mockResolvedValue({ ok: true, stt_bereit: true });
    const w = await formular();
    await w.get("#an").setValue("ELW");
    await w.get("#inhalt").setValue("Text");
    await w.get("form").trigger("submit");
    await vi.waitFor(() => expect(api.sende).toHaveBeenCalledOnce());
    expect(api.health).toHaveBeenCalledOnce();
    expect(verbunden.value).toBe(true);
    await puffer(0);
  });

  it("speichert beim Absenden nur, wenn auch die erneute Prüfung keine Antwort bringt", async () => {
    verbunden.value = false;
    const w = await formular();
    await w.get("#an").setValue("ELW");
    await w.get("#inhalt").setValue("Text");
    await w.get("form").trigger("submit");
    await vi.waitFor(async () => expect((await puffer(1))[0]).toMatchObject(NICHT_GESENDET));
    expect(api.health).toHaveBeenCalledOnce();
    expect(api.sende).not.toHaveBeenCalled();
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
    await schreibeEintrag(eintrag("a"));
    const w = await formular();
    await w.findAll("[data-testid=puffer-eintrag] button").find((b) => b.text() === "Öffnen")!.trigger("click");
    await vi.waitFor(() => expect(wert(w, "#inhalt")).toBe("Aus dem Funkloch"));
    await w.get("form").trigger("submit");
    await flushPromises();
    // Die Zeit der ersten Aufnahme und des ersten Absendens bleiben, auch wenn erst jetzt gesendet wird.
    expect(vi.mocked(api.sende).mock.calls[0][0]).toMatchObject({
      sende_id: "a",
      erfasst_at: "2026-12-17T11:00:00Z",
      abgesendet_at: "2026-12-17T11:05:00Z",
    });
    await puffer(0);
  });

  it("sendet nichts von selbst, auch nicht bei der Rückkehr der Verbindung oder beim Start", async () => {
    verbunden.value = false;
    await schreibeEintrag(eintrag("a"));
    await schreibeEintrag(eintrag("b", { zustand: "entwurf" }));
    const w = await formular();
    verbunden.value = true;
    await flushPromises();
    expect(api.sende).not.toHaveBeenCalled();
    expect(api.transcribe).not.toHaveBeenCalled();
    expect(api.ladeFotoHoch).not.toHaveBeenCalled();
    expect(w.findAll("[data-testid=puffer-eintrag]")).toHaveLength(2);
  });

  it("zeigt die Zeit der Aufnahme und keinen Knopf „Jetzt senden“", async () => {
    await schreibeEintrag(eintrag("a"));
    const w = await formular();
    expect(w.get("[data-testid=puffer-eintrag]").text()).toContain("Nicht gesendet · aufgenommen");
    expect(w.get("[data-testid=puffer-eintrag]").text()).not.toContain("abgesendet");
    expect(w.findAll("button").some((b) => b.text() === "Jetzt senden")).toBe(false);
  });

  it("öffnet einen Eintrag mit unerkannter Aufnahme, erkennt sie im Formular und sendet erst nach dem Absenden", async () => {
    vi.mocked(api.transcribe).mockResolvedValue(ergebnis("Rauch"));
    await schreibeEintrag(eintrag("a", { inhalt: "Lage: [Aufnahme 1]", aufnahmen: [{ nr: 1, feld: "inhalt", blob: blob("x"), spur: "roh" }] }));
    const w = await formular();
    await knopf(w, "Öffnen").trigger("click");
    await vi.waitFor(() => expect(wert(w, "#inhalt")).toBe("Lage: Rauch"));
    await flushPromises();
    expect(api.sende).not.toHaveBeenCalled();

    await w.get("#inhalt").setValue("Lage: Rauch, bearbeitet");
    await w.get("form").trigger("submit");
    await flushPromises();
    expect(vi.mocked(api.sende).mock.calls[0][0]).toMatchObject({
      sende_id: "a",
      inhalt: "Lage: Rauch, bearbeitet",
      erfasst_at: "2026-12-17T11:00:00Z",
      abgesendet_at: "2026-12-17T11:05:00Z",
      anhaenge: ["a1"],
    });
    await puffer(0);
  });

  it("holt Text einer Aufnahme nach, den ein wartender Eintrag der Vorversion schon hatte", async () => {
    await schreibeEintrag(
      eintrag("a", {
        inhalt: "Lage: [Aufnahme 1]",
        aufnahmen: [{ nr: 1, feld: "inhalt", blob: blob("x"), spur: "roh", text: "Rauch", aufnahme_id: "alt" }],
      }),
    );
    const w = await formular();
    await knopf(w, "Öffnen").trigger("click");
    await vi.waitFor(() => expect(wert(w, "#inhalt")).toBe("Lage: Rauch"));
    expect(api.transcribe).not.toHaveBeenCalled();
    expect(api.sende).not.toHaveBeenCalled();
  });

  it("speichert einen geöffneten Eintrag wieder als nicht gesendet, wenn beim Absenden die Verbindung abbricht", async () => {
    vi.mocked(api.sende).mockRejectedValue(new ApiError(0, "Keine Verbindung zum ELW"));
    await schreibeEintrag(eintrag("a"));
    const w = await formular();
    await knopf(w, "Öffnen").trigger("click");
    await vi.waitFor(() => expect(wert(w, "#inhalt")).toBe("Aus dem Funkloch"));
    await w.get("form").trigger("submit");
    await flushPromises();
    const [e] = await puffer(1);
    await vi.waitFor(async () => expect((await alleEintraege())[0]).toMatchObject(NICHT_GESENDET));
    expect(e).toMatchObject({ sende_id: "a", erfasst_at: "2026-12-17T11:00:00Z", abgesendet_at: "2026-12-17T11:05:00Z" });
    expect(w.get("[data-testid=meldung]").text()).toContain("öffnen, prüfen und absenden");
    expect(api.sende).toHaveBeenCalledOnce(); // und danach nichts mehr von selbst
    verbunden.value = true;
    await flushPromises();
    expect(api.sende).toHaveBeenCalledOnce();
  });

  it.each([400, 413, 422])(
    "behält einen geöffneten Eintrag im Puffer, wenn der ELW ihn ablehnt (%i), und sendet ihn beim nächsten Tipp mit derselben Sende-ID",
    async (status) => {
      vi.mocked(api.sende).mockRejectedValueOnce(new ApiError(status, "Inhalt zu lang"));
      await schreibeEintrag(eintrag("a"));
      const w = await formular();
      await knopf(w, "Öffnen").trigger("click");
      await vi.waitFor(() => expect(wert(w, "#inhalt")).toBe("Aus dem Funkloch"));
      await w.get("form").trigger("submit");
      await flushPromises();
      expect(w.get("p.fehler").text()).toBe("Nicht übermittelt: Inhalt zu lang. Bitte erneut senden.");
      expect(wert(w, "#an")).toBe("Einsatzleitung");
      expect(wert(w, "#inhalt")).toBe("Aus dem Funkloch");
      expect(w.find("[data-testid=meldung]").exists()).toBe(false); // nicht als „gespeichert, später senden“
      expect(w.find(".ok").exists()).toBe(false);
      // Der Eintrag bleibt, wie er war, und wird nicht gelöscht.
      expect(await alleEintraege()).toEqual([
        expect.objectContaining({
          sende_id: "a",
          zustand: "entwurf",
          an: "Einsatzleitung",
          inhalt: "Aus dem Funkloch",
          erfasst_at: "2026-12-17T11:00:00Z",
          abgesendet_at: "2026-12-17T11:05:00Z",
        }),
      ]);

      await w.get("form").trigger("submit");
      await flushPromises();
      expect(vi.mocked(api.sende).mock.calls.map((c) => c[0].sende_id)).toEqual(["a", "a"]);
      expect(w.get(".ok").text()).toContain("übermittelt");
      await puffer(0);
    },
  );

  it("weist darauf hin, wenn der ELW die Nachricht schon mit anderem Text hat", async () => {
    vi.mocked(api.sende).mockResolvedValue({ ...OK, lfd_nr: 7, an: "Einsatzleitung", inhalt: "Alter Text" });
    await schreibeEintrag(eintrag("a"));
    const w = await formular();
    await knopf(w, "Öffnen").trigger("click");
    await vi.waitFor(() => expect(wert(w, "#inhalt")).toBe("Aus dem Funkloch"));
    await w.get("form").trigger("submit");
    await flushPromises();
    expect(w.get("[data-testid=bestaetigung-hinweis]").text()).toBe("Bereits als Nr. 7 übermittelt. Änderungen bitte als neue Nachricht senden.");
  });

  it.each([
    ["an", "Einsatz\u2028\x01leitung", "Einsatz leitung"],
    ["an", "\x85ELW\u2029", "ELW"],
    ["inhalt", "Lage stabil\x85", "Lage stabil"],
  ] as const)("sendet „%s“ so, wie der ELW es speichert, und zeigt keinen Hinweis (%j)", async (feld, eingetippt, gespeichert) => {
    // Wie der Server: antwortet immer mit dem bereinigten Text.
    vi.mocked(api.sende).mockResolvedValue({ ...OK, an: "ELW", inhalt: "Text", [feld]: gespeichert });
    const w = await formular();
    await w.get("#an").setValue("ELW");
    await w.get("#inhalt").setValue("Text");
    await w.get(`#${feld}`).setValue(eingetippt);
    await w.get("form").trigger("submit");
    await flushPromises();
    expect(vi.mocked(api.sende).mock.calls[0][0][feld]).toBe(gespeichert);
    expect(w.find(".ok").exists()).toBe(true);
    expect(w.find("[data-testid=bestaetigung-hinweis]").exists()).toBe(false);
  });

  it("sendet nicht, wenn „An“ nur aus unsichtbaren Steuerzeichen besteht", async () => {
    const w = await formular();
    await w.get("#an").setValue("\x01\x7f");
    await w.get("#inhalt").setValue("Text");
    await w.get("form").trigger("submit");
    await flushPromises();
    expect(w.get("p.fehler").text()).toBe("Der Empfänger fehlt.");
    expect(api.sende).not.toHaveBeenCalled();
  });

  it("zeigt keinen Hinweis, wenn der ELW denselben Text hat", async () => {
    vi.mocked(api.sende).mockResolvedValue({ ...OK, an: "Einsatzleitung", inhalt: "Aus dem Funkloch" });
    await schreibeEintrag(eintrag("a"));
    const w = await formular();
    await knopf(w, "Öffnen").trigger("click");
    await vi.waitFor(() => expect(wert(w, "#inhalt")).toBe("Aus dem Funkloch"));
    await w.get("form").trigger("submit");
    await flushPromises();
    expect(w.find(".ok").exists()).toBe(true);
    expect(w.find("[data-testid=bestaetigung-hinweis]").exists()).toBe(false);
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

});

// --- Nachbesserungen aus dem Review ---

async function waehleFoto(w: VueWrapper) {
  const input = w.get("input[type=file]");
  Object.defineProperty(input.element, "files", { value: [new File(["x"], "a.jpg")], configurable: true });
  await input.trigger("change");
  await flushPromises();
}

const knopf = (w: VueWrapper, text: string) => w.findAll("[data-testid=puffer-eintrag] button").find((b) => b.text() === text)!;

const wartend = (id: string, e: Partial<Eintrag> = {}): Eintrag => ({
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

describe("Uploads und Absenden gehören zusammen", () => {
  it("schickt die Sende-ID des Formulars bei Foto und Mikrofon mit und sendet streng mit derselben", async () => {
    vi.mocked(bereiteFotoVor).mockResolvedValue({ blob: blob("jpeg") });
    vi.mocked(api.ladeFotoHoch).mockResolvedValue({ foto_id: "f1", breite: 1, hoehe: 1 });
    const w = await formular();
    const id = mikrofone(w)[1].props("sendeId") as string;
    expect(id).toMatch(/^[0-9a-f]{32}$/);
    expect(mikrofone(w)[0].props("sendeId")).toBe(id);
    await w.get("#an").setValue("ELW");
    await w.get("#inhalt").setValue("Mit Foto");
    await waehleFoto(w);
    expect(api.ladeFotoHoch).toHaveBeenCalledWith(expect.anything(), id);
    await w.get("form").trigger("submit");
    await flushPromises();
    expect(vi.mocked(api.sende).mock.calls[0][0]).toMatchObject({ sende_id: id, anhaenge: ["f1"], anhaenge_streng: true });
    expect(mikrofone(w)[1].props("sendeId")).not.toBe(id); // das nächste Formular hat eine neue
  });

  it("lädt bei 409 (Anhänge fehlen auf dem ELW) Foto neu hoch und sendet im selben Tipp erneut", async () => {
    vi.mocked(bereiteFotoVor).mockResolvedValue({ blob: blob("jpeg") });
    vi.mocked(api.ladeFotoHoch)
      .mockResolvedValueOnce({ foto_id: "f1", breite: 1, hoehe: 1 })
      .mockResolvedValueOnce({ foto_id: "f2", breite: 1, hoehe: 1 });
    vi.mocked(api.sende).mockRejectedValueOnce(new ApiError(409, "Anhänge nicht auf dem ELW", ["f1"]));
    const w = await formular();
    const id = mikrofone(w)[1].props("sendeId") as string;
    await w.get("#an").setValue("ELW");
    await w.get("#inhalt").setValue("Mit Foto");
    await waehleFoto(w);
    await w.get("form").trigger("submit");
    await flushPromises();
    expect(vi.mocked(api.sende).mock.calls.map((c) => [c[0].anhaenge, c[0].anhaenge_streng, c[0].sende_id])).toEqual([
      [["f1"], true, id],
      [["f2"], true, id],
    ]);
    expect(w.find(".fehler").exists()).toBe(false);
    expect(w.get(".ok").text()).toContain("Nachricht Nr. 1 übermittelt");
    await puffer(0);
  });

  it("zeigt nach dem Absenden, wie viele Anhänge nicht angekommen sind", async () => {
    // Online erkannt: Das Audio liegt nicht auf dem Handy, der ELW kennt die Aufnahme nach einem Neustart nicht mehr.
    vi.mocked(api.sende)
      .mockRejectedValueOnce(new ApiError(409, "Anhänge nicht auf dem ELW", ["a1"]))
      .mockImplementationOnce(async (n) => ({ ...(await antwortOK(n)), lfd_nr: 4, fehlende_anhaenge: 1 }));
    const w = await formular();
    await w.get("#an").setValue("ELW");
    mikrofone(w)[1].vm.$emit("result", ergebnis("Rauch im Keller"));
    await flushPromises();
    await w.get("form").trigger("submit");
    await flushPromises();
    expect(vi.mocked(api.sende).mock.calls.map((c) => [c[0].anhaenge, c[0].anhaenge_streng])).toEqual([
      [["a1"], true],
      [["a1"], undefined],
    ]);
    const ok = w.get(".ok");
    expect(ok.text()).toContain("Nachricht Nr. 4 übermittelt");
    expect(ok.get(".fehler").text()).toBe(
      "1 Aufnahme(n) bzw. Foto(s) sind nicht angekommen. Fotos bitte in einer neuen Nachricht erneut senden.",
    );
    await puffer(0);
  });

  it("zeigt keinen Hinweis auf fehlende Anhänge, wenn alle angekommen sind", async () => {
    vi.mocked(api.sende).mockImplementation(async (n) => ({ ...(await antwortOK(n)), fehlende_anhaenge: 0 }));
    const w = await formular();
    await w.get("#an").setValue("ELW");
    mikrofone(w)[1].vm.$emit("result", ergebnis("Rauch im Keller"));
    await flushPromises();
    await w.get("form").trigger("submit");
    await flushPromises();
    expect(w.get(".ok").text()).toContain("übermittelt");
    expect(w.get(".ok").text()).not.toContain("nicht angekommen");
    expect(w.find(".ok .fehler").exists()).toBe(false);
  });

  it("sperrt bei einem Foto mit 507 nicht, und ein nachträglich hochgeladenes verliert seinen Fehler", async () => {
    vi.mocked(bereiteFotoVor).mockResolvedValue({ blob: blob("jpeg") });
    vi.mocked(api.ladeFotoHoch)
      .mockRejectedValueOnce(new ApiError(507, "Speicher im ELW voll"))
      .mockResolvedValueOnce({ foto_id: "f1", breite: 1, hoehe: 1 });
    vi.mocked(api.sende).mockRejectedValueOnce(new ApiError(503, "NAS weg"));
    const w = await formular();
    await w.get("#an").setValue("ELW");
    await w.get("#inhalt").setValue("Mit Foto");
    await waehleFoto(w);
    const kachel = w.get("[data-testid=foto-kachel]");
    expect(kachel.text()).toContain("Speicher im ELW voll");
    expect(absenden(w).attributes("disabled")).toBeUndefined();
    await w.get("form").trigger("submit");
    await flushPromises();
    expect(w.get("p.fehler").text()).toContain("NAS weg");
    expect(kachel.text()).not.toContain("Speicher im ELW voll");
    expect(kachel.findAll("button").map((b) => b.text())).not.toContain("erneut");
  });

  it("sperrt „erneut“, solange gesendet wird: Das Foto würde doppelt hochgeladen", async () => {
    vi.mocked(bereiteFotoVor).mockResolvedValue({ blob: blob("jpeg") });
    vi.mocked(api.ladeFotoHoch)
      .mockRejectedValueOnce(new ApiError(507, "Speicher im ELW voll"))
      .mockReturnValue(new Promise(() => {})); // das Absenden hängt im Upload
    const w = await formular();
    await w.get("#an").setValue("ELW");
    await w.get("#inhalt").setValue("Mit Foto");
    await waehleFoto(w);
    const erneut = () => w.get("[data-testid=foto-kachel]").findAll("button").find((b) => b.text() === "erneut")!;
    expect(erneut().attributes("disabled")).toBeUndefined();
    await w.get("form").trigger("submit");
    await flushPromises();
    expect(erneut().attributes("disabled")).toBeDefined();
    await erneut().trigger("click");
    expect(api.ladeFotoHoch).toHaveBeenCalledTimes(2);
  });

  it("übernimmt neue Upload-IDs auch nach einem Fehler: Ein erneutes Absenden lädt das Foto nicht noch einmal hoch", async () => {
    vi.mocked(bereiteFotoVor).mockResolvedValue({ blob: blob("jpeg") });
    vi.mocked(api.ladeFotoHoch)
      .mockResolvedValueOnce({ foto_id: "f1", breite: 1, hoehe: 1 })
      .mockResolvedValueOnce({ foto_id: "f2", breite: 1, hoehe: 1 });
    vi.mocked(api.sende)
      .mockRejectedValueOnce(new ApiError(409, "Anhänge nicht auf dem ELW", ["f1"]))
      .mockRejectedValueOnce(new ApiError(503, "NAS weg"));
    const w = await formular();
    await w.get("#an").setValue("ELW");
    await w.get("#inhalt").setValue("Mit Foto");
    await waehleFoto(w);
    await w.get("form").trigger("submit");
    await flushPromises();
    expect(w.get("p.fehler").text()).toContain("NAS weg");
    await w.get("form").trigger("submit");
    await flushPromises();
    expect(api.ladeFotoHoch).toHaveBeenCalledTimes(2);
    expect(vi.mocked(api.sende).mock.calls.map((c) => c[0].anhaenge)).toEqual([["f1"], ["f2"], ["f2"]]);
  });
});

describe("Eintrag öffnen", () => {
  it("liest den Eintrag frisch und schreibt keine veraltete Kopie zurück, wenn er schon übermittelt ist", async () => {
    await schreibeEintrag(wartend("a"));
    const w = await formular();
    expect(w.findAll("[data-testid=puffer-eintrag]")).toHaveLength(1);
    await loescheEintrag("a"); // die Warteschlange hat ihn inzwischen zugestellt
    await knopf(w, "Öffnen").trigger("click");
    await flushPromises();
    await new Promise((r) => setTimeout(r, 20));
    expect(await alleEintraege()).toEqual([]);
    expect(wert(w, "#an")).toBe("");
    expect(w.get("[data-testid=meldung]").text()).toContain("bereits übermittelt");
    expect(w.find("[data-testid=puffer-eintrag]").exists()).toBe(false);
  });

  it("öffnet den aktuellen Stand aus dem Puffer, nicht die Kopie der Liste", async () => {
    await schreibeEintrag(wartend("a", { inhalt: "Alt" }));
    const w = await formular();
    await schreibeEintrag(wartend("a", { inhalt: "Frisch aus dem Puffer" }));
    await knopf(w, "Öffnen").trigger("click");
    await vi.waitFor(() => expect(wert(w, "#inhalt")).toBe("Frisch aus dem Puffer"));
  });

  it("öffnet nicht, solange ein Foto vorbereitet wird, und sagt warum", async () => {
    await schreibeEintrag(wartend("a"));
    let fertig!: (f: { blob: Blob }) => void;
    vi.mocked(bereiteFotoVor).mockReturnValue(new Promise((ok) => (fertig = ok)));
    const w = await formular();
    await waehleFoto(w);
    expect(knopf(w, "Öffnen").attributes("disabled")).toBeDefined();
    expect(w.get("[data-testid=oeffnen-gesperrt]").text()).toContain("Foto wird noch hochgeladen");
    await knopf(w, "Öffnen").trigger("click");
    await flushPromises();
    expect(wert(w, "#inhalt")).toBe("");
    vi.mocked(api.ladeFotoHoch).mockResolvedValue({ foto_id: "f1", breite: 1, hoehe: 1 });
    fertig({ blob: blob("jpeg") });
    await flushPromises();
    await vi.waitFor(() => expect(knopf(w, "Öffnen").attributes("disabled")).toBeUndefined());
    expect(w.find("[data-testid=oeffnen-gesperrt]").exists()).toBe(false);
  });

  it("öffnet nicht, solange ein Mikrofon belegt ist", async () => {
    await schreibeEintrag(wartend("a"));
    const w = await formular();
    mikrofone(w)[1].vm.$emit("belegt", true);
    await flushPromises();
    expect(knopf(w, "Öffnen").attributes("disabled")).toBeDefined();
    expect(w.get("[data-testid=oeffnen-gesperrt]").text()).toContain("Spracheingabe läuft");
  });

  it("öffnet nicht, solange die Aufnahmen eines geöffneten Entwurfs erkannt werden", async () => {
    verbunden.value = true;
    await schreibeEintrag(wartend("a", { zustand: "entwurf", inhalt: "[Aufnahme 1]", aufnahmen: [{ nr: 1, feld: "inhalt", blob: blob("x"), spur: "roh" }] }));
    await schreibeEintrag(wartend("b", { zustand: "entwurf", abgesendet_at: "2026-12-17T11:06:00Z" }));
    let fertig!: (r: TranscribeResult) => void;
    vi.mocked(api.transcribe).mockReturnValue(new Promise((ok) => (fertig = ok)));
    const w = await formular();
    const zeilen = () => w.findAll("[data-testid=puffer-eintrag]");
    await zeilen()[0].findAll("button").find((b) => b.text() === "Öffnen")!.trigger("click");
    await vi.waitFor(() => expect(api.transcribe).toHaveBeenCalled());
    expect(zeilen()).toHaveLength(1);
    expect(knopf(w, "Öffnen").attributes("disabled")).toBeDefined();
    expect(w.get("[data-testid=oeffnen-gesperrt]").text()).toContain("Aufnahmen werden erkannt");
    fertig(ergebnis("Rauch"));
    await vi.waitFor(() => expect(wert(w, "#inhalt")).toBe("Rauch"));
    await vi.waitFor(() => expect(knopf(w, "Öffnen").attributes("disabled")).toBeUndefined());
  });
});

describe("Entwurf und Wartend", () => {
  it("ein pagehide nach dem Absenden überschreibt den gespeicherten Eintrag nicht mit dem leeren neuen Formular", async () => {
    verbunden.value = false;
    const w = await formular();
    await w.get("#an").setValue("ELW");
    await w.get("#inhalt").setValue("Text");
    void w.get("form").trigger("submit");
    window.dispatchEvent(new Event("pagehide")); // zwischen dem Schreiben von „wartet“ und dem Zurücksetzen
    document.dispatchEvent(new Event("visibilitychange"));
    await flushPromises();
    const [e] = await puffer(1);
    await vi.waitFor(async () => expect((await alleEintraege())[0]).toMatchObject(NICHT_GESENDET));
    expect(e.inhalt).toBe("Text");
  });

  it("stellt das Formular wieder her, wenn der nicht gesendete Eintrag nicht gespeichert werden kann", async () => {
    verbunden.value = false;
    const w = await formular();
    await w.get("#an").setValue("ELW");
    await w.get("#inhalt").setValue("Wichtiger Text");
    await puffer(1);
    const spy = vi.spyOn(IDBDatabase.prototype, "transaction").mockImplementation(() => {
      throw new DOMException("voll", "QuotaExceededError");
    });
    try {
      await w.get("form").trigger("submit");
      await flushPromises();
      expect(wert(w, "#inhalt")).toBe("Wichtiger Text");
      expect(w.get(".fehler").text()).toContain("Nicht gespeichert");
    } finally {
      spy.mockRestore();
    }
  });

  it("meldet, wenn der Entwurf nicht gespeichert werden kann, und bleibt benutzbar", async () => {
    const w = await formular();
    const spy = vi.spyOn(IDBDatabase.prototype, "transaction").mockImplementation(() => {
      throw new DOMException("voll", "QuotaExceededError");
    });
    try {
      await w.get("#an").setValue("ELW");
      await w.get("#inhalt").setValue("Text");
      window.dispatchEvent(new Event("pagehide"));
      await vi.waitFor(() => expect(w.get("[data-testid=speicher-fehler]").text()).toContain("Entwurf konnte auf dem Handy nicht gespeichert werden"));
      expect(absenden(w).attributes("disabled")).toBeUndefined();
    } finally {
      spy.mockRestore();
    }
    window.dispatchEvent(new Event("pagehide"));
    await vi.waitFor(() => expect(w.find("[data-testid=speicher-fehler]").exists()).toBe(false));
    await puffer(1);
  });

  it("schreibt nach `schliesse` nichts mehr, auch nicht, was noch in der Schreibkette stand", async () => {
    const w = await formular();
    await w.get("#an").setValue("ELW");
    window.dispatchEvent(new Event("pagehide")); // ein Schreibzugriff ist unterwegs
    await (w.vm as unknown as { schliesse: () => Promise<void> }).schliesse();
    await leereAlles();
    await w.get("#inhalt").setValue("danach getippt");
    window.dispatchEvent(new Event("pagehide"));
    document.dispatchEvent(new Event("visibilitychange"));
    await flushPromises();
    await new Promise((r) => setTimeout(r, 20));
    expect(await alleEintraege()).toEqual([]);
  });
});
