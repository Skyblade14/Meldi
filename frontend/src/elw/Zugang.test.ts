import { flushPromises, mount } from "@vue/test-utils";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, api } from "@/shared/api";
import type { Zugang } from "@/shared/types";
import ZugangPanel from "./Zugang.vue";

const HINWEIS =
  "Keine öffentliche Adresse eingestellt. QR-Codes gibt es, sobald im Datenordner in einstellungen.json »adresse« gesetzt ist.";

const liste: Zugang[] = [
  { rolle: "melder", link: "https://meldi.beispiel.org/melder/#z=geheim-melder", erstellt_at: "2026-12-17T12:00:00Z" },
  { rolle: "elw", link: "https://meldi.beispiel.org/elw/#z=geheim-elw", erstellt_at: "2026-12-17T12:00:00Z" },
];

const zeige = async () => {
  const w = mount(ZugangPanel, { props: { einsatz: "Test-Einsatz" }, global: { stubs: { teleport: true } } });
  await flushPromises();
  return w;
};

describe("Zugang.vue", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    vi.spyOn(api, "zertifikat").mockResolvedValue(null);
  });

  it("zeigt die Codes mit Drucken, wenn es eine Adresse gibt", async () => {
    vi.spyOn(api, "zugaenge").mockResolvedValue(liste);
    const w = await zeige();
    expect(w.findAll("img.qr")).toHaveLength(2);
    expect(w.findAll("button").filter((b) => b.text() === "Drucken")).toHaveLength(2);
    expect(w.find('[data-testid="zugang-ohne-adresse"]').exists()).toBe(false);
  });

  it("zeigt ohne öffentliche Adresse nur den Hinweis und Code ersetzen: keine Codes, kein Drucken, keine Links", async () => {
    vi.spyOn(api, "zugaenge").mockRejectedValue(new ApiError(409, HINWEIS));
    const w = await zeige();
    expect(w.get('[data-testid="zugang-ohne-adresse"]').text()).toBe(HINWEIS);
    expect(w.find("img").exists()).toBe(false);
    expect(w.findAll("button").map((b) => b.text())).toEqual(["Schließen", "Code ersetzen", "Code ersetzen", "Code ersetzen"]);
    expect(w.text()).not.toContain("Kamera"); // die Einleitung zum Scannen passt nicht ohne Codes
    expect(w.find(".fehler").exists()).toBe(false); // ein Hinweis, kein Fehler
    expect(w.html()).not.toContain("#z=");
  });

  it("Code ersetzen geht auch ohne Adresse, die Antwort ohne Inhalt ist kein Fehler", async () => {
    vi.spyOn(api, "zugaenge").mockRejectedValue(new ApiError(409, HINWEIS));
    const ersetzen = vi.spyOn(api, "ersetzeZugang").mockResolvedValue(undefined);
    const w = await zeige();
    await w.get('[data-testid="zugang-beobachter"]').findAll("button")[0].trigger("click");
    await w.get('[data-testid="zugang-beobachter"] .gefahr').trigger("click");
    await flushPromises();
    expect(ersetzen).toHaveBeenCalledWith("beobachter");
    expect(w.find(".fehler").exists()).toBe(false);
    expect(w.find('[data-testid="zugang-beobachter"] .gefahr').exists()).toBe(false); // Rückfrage geschlossen
    expect(w.get('[data-testid="zugang-ohne-adresse"]').text()).toBe(HINWEIS);
  });

  it("andere Fehler bleiben Fehler und gelten nicht als fehlende Adresse", async () => {
    vi.spyOn(api, "zugaenge").mockRejectedValue(new ApiError(0, "Keine Verbindung zum ELW"));
    const w = await zeige();
    expect(w.get(".fehler").text()).toBe("Keine Verbindung zum ELW");
    expect(w.find('[data-testid="zugang-ohne-adresse"]').exists()).toBe(false);
  });
});
