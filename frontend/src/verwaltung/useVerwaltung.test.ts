import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { defineComponent } from "vue";
import { api, ApiError, sitzungBeendet } from "@/shared/api";
import type { Einsaetze, VerwaltungStatus } from "@/shared/types";
import { ABFRAGE_MS, FRIST_MS, ORDNER_ABFRAGE_MS, useVerwaltung } from "./useVerwaltung";

const A = "a".repeat(32);
const B = "b".repeat(32);
const status = (start_id: string, felder: Partial<VerwaltungStatus> = {}): VerwaltungStatus => ({
  aktiv: true,
  einsatz_laeuft: true,
  angemeldet: true,
  start_id,
  ...felder,
});
const liste = (felder: Partial<Einsaetze> = {}): Einsaetze => ({
  start_id: "alt",
  aktiv: null,
  hinweis: "",
  hauptordner: { pfad: "/nas", erreichbar: true },
  einsaetze: [A, B].map((kennung) => ({
    kennung,
    bezeichnung: kennung === A ? "Brand A" : "Brand B",
    beginn: null,
    nachrichten: 0,
    ordner: null,
    ordner_fehlt: false,
    zuletzt: null,
  })),
  ...felder,
});
const WEG = new ApiError(0, "Keine Verbindung zum ELW");

let fenster: ReturnType<typeof mount> | undefined;
const gehe = vi.fn();

async function starte() {
  let v!: ReturnType<typeof useVerwaltung>;
  fenster = mount(
    defineComponent({
      setup() {
        v = useVerwaltung(gehe);
        return () => null;
      },
    }),
  );
  await flushPromises();
  return v;
}

beforeEach(() => {
  vi.useFakeTimers();
  gehe.mockReset();
  vi.spyOn(api.verwaltung, "status").mockResolvedValue(status("alt"));
  vi.spyOn(api.verwaltung, "einsaetze").mockResolvedValue(liste());
});
afterEach(() => {
  fenster?.unmount();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("Laden", () => {
  it("fragt ohne Anmeldung nie nach den Einsätzen", async () => {
    vi.mocked(api.verwaltung.status).mockResolvedValue(status("alt", { angemeldet: false }));
    const v = await starte();
    expect(v.phase.value).toBe("anmeldung");
    expect(v.fehler.value).toBeNull();
    expect(api.verwaltung.einsaetze).not.toHaveBeenCalled();
  });

  it("zeigt ohne Serverbetrieb keine Anmeldung", async () => {
    vi.mocked(api.verwaltung.status).mockResolvedValue(status("", { aktiv: false, angemeldet: false }));
    expect((await starte()).phase.value).toBe("aus");
  });

  it("nennt den laufenden Einsatz", async () => {
    vi.mocked(api.verwaltung.einsaetze).mockResolvedValue(liste({ aktiv: B }));
    const v = await starte();
    expect(v.phase.value).toBe("liste");
    expect(v.laufender.value?.bezeichnung).toBe("Brand B");
  });

  it("ohne Verbindung: Fehler, danach geht ein neuer Versuch", async () => {
    vi.mocked(api.verwaltung.status).mockRejectedValueOnce(WEG);
    const v = await starte();
    expect([v.phase.value, v.fehler.value]).toEqual(["fehler", "Keine Verbindung zum ELW"]);
    await v.lade();
    expect([v.phase.value, v.fehler.value]).toEqual(["liste", null]);
  });

  it("abgelaufene Sitzung führt zur Anmeldung und sagt es", async () => {
    const v = await starte();
    sitzungBeendet();
    expect(v.phase.value).toBe("anmeldung");
    expect(v.fehler.value).toContain("Anmeldung abgelaufen");
    expect(v.daten.value).toBeNull();
  });
});

describe("Warten auf den Einsatzordner", () => {
  it("lädt die Liste neu, sobald der Server mit dem Einsatz neu gestartet ist", async () => {
    vi.mocked(api.verwaltung.einsaetze).mockResolvedValue(liste({ hinweis: "ordner_fehlt" }));
    const v = await starte();
    await vi.advanceTimersByTimeAsync(2 * ORDNER_ABFRAGE_MS);
    expect(api.verwaltung.einsaetze).toHaveBeenCalledOnce(); // derselbe Server
    vi.mocked(api.verwaltung.status).mockRejectedValueOnce(WEG).mockResolvedValue(status("neu"));
    vi.mocked(api.verwaltung.einsaetze).mockResolvedValue(liste({ start_id: "neu", aktiv: A }));
    await vi.advanceTimersByTimeAsync(2 * ORDNER_ABFRAGE_MS);
    expect(v.laufender.value?.kennung).toBe(A);
    expect(v.fehler.value).toBeNull();
  });

  it("fragt sonst nicht nach", async () => {
    await starte();
    vi.mocked(api.verwaltung.status).mockClear();
    await vi.advanceTimersByTimeAsync(5 * ORDNER_ABFRAGE_MS);
    expect(api.verwaltung.status).not.toHaveBeenCalled();
  });
});

describe("Anmeldung", () => {
  it("lädt danach die Liste, bei einem Fehler bleibt das Formular", async () => {
    vi.mocked(api.verwaltung.status).mockResolvedValueOnce(status("alt", { angemeldet: false }));
    const anmelden = vi.spyOn(api.verwaltung, "anmelden").mockRejectedValueOnce(new ApiError(403, "Das ELW-Passwort ist falsch."));
    const v = await starte();
    await v.anmelden("Erika", "ELW", "falsch");
    expect([v.phase.value, v.fehler.value]).toEqual(["anmeldung", "Das ELW-Passwort ist falsch."]);
    anmelden.mockResolvedValue({ name: "Erika", funktion: "ELW" });
    await v.anmelden("Erika", "ELW", "richtig");
    expect([v.phase.value, v.fehler.value]).toEqual(["liste", null]);
  });

  it("nach dem Abmelden ist die Liste weg", async () => {
    vi.spyOn(api.verwaltung, "abmelden").mockResolvedValue(undefined);
    const v = await starte();
    await v.abmelden();
    expect([v.phase.value, v.daten.value, v.fehler.value]).toEqual(["anmeldung", null, null]);
  });
});

describe("Wechsel", () => {
  const antwort = (kennung: string | null) => ({ kennung, start_id: "alt" });
  const warte = (ms: number) => vi.advanceTimersByTimeAsync(ms);

  it("wartet auf den neuen Server und geht dann zur ELW-Ansicht", async () => {
    const anlegen = vi.spyOn(api.verwaltung, "anlegen").mockResolvedValue(antwort(A));
    const v = await starte();
    void v.anlegen("Brand A");
    await flushPromises();
    expect(anlegen).toHaveBeenCalledExactlyOnceWith("Brand A", false);
    expect(v.phase.value).toBe("wechsel");

    await warte(ABFRAGE_MS); // noch der alte Server
    vi.mocked(api.verwaltung.status).mockRejectedValue(WEG);
    await warte(3 * ABFRAGE_MS); // gerade keiner
    expect([v.phase.value, v.fehler.value]).toEqual(["wechsel", null]);
    expect(gehe).not.toHaveBeenCalled();

    vi.mocked(api.verwaltung.status).mockResolvedValue(status("neu"));
    vi.mocked(api.verwaltung.einsaetze).mockResolvedValue(liste({ start_id: "neu", aktiv: A }));
    await warte(ABFRAGE_MS);
    expect(gehe).toHaveBeenCalledExactlyOnceWith("/elw/");
  });

  it("zeigt nach einem gescheiterten Start die Seite mit dem Hinweis", async () => {
    vi.spyOn(api.verwaltung, "fortsetzen").mockResolvedValue(antwort(A));
    const v = await starte();
    void v.fortsetzen(A, false);
    await flushPromises();
    vi.mocked(api.verwaltung.status).mockResolvedValue(status("neu"));
    vi.mocked(api.verwaltung.einsaetze).mockResolvedValue(liste({ hinweis: "start_fehlgeschlagen" }));
    await warte(ABFRAGE_MS);
    expect(v.phase.value).toBe("liste");
    expect(v.daten.value?.hinweis).toBe("start_fehlgeschlagen");
    expect(gehe).not.toHaveBeenCalled();
  });

  it("bleibt nach dem Beenden auf der Seite", async () => {
    vi.spyOn(api.verwaltung, "beenden").mockResolvedValue(antwort(null));
    vi.mocked(api.verwaltung.einsaetze).mockResolvedValue(liste({ aktiv: A }));
    const v = await starte();
    void v.beenden();
    await flushPromises();
    vi.mocked(api.verwaltung.status).mockResolvedValue(status("neu", { einsatz_laeuft: false }));
    vi.mocked(api.verwaltung.einsaetze).mockResolvedValue(liste());
    await warte(ABFRAGE_MS);
    expect([v.phase.value, v.laufender.value]).toEqual(["liste", null]);
    expect(gehe).not.toHaveBeenCalled();
  });

  it("gilt die Anmeldung danach nicht mehr, erscheint das Formular", async () => {
    vi.spyOn(api.verwaltung, "anlegen").mockResolvedValue(antwort(A));
    const v = await starte();
    void v.anlegen("Brand A");
    await flushPromises();
    vi.mocked(api.verwaltung.status).mockResolvedValue(status("neu", { angemeldet: false }));
    await warte(ABFRAGE_MS);
    expect(v.phase.value).toBe("anmeldung");
  });

  it("sagt nach 120 s Bescheid und nimmt den Server trotzdem noch an", async () => {
    vi.spyOn(api.verwaltung, "anlegen").mockResolvedValue(antwort(A));
    const v = await starte();
    void v.anlegen("Brand A");
    await flushPromises();
    vi.mocked(api.verwaltung.status).mockRejectedValue(WEG);
    await warte(FRIST_MS - ABFRAGE_MS);
    expect(v.haengt.value).toBe(false);
    await warte(ABFRAGE_MS);
    expect(v.haengt.value).toBe(true);
    vi.mocked(api.verwaltung.status).mockResolvedValue(status("neu"));
    vi.mocked(api.verwaltung.einsaetze).mockResolvedValue(liste({ aktiv: A }));
    await warte(ABFRAGE_MS);
    expect(gehe).toHaveBeenCalledOnce();
  });

  it("ein abgelehnter Wechsel zeigt den Grund und den neuen Stand", async () => {
    vi.spyOn(api.verwaltung, "fortsetzen").mockRejectedValue(new ApiError(409, "Dieser Einsatz läuft schon."));
    const v = await starte();
    vi.mocked(api.verwaltung.einsaetze).mockResolvedValue(liste({ aktiv: A }));
    await v.fortsetzen(A, false);
    expect([v.phase.value, v.fehler.value]).toEqual(["liste", "Dieser Einsatz läuft schon."]);
    expect(v.laufender.value?.kennung).toBe(A);
  });

  it("legt nur lokal an, wenn der Hauptordner nicht erreichbar ist", async () => {
    vi.mocked(api.verwaltung.einsaetze).mockResolvedValue(liste({ hauptordner: { pfad: "/nas", erreichbar: false } }));
    const anlegen = vi.spyOn(api.verwaltung, "anlegen").mockRejectedValue(new ApiError(503, "x"));
    const fortsetzen = vi.spyOn(api.verwaltung, "fortsetzen").mockRejectedValue(new ApiError(503, "x"));
    const v = await starte();
    await v.anlegen("Brand");
    await v.fortsetzen(A, true);
    await v.fortsetzen(B, false);
    expect(anlegen).toHaveBeenCalledExactlyOnceWith("Brand", true);
    expect(fortsetzen.mock.calls).toEqual([[A, true, true], [B, false, false]]);
  });
});
