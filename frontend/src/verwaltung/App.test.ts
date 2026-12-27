import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api, ApiError } from "@/shared/api";
import type { Einsaetze, Einsatz } from "@/shared/types";
import App from "./App.vue";

const einsatz = (kennung: string, felder: Partial<Einsatz> = {}): Einsatz => ({
  kennung,
  bezeichnung: `Brand ${kennung}`,
  beginn: null,
  nachrichten: 0,
  ordner: null,
  ordner_fehlt: false,
  zuletzt: null,
  ...felder,
});
const liste = (aktiv: string | null, ...einsaetze: Einsatz[]): Einsaetze => ({
  start_id: "alt",
  aktiv,
  hinweis: "",
  hauptordner: { pfad: "/nas", erreichbar: true },
  einsaetze,
});

let seite: ReturnType<typeof mount>;
const knopf = (text: string) => seite.findAll("button").find((b) => b.text() === text)!;
const rueckfrage = () => seite.find('[data-testid="rueckfrage"]');
const zeige = async (stand: Einsaetze) => {
  vi.spyOn(api.verwaltung, "einsaetze").mockResolvedValue(stand);
  seite = mount(App);
  await flushPromises();
};

describe("Rückfrage vor dem Wechsel", () => {
  const nie = () => new Promise<never>(() => {});

  beforeEach(() => {
    vi.spyOn(api.verwaltung, "status").mockResolvedValue({ aktiv: true, einsatz_laeuft: true, angemeldet: true, start_id: "alt" });
    vi.spyOn(api.verwaltung, "anlegen").mockImplementation(nie);
    vi.spyOn(api.verwaltung, "fortsetzen").mockImplementation(nie);
    vi.spyOn(api.verwaltung, "beenden").mockImplementation(nie);
  });
  afterEach(() => {
    seite.unmount();
    vi.restoreAllMocks();
  });

  it("nennt den Einsatz, der inzwischen läuft, auch wenn die Seite noch keinen zeigt", async () => {
    await zeige(liste(null, einsatz("A"), einsatz("B")));
    vi.mocked(api.verwaltung.einsaetze).mockResolvedValue(liste("A", einsatz("A"), einsatz("B")));
    await seite.get("input").setValue("Brand C");
    await seite.get("form").trigger("submit");
    await flushPromises();
    expect(rueckfrage().text()).toContain("»Brand A« läuft gerade.");
    expect(api.verwaltung.anlegen).not.toHaveBeenCalled();
    await knopf("Jetzt wechseln").trigger("click");
    expect(api.verwaltung.anlegen).toHaveBeenCalledExactlyOnceWith("Brand C", false);
  });

  it("wechselt ohne laufenden Einsatz sofort", async () => {
    await zeige(liste(null, einsatz("A")));
    await knopf("Fortsetzen").trigger("click");
    await flushPromises();
    expect(rueckfrage().exists()).toBe(false);
    expect(api.verwaltung.fortsetzen).toHaveBeenCalledExactlyOnceWith("A", false, false);
  });

  it("ohne frischen Stand passiert nichts", async () => {
    await zeige(liste(null, einsatz("A")));
    vi.mocked(api.verwaltung.einsaetze).mockRejectedValue(new ApiError(0, "Keine Verbindung zum ELW"));
    await knopf("Fortsetzen").trigger("click");
    await flushPromises();
    expect(seite.text()).toContain("Keine Verbindung zum ELW");
    expect(api.verwaltung.fortsetzen).not.toHaveBeenCalled();
  });

  it("legt nie still lokal an, wenn der Hauptordner seit der Anzeige ausgefallen ist", async () => {
    const weg = (...e: Einsatz[]) => ({ ...liste(null, ...e), hauptordner: { pfad: "/nas", erreichbar: false } });
    const a = einsatz("A", { ordner_fehlt: true });
    await zeige(liste(null, a));
    vi.mocked(api.verwaltung.einsaetze).mockResolvedValue(weg(a));
    await seite.get("input").setValue("Brand C");
    await seite.get("form").trigger("submit");
    await flushPromises();
    expect(api.verwaltung.anlegen).not.toHaveBeenCalled();
    expect(knopf("Lokal anlegen")).toBeDefined();
    await seite.get("form").trigger("submit"); // jetzt ausdrücklich
    await flushPromises();
    expect(api.verwaltung.anlegen).toHaveBeenCalledExactlyOnceWith("Brand C", true);
  });

  it("öffnet auch für einen neuen Ordner keine Rückfrage, wenn der Hauptordner inzwischen fehlt", async () => {
    const a = einsatz("A", { ordner_fehlt: true });
    await zeige(liste(null, a));
    vi.mocked(api.verwaltung.einsaetze).mockResolvedValue({ ...liste(null, a), hauptordner: { pfad: "/nas", erreichbar: false } });
    await knopf("In neuem Ordner fortsetzen").trigger("click");
    await flushPromises();
    expect(rueckfrage().exists()).toBe(false);
    expect(api.verwaltung.fortsetzen).not.toHaveBeenCalled();
  });

  it("fragt vor einem neuen Ordner immer, bei laufendem Einsatz mit beiden Texten", async () => {
    const a = einsatz("A", { ordner_fehlt: true });
    await zeige(liste(null, a, einsatz("B")));
    await knopf("In neuem Ordner fortsetzen").trigger("click");
    await flushPromises();
    expect(rueckfrage().text()).toContain("Nachrichten und Protokoll werden neu geschrieben.");
    expect(rueckfrage().text()).not.toContain("läuft gerade");
    await rueckfrage().get("button").trigger("click");
    expect(api.verwaltung.fortsetzen).toHaveBeenCalledExactlyOnceWith("A", true, false);
  });

  it("beendet nur den Einsatz, der wirklich läuft", async () => {
    await zeige(liste("A", einsatz("A"), einsatz("B")));
    vi.mocked(api.verwaltung.einsaetze).mockResolvedValue(liste("B", einsatz("A"), einsatz("B")));
    await knopf("Einsatz beenden").trigger("click");
    await flushPromises();
    expect(rueckfrage().text()).toContain("»Brand B« beenden?");
    expect(api.verwaltung.beenden).not.toHaveBeenCalled();
  });
});
