import { flushPromises, mount } from "@vue/test-utils";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, api } from "@/shared/api";
import WeitererMelder from "./WeitererMelder.vue";

const HINWEIS =
  "Keine öffentliche Adresse eingestellt. QR-Codes gibt es, sobald im Datenordner in einstellungen.json »adresse« gesetzt ist.";

describe("WeitererMelder.vue", () => {
  beforeEach(() => vi.restoreAllMocks());

  it("zeigt den QR-Code", () => {
    const w = mount(WeitererMelder);
    expect(w.find("img.qr").exists()).toBe(true);
    expect(w.find('[data-testid="weiterer-melder-ohne-adresse"]').exists()).toBe(false);
  });

  it("zeigt bei fehlender öffentlicher Adresse den Hinweis des Servers statt „ließ sich nicht laden“", async () => {
    vi.spyOn(api, "zugaenge").mockRejectedValue(new ApiError(409, HINWEIS));
    const w = mount(WeitererMelder);
    await w.get("img.qr").trigger("error");
    await flushPromises();
    expect(w.get('[data-testid="weiterer-melder-ohne-adresse"]').text()).toBe(HINWEIS);
    expect(w.text()).not.toContain("ließ sich nicht laden");
    expect(w.find("img").exists()).toBe(false);
  });

  it("jeder andere Grund bleibt die allgemeine Meldung", async () => {
    vi.spyOn(api, "zugaenge").mockRejectedValue(new ApiError(0, "Keine Verbindung zum ELW"));
    const w = mount(WeitererMelder);
    await w.get("img.qr").trigger("error");
    await flushPromises();
    expect(w.text()).toContain("ließ sich nicht laden");
    expect(w.find('[data-testid="weiterer-melder-ohne-adresse"]').exists()).toBe(false);
  });
});
