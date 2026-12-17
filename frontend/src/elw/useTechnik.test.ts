import { mount } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { defineComponent, h } from "vue";
import { api, ApiError } from "@/shared/api";
import type { Technik } from "@/shared/types";
import { TECHNIK_TAKT_MS, useTechnik } from "./useTechnik";

vi.mock("@/shared/api", async (original) => ({
  ...(await original<typeof import("@/shared/api")>()),
  api: { technik: vi.fn() },
}));

const technik = vi.mocked(api.technik);

const antwort = (stufe: Technik["stufe"] = "ok", stand = "2026-12-17T12:00:00Z"): Technik => ({
  stand,
  stufe,
  meldungen: [],
  spracherkennung: { aktiv: true, bereit: true, ladefehler: false, modell: "small", warteschlange: 0, antwortzeit_s: 3, anzahl_gemessen: 4 },
  ablage: {
    pfad: "/ablage",
    beschreibbar: true,
    haengt_seit_s: null,
    frei_bytes: 50e9,
    gesamt_bytes: 100e9,
    letzter_fehler_at: null,
    letzter_erfolg_at: null,
  },
  lokal: { pfad: "/daten", frei_bytes: 50e9, gesamt_bytes: 100e9, datenbank_bytes: 1e6 },
  verbindungen: 2,
  version: null,
  laeuft_seit: "2026-12-17T08:00:00Z",
});

function einbinden() {
  let r!: ReturnType<typeof useTechnik>;
  const wrapper = mount(
    defineComponent({
      setup() {
        r = useTechnik();
        return () => h("div");
      },
    }),
  );
  return { r, wrapper };
}

const abwarten = () => vi.advanceTimersByTimeAsync(0);

beforeEach(() => {
  vi.useFakeTimers();
  technik.mockReset();
});
afterEach(() => vi.useRealTimers());

describe("useTechnik", () => {
  it("fragt sofort und dann im Takt ab", async () => {
    technik.mockResolvedValue(antwort());
    const { r } = einbinden();
    expect(r.stufe.value).toBe("unbekannt");
    await abwarten();
    expect(technik).toHaveBeenCalledTimes(1);
    expect(technik).toHaveBeenLastCalledWith(false);
    expect(r.stufe.value).toBe("ok");

    await vi.advanceTimersByTimeAsync(TECHNIK_TAKT_MS - 1);
    expect(technik).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(1);
    expect(technik).toHaveBeenCalledTimes(2);
  });

  it("übernimmt die Stufe des Servers", async () => {
    technik.mockResolvedValue(antwort("fehler"));
    const { r } = einbinden();
    await abwarten();
    expect(r.stufe.value).toBe("fehler");
    expect(r.daten.value?.stufe).toBe("fehler");
  });

  it("wird bei Netzfehler unbekannt und behält die letzten Daten", async () => {
    technik.mockResolvedValueOnce(antwort("warnung"));
    const { r } = einbinden();
    await abwarten();
    technik.mockRejectedValueOnce(new ApiError(0, "Keine Verbindung zum ELW"));
    await vi.advanceTimersByTimeAsync(TECHNIK_TAKT_MS);
    expect(r.stufe.value).toBe("unbekannt");
    expect(r.fehler.value).toBe("Keine Verbindung zum ELW");
    expect(r.daten.value?.stufe).toBe("warnung");
  });

  it("ist ohne erste Antwort unbekannt, ohne Daten", async () => {
    technik.mockRejectedValue(new ApiError(0, "Keine Verbindung zum ELW"));
    const { r } = einbinden();
    await abwarten();
    expect(r.stufe.value).toBe("unbekannt");
    expect(r.daten.value).toBeNull();
  });

  it("erholt sich, sobald der Server wieder antwortet", async () => {
    technik.mockRejectedValueOnce(new ApiError(0, "Keine Verbindung zum ELW"));
    const { r } = einbinden();
    await abwarten();
    technik.mockResolvedValueOnce(antwort());
    await vi.advanceTimersByTimeAsync(TECHNIK_TAKT_MS);
    expect(r.stufe.value).toBe("ok");
    expect(r.fehler.value).toBeNull();
  });

  it("jetztPruefen fragt sofort mit frisch=true", async () => {
    technik.mockResolvedValue(antwort());
    const { r } = einbinden();
    await abwarten();
    technik.mockResolvedValueOnce(antwort("fehler"));
    await r.jetztPruefen();
    expect(technik).toHaveBeenLastCalledWith(true);
    expect(r.stufe.value).toBe("fehler");
  });

  it("verwirft eine späte ältere Antwort", async () => {
    let alte!: (t: Technik) => void;
    technik.mockImplementationOnce(() => new Promise<Technik>((res) => (alte = res)));
    const { r } = einbinden();
    technik.mockResolvedValueOnce(antwort("ok", "neu"));
    await r.jetztPruefen();
    alte(antwort("fehler", "alt"));
    await abwarten();
    expect(r.daten.value?.stand).toBe("neu");
    expect(r.stufe.value).toBe("ok");
  });

  it("beendet den Takt beim Unmount", async () => {
    technik.mockResolvedValue(antwort());
    const { wrapper } = einbinden();
    await abwarten();
    wrapper.unmount();
    await vi.advanceTimersByTimeAsync(TECHNIK_TAKT_MS * 3);
    expect(technik).toHaveBeenCalledTimes(1);
    expect(vi.getTimerCount()).toBe(0);
  });
});
