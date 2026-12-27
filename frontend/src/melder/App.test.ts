import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api, ApiError } from "@/shared/api";
import App from "./App.vue";
import { leseAbmeldemarke, loescheAbmeldemarke } from "./puffer";
import { PRUEFUNG_INTERVALL_MS } from "./useWarteschlange";

vi.mock("./puffer", async (original) => ({
  ...(await original<typeof import("./puffer")>()),
  leseAbmeldemarke: vi.fn(),
  loescheAbmeldemarke: vi.fn(),
}));

describe("Abmelden, während der Server nicht entscheiden kann", () => {
  let marke: { zeit: string } | undefined;

  beforeEach(() => {
    vi.useFakeTimers();
    marke = { zeit: "2026-12-27T10:00:00Z" };
    vi.mocked(leseAbmeldemarke).mockImplementation(async () => marke);
    vi.mocked(loescheAbmeldemarke).mockImplementation(async () => void (marke = undefined));
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it.each([0, 502, 503])("Antwort %i: Die Marke bleibt, ein späterer Versuch beendet die Sitzung", async (status) => {
    const fehler = new ApiError(status, "Meldi wartet auf den Einsatzordner.");
    vi.spyOn(api, "me").mockRejectedValue(fehler);
    const logout = vi.spyOn(api, "logout").mockRejectedValue(fehler);
    const seite = mount(App);
    await flushPromises();
    expect(marke).toBeDefined();
    expect(seite.find('[data-testid="keine-verbindung"]').exists()).toBe(true);
    logout.mockResolvedValue(undefined);
    await vi.advanceTimersByTimeAsync(PRUEFUNG_INTERVALL_MS);
    expect(marke).toBeUndefined();
    expect(seite.find('[data-testid="keine-verbindung"]').exists()).toBe(false);
    seite.unmount();
  });

  it("Antwort 401: Die Sitzung ist schon weg, die Marke auch", async () => {
    const fehler = new ApiError(401, "Nicht angemeldet");
    vi.spyOn(api, "me").mockRejectedValue(fehler);
    vi.spyOn(api, "logout").mockRejectedValue(fehler);
    const seite = mount(App);
    await flushPromises();
    expect(marke).toBeUndefined();
    seite.unmount();
  });
});
