import { mount } from "@vue/test-utils";
import { describe, expect, it } from "vitest";
import type { Technik } from "@/shared/types";
import TechnikPanel from "./Technik.vue";

const daten = (e: Partial<Technik> = {}): Technik => ({
  stand: "2026-12-17T12:00:05Z",
  stufe: "ok",
  meldungen: [],
  spracherkennung: { aktiv: true, bereit: true, ladefehler: false, modell: "small", warteschlange: 1, antwortzeit_s: 3.2, anzahl_gemessen: 5 },
  ablage: {
    pfad: "/ablage",
    beschreibbar: true,
    haengt_seit_s: null,
    frei_bytes: 4.2 * 1024 ** 3,
    gesamt_bytes: 100 * 1024 ** 3,
    letzter_fehler_at: null,
    letzter_erfolg_at: null,
  },
  lokal: { pfad: "/daten", frei_bytes: 50 * 1024 ** 3, gesamt_bytes: 100 * 1024 ** 3, datenbank_bytes: 2048 },
  verbindungen: 1,
  version: null,
  laeuft_seit: "2026-12-17T08:00:00Z",
  ...e,
});

const zeige = (d: Technik | null, fehler: string | null = null) =>
  mount(TechnikPanel, { props: { daten: d, fehler, laeuft: false } });

describe("Technik.vue", () => {
  it("zeigt alle Bereiche mit formatierten Werten", () => {
    const w = zeige(daten());
    for (const b of ["spracherkennung", "ablage", "lokal", "verbindungen", "server"]) {
      expect(w.find(`[data-testid="technik-zeile-${b}"]`).exists()).toBe(true);
    }
    expect(w.get('[data-testid="technik-zeile-spracherkennung"]').text()).toContain("bereit");
    expect(w.get('[data-testid="technik-zeile-spracherkennung"]').text()).toContain("3,2 s");
    expect(w.get('[data-testid="technik-zeile-ablage"]').text()).toContain("4,2 GB");
    expect(w.get('[data-testid="technik-zeile-server"]').text()).toContain("Entwicklungsstand");
    expect(w.get('[data-testid="technik-stand"]').text()).toMatch(/Stand: \d\d:\d\d:\d\d/);
  });

  it("zeigt die Hinweise der Meldungen in der Zeile ihres Bereichs", () => {
    const w = zeige(
      daten({
        stufe: "fehler",
        meldungen: [{ bereich: "ablage", stufe: "fehler", text: "Einsatzablage nicht beschreibbar. NAS prüfen." }],
      }),
    );
    expect(w.get('[data-testid="technik-zeile-ablage"]').text()).toContain("NAS prüfen");
    expect(w.get('[data-testid="technik-zeile-ablage"] .ampel').classes()).toContain("fehler");
    expect(w.get('[data-testid="technik-zeile-lokal"] .ampel').classes()).toContain("ok");
  });

  it("zeigt ohne Antwort die letzten Werte ausgegraut", () => {
    const w = zeige(daten(), "Keine Verbindung zum ELW");
    expect(w.get('[data-testid="technik-keine-antwort"]').text()).toBe("Keine Antwort vom Server");
    expect(w.get("table").classes()).toContain("veraltet");
  });

  it("meldet Neuprüfen und Schließen", async () => {
    const w = zeige(daten());
    await w.get('[data-testid="technik-jetzt-pruefen"]').trigger("click");
    expect(w.emitted("pruefen")).toHaveLength(1);
  });
});
