import { flushPromises, mount } from "@vue/test-utils";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { api } from "./api";
import { abgesendetServerzeit, fmtZeit } from "./format";
import NachrichtDetail from "./NachrichtDetail.vue";
import type { Nachricht } from "./types";

vi.mock("./api", async (original) => ({
  ...(await original<typeof import("./api")>()),
  api: { audit: vi.fn(), anhangUrl: vi.fn(() => "/x") },
}));

const nachricht = (n: Partial<Nachricht> = {}): Nachricht =>
  ({
    id: 1,
    lfd_nr: 7,
    von_funktion: "EA Brand",
    von_name: "Max Müller",
    an: "Einsatzleitung",
    inhalt: "Feuer im Keller",
    status: "neu",
    erfasst_at: null,
    eingang_at: "2026-11-08T14:51:00Z",
    abgesendet_at: null,
    uhr_abweichung_s: null,
    nachgereicht: false,
    eingabe: {},
    anhaenge: [],
    ...n,
  }) as Nachricht;

const zeige = async (n: Nachricht, kopierKnoepfe = false) => {
  const w = mount(NachrichtDetail, { props: { nachricht: n, kopierKnoepfe } });
  await flushPromises();
  return w;
};

beforeEach(() => {
  vi.mocked(api.audit).mockReset().mockResolvedValue([]);
});

describe("nachgereichte Nachricht", () => {
  it("zeigt Absenden am Handy (auf Serverzeit umgerechnet) und Eingang", async () => {
    // Handy-Uhr geht 120 s nach: Der Server liegt 120 s vor der Handy-Zeit.
    const n = nachricht({ nachgereicht: true, abgesendet_at: "2026-11-08T13:30:00Z", uhr_abweichung_s: 120 });
    const text = (await zeige(n)).get("[data-testid=nachgereicht-detail]").text();
    expect(text).toContain(`Abgesendet ${fmtZeit("2026-11-08T13:32:00Z")} (Handy, ohne Verbindung)`);
    expect(text).toContain(`Eingang ${fmtZeit("2026-11-08T14:51:00Z")}`);
  });

  it("zeigt nichts für eine normal eingegangene Nachricht", async () => {
    const w = await zeige(nachricht({ abgesendet_at: "2026-11-08T14:50:58Z", uhr_abweichung_s: 2 }));
    expect(w.find("[data-testid=nachgereicht-detail]").exists()).toBe(false);
  });

  it("rechnet ohne Abweichung mit 0 und ohne Absendezeit gar nicht", () => {
    expect(abgesendetServerzeit({ abgesendet_at: "2026-11-08T13:30:00Z", uhr_abweichung_s: null })).toBe(
      "2026-11-08T13:30:00.000Z",
    );
    expect(abgesendetServerzeit({ abgesendet_at: null, uhr_abweichung_s: 5 })).toBeNull();
  });
});

describe("nicht geprüfter Text", () => {
  it("weist beim Feld darauf hin, das `geprueft: false` trägt", async () => {
    const w = await zeige(nachricht({ eingabe: { inhalt: { art: "sprache", geprueft: false } } }));
    expect(w.get("[data-testid=nicht-geprueft-inhalt]").text()).toBe("Text automatisch erkannt, vom Melder nicht geprüft");
    expect(w.find("[data-testid=nicht-geprueft-an]").exists()).toBe(false);
  });

  it("zeigt bei „An“ den Hinweis an diesem Feld", async () => {
    const w = await zeige(nachricht({ eingabe: { an: { art: "sprache", geprueft: false } } }));
    expect(w.get("[data-testid=nicht-geprueft-an]").text()).toContain("nicht geprüft");
    expect(w.find("[data-testid=nicht-geprueft-inhalt]").exists()).toBe(false);
  });

  it("schweigt, wenn das Feld nicht gesetzt ist", async () => {
    const w = await zeige(nachricht({ eingabe: { inhalt: { art: "sprache" } } }));
    expect(w.find(".nicht-geprueft").exists()).toBe(false);
  });
});

describe("Kopierknöpfe", () => {
  it("stehen vor jedem kopierbaren Feld, nicht beim Status", async () => {
    const w = await zeige(nachricht({ erfasst_at: "2026-11-08T14:50:00Z" }), true);
    const felder = w.findAll("[data-testid=kopieren]").map((k) => k.attributes("aria-label"));
    expect(felder).toEqual(["Nr. kopieren", "Eingang kopieren", "Von kopieren", "Name kopieren", "An kopieren", "Erfasst kopieren", "Inhalt kopieren"]);
  });

  it("ohne Erfassungszeit kein Knopf für einen Strich", async () => {
    const w = await zeige(nachricht(), true);
    expect(w.find("[aria-label='Erfasst kopieren']").exists()).toBe(false);
  });

  it("auch für GPS eines Fotos", async () => {
    const foto = { id: 3, art: "foto", feld: null, dateiname: "a.jpg", meta: { gps: { lat: 52.52, lon: 13.405 } } };
    const w = await zeige(nachricht({ anhaenge: [foto] as unknown as Nachricht["anhaenge"] }), true);
    expect(w.find("[aria-label='GPS kopieren']").exists()).toBe(true);
  });

  it("fehlen ohne kopierKnoepfe (Beobachter am Handy)", async () => {
    const w = await zeige(nachricht());
    expect(w.find("[data-testid=kopieren]").exists()).toBe(false);
  });
});
