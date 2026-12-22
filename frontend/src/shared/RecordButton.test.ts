import { flushPromises, mount } from "@vue/test-utils";
import { ref } from "vue";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { api, ApiError } from "./api";
import RecordButton from "./RecordButton.vue";

const audio = new Blob(["audio"]);

vi.mock("./api", async (original) => ({ ...(await original<typeof import("./api")>()), api: { transcribe: vi.fn() } }));
vi.mock("./useRecorder", () => ({
  mikrofonVerfuegbar: () => null,
  useRecorder: () => ({
    state: ref("idle"),
    pegel: ref(0),
    sekunden: ref(0),
    spur: ref("roh"),
    start: async () => ({ fertig: Promise.resolve(audio) }),
    stop: () => {},
  }),
}));

const knopf = (w: ReturnType<typeof mount>) => w.get("button.rec-btn");

async function spreche(w: ReturnType<typeof mount>) {
  await knopf(w).trigger("click");
  await flushPromises();
}

beforeEach(() => {
  vi.mocked(api.transcribe).mockReset();
});

describe("mit Verbindung", () => {
  it("erkennt und meldet das Ergebnis", async () => {
    vi.mocked(api.transcribe).mockResolvedValue({ text: "Hallo", verarbeitung_sekunden: 1, warte_sekunden: 0, modell: "m" } as never);
    const w = mount(RecordButton, { props: { feld: "inhalt" } });
    await spreche(w);
    expect(w.emitted("result")).toHaveLength(1);
    expect(w.emitted("aufgenommen")).toBeUndefined();
  });
});

describe("deaktiviert", () => {
  it("startet keine Aufnahme, solange das Formular selbst Felder ändert", async () => {
    const w = mount(RecordButton, { props: { feld: "inhalt", deaktiviert: true } });
    expect(knopf(w).attributes("disabled")).toBeDefined();
    await w.setProps({ deaktiviert: false });
    expect(knopf(w).attributes("disabled")).toBeUndefined();
  });
});

describe("offline", () => {
  it("meldet die Aufnahme statt sie zu erkennen", async () => {
    const w = mount(RecordButton, { props: { feld: "inhalt", offline: true } });
    await spreche(w);
    expect(api.transcribe).not.toHaveBeenCalled();
    expect(w.emitted("aufgenommen")![0]).toEqual([audio, "roh"]);
    expect(w.emitted("result")).toBeUndefined();
  });

  it("ist für „An“ gesperrt, mit Hinweis", () => {
    const w = mount(RecordButton, { props: { feld: "an", offline: true } });
    expect(knopf(w).attributes("disabled")).toBeDefined();
    expect(w.text()).toContain("Ohne Verbindung nicht möglich");
  });
});

describe("Verbindung fällt beim Erkennen weg", () => {
  it("behält die Aufnahme für den Inhalt", async () => {
    vi.mocked(api.transcribe).mockRejectedValue(new ApiError(0, "Keine Verbindung zum ELW"));
    const w = mount(RecordButton, { props: { feld: "inhalt" } });
    await spreche(w);
    expect(w.emitted("aufgenommen")![0]).toEqual([audio, "roh"]);
    expect(w.find(".rec-msg.fehler").exists()).toBe(false);
  });

  it("bittet beim Empfänger, ihn zu wählen oder zu tippen", async () => {
    vi.mocked(api.transcribe).mockRejectedValue(new ApiError(0, "Keine Verbindung zum ELW"));
    const w = mount(RecordButton, { props: { feld: "an" } });
    await spreche(w);
    expect(w.emitted("aufgenommen")).toBeUndefined();
    expect(w.get(".rec-msg.fehler").text()).toBe("Keine Verbindung zum ELW. Empfänger bitte wählen oder tippen");
  });

  it.each([
    [401, "Anmeldung abgelaufen"],
    [503, "Spracherkennung im ELW nicht verfügbar"],
    [500, "Spracherkennung im ELW nicht verfügbar"],
  ])("behält die Aufnahme für den Inhalt auch bei Status %i", async (status, text) => {
    vi.mocked(api.transcribe).mockRejectedValue(new ApiError(status, "Fehler des Servers"));
    const w = mount(RecordButton, { props: { feld: "inhalt" } });
    await spreche(w);
    expect(w.emitted("aufgenommen")![0]).toEqual([audio, "roh"]);
    expect(w.emitted("result")).toBeUndefined();
    expect(w.find(".rec-msg.fehler").exists()).toBe(false);
    expect(w.get(".rec-msg").text()).toContain(text);
    expect(w.get(".rec-msg").text()).toContain("Aufnahme gespeichert");
  });

  it("nennt bei vollem Speicher (507) den Grund des ELW und behält die Aufnahme", async () => {
    vi.mocked(api.transcribe).mockRejectedValue(new ApiError(507, "Speicher im ELW voll"));
    const w = mount(RecordButton, { props: { feld: "inhalt" } });
    await spreche(w);
    expect(w.emitted("aufgenommen")![0]).toEqual([audio, "roh"]);
    expect(w.get(".rec-msg").text()).toBe("Speicher im ELW voll. Aufnahme gespeichert, wird später erkannt");
  });

  it("meldet beim Empfänger weiter den Fehler, ohne Aufnahme", async () => {
    vi.mocked(api.transcribe).mockRejectedValue(new ApiError(503, "Spracherkennung nicht verfügbar"));
    const w = mount(RecordButton, { props: { feld: "an" } });
    await spreche(w);
    expect(w.emitted("aufgenommen")).toBeUndefined();
    expect(w.get(".rec-msg.fehler").text()).toContain("nicht verfügbar");
  });

  it("meldet Fehler, die eine Wiederholung nicht behebt (4xx), ohne Aufnahme", async () => {
    vi.mocked(api.transcribe).mockRejectedValue(new ApiError(400, "Audioformat nicht lesbar"));
    const w = mount(RecordButton, { props: { feld: "inhalt" } });
    await spreche(w);
    expect(w.emitted("aufgenommen")).toBeUndefined();
    expect(w.get(".rec-msg.fehler").text()).toContain("Audioformat nicht lesbar");
  });
});

describe("Sende-ID", () => {
  it("schickt die Sende-ID des Formulars bei der Erkennung mit", async () => {
    vi.mocked(api.transcribe).mockResolvedValue({ text: "Hallo", verarbeitung_sekunden: 1, warte_sekunden: 0, modell: "m" } as never);
    const w = mount(RecordButton, { props: { feld: "inhalt", sendeId: "formular-0001" } });
    await spreche(w);
    expect(api.transcribe).toHaveBeenCalledWith(audio, "inhalt", "roh", "formular-0001");
  });
});
