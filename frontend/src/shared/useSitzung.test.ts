import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { defineComponent } from "vue";
import { api, ApiError, sitzungBeendet } from "./api";
import type { Me } from "./types";
import { type SitzungOptionen, NICHT_BEREIT, useSitzung, WARTE_MS } from "./useSitzung";

const ME: Me = { name: "Max Muster", rolle: "melder", funktion: "EA Brand", einsatz: "Übung", einsatz_uid: "u1" };
const KEINE_VERBINDUNG = new ApiError(0, "Keine Verbindung zum ELW");

let fenster: ReturnType<typeof mount> | undefined;

function starte(optionen?: SitzungOptionen) {
  let sitzung!: ReturnType<typeof useSitzung>;
  fenster = mount(
    defineComponent({
      setup() {
        sitzung = useSitzung(optionen);
        return () => null;
      },
    }),
  );
  return sitzung;
}

beforeEach(() => {
  vi.spyOn(api, "logout").mockResolvedValue(undefined);
});
afterEach(() => vi.restoreAllMocks());

describe("Start ohne Verbindung", () => {
  it("nimmt die Anmeldung aus dem Puffer, wenn der ELW nicht antwortet", async () => {
    vi.spyOn(api, "me").mockRejectedValue(KEINE_VERBINDUNG);
    const s = starte({ offlineAnmeldung: async () => ME });
    await flushPromises();
    expect(s.geladen.value).toBe(true);
    expect(s.me.value).toEqual(ME);
    expect(s.offline.value).toBe(true);
    expect(s.keineVerbindung.value).toBe(false);
  });

  it("meldet „keine Verbindung“, wenn auch der Puffer leer ist", async () => {
    vi.spyOn(api, "me").mockRejectedValue(KEINE_VERBINDUNG);
    const s = starte({ offlineAnmeldung: async () => null });
    await flushPromises();
    expect(s.me.value).toBeNull();
    expect(s.offline.value).toBe(false);
    expect(s.keineVerbindung.value).toBe(true);
  });

  it("ELW und Beobachter ohne Puffer: kein Offline-Betrieb", async () => {
    vi.spyOn(api, "me").mockRejectedValue(KEINE_VERBINDUNG);
    const s = starte();
    await flushPromises();
    expect(s.me.value).toBeNull();
    expect(s.offline.value).toBe(false);
  });

  it("ein 401 beim Start ist der Normalfall: Login, keine Offline-Anmeldung", async () => {
    vi.spyOn(api, "me").mockRejectedValue(new ApiError(401, "Nicht angemeldet"));
    const offlineAnmeldung = vi.fn(async () => ME);
    const s = starte({ offlineAnmeldung });
    await flushPromises();
    expect(s.me.value).toBeNull();
    expect(s.offline.value).toBe(false);
    expect(s.keineVerbindung.value).toBe(false);
    expect(offlineAnmeldung).not.toHaveBeenCalled();
  });
});

describe("Server wartet auf den Einsatzordner (503)", () => {
  const WARTET = new ApiError(503, "Meldi wartet auf den Einsatzordner.");

  beforeEach(() => void vi.useFakeTimers());
  afterEach(() => void vi.useRealTimers());

  it("ELW und Beobachter: Meldung statt Login, dann von selbst weiter, auch über den Neustart hinweg", async () => {
    const me = vi.spyOn(api, "me").mockRejectedValue(WARTET);
    const s = starte();
    await flushPromises();
    expect([s.geladen.value, s.wartet.value, s.me.value]).toEqual([true, "Meldi wartet auf den Einsatzordner.", null]);
    me.mockRejectedValue(KEINE_VERBINDUNG); // der Server startet mit dem Einsatz neu
    await vi.advanceTimersByTimeAsync(WARTE_MS);
    expect(s.wartet.value).not.toBeNull();
    me.mockResolvedValue(ME);
    await vi.advanceTimersByTimeAsync(WARTE_MS);
    expect([s.wartet.value, s.me.value]).toEqual([null, ME]);
    me.mockClear();
    await vi.advanceTimersByTimeAsync(3 * WARTE_MS);
    expect(me).not.toHaveBeenCalled();
  });

  it.each([502, 504])("hinter dem Proxy (%i): wartet über den Neustart hinweg und auch beim ersten Laden", async (status) => {
    const me = vi.spyOn(api, "me").mockRejectedValue(new ApiError(status, `Fehler ${status}`));
    const s = starte();
    await flushPromises();
    expect(s.wartet.value).toBe(NICHT_BEREIT);
    await vi.advanceTimersByTimeAsync(WARTE_MS);
    expect(s.wartet.value).toBe(NICHT_BEREIT);
    me.mockResolvedValue(ME);
    await vi.advanceTimersByTimeAsync(WARTE_MS);
    expect([s.wartet.value, s.me.value]).toEqual([null, ME]);
  });

  it("Melder nach dem Abmelden: meldet nie von selbst wieder an", async () => {
    const me = vi.spyOn(api, "me").mockRejectedValue(WARTET);
    const s = starte({ offlineAnmeldung: async () => null });
    await flushPromises();
    expect(s.keineVerbindung.value).toBe(true);
    me.mockResolvedValue(ME);
    await vi.advanceTimersByTimeAsync(3 * WARTE_MS);
    expect(s.me.value).toBeNull();
  });

  it("gilt die Sitzung danach nicht mehr, erscheint der Login", async () => {
    const me = vi.spyOn(api, "me").mockRejectedValue(WARTET);
    const s = starte();
    await flushPromises();
    me.mockRejectedValue(new ApiError(401, "Nicht angemeldet"));
    await vi.advanceTimersByTimeAsync(WARTE_MS);
    expect([s.wartet.value, s.me.value]).toEqual([null, null]);
  });

  it("Melder: Anmeldung aus dem Puffer, und die Prüfung bleibt offen", async () => {
    const me = vi.spyOn(api, "me").mockRejectedValue(WARTET);
    const s = starte({ offlineAnmeldung: async () => ME });
    await flushPromises();
    expect([s.me.value, s.offline.value, s.wartet.value]).toEqual([ME, true, null]);
    expect(await s.pruefeAnmeldung()).toBe(false);
    expect(s.offline.value).toBe(true);
    me.mockResolvedValue(ME);
    expect(await s.pruefeAnmeldung()).toBe(true);
    expect(s.offline.value).toBe(false);
  });

  it("fragt nach dem Verlassen der Seite nicht weiter", async () => {
    const me = vi.spyOn(api, "me").mockRejectedValue(WARTET);
    starte();
    await flushPromises();
    fenster?.unmount();
    me.mockClear();
    await vi.advanceTimersByTimeAsync(3 * WARTE_MS);
    expect(me).not.toHaveBeenCalled();
  });
});

describe("vorLaden", () => {
  it("läuft vor der Prüfung der Anmeldung, auch wenn es scheitert", async () => {
    const reihenfolge: string[] = [];
    vi.spyOn(api, "me").mockImplementation(async () => {
      reihenfolge.push("me");
      return ME;
    });
    const vorLaden = vi.fn(async () => {
      reihenfolge.push("vorLaden");
      throw new Error("kaputt");
    });
    const s = starte({ vorLaden });
    await flushPromises();
    expect(reihenfolge).toEqual(["vorLaden", "me"]);
    expect(s.me.value).toEqual(ME);
  });

  it("ohne Verbindung und ohne Offline-Anmeldung (z. B. nach dem Abmelden): Meldung statt Anmeldung", async () => {
    vi.spyOn(api, "me").mockRejectedValue(KEINE_VERBINDUNG);
    const s = starte({ vorLaden: async () => {}, offlineAnmeldung: async () => null });
    await flushPromises();
    expect(s.me.value).toBeNull();
    expect(s.keineVerbindung.value).toBe(true);
  });
});

describe("Rückkehr der Verbindung", () => {
  async function offlineGestartet() {
    const me = vi.spyOn(api, "me").mockRejectedValue(KEINE_VERBINDUNG);
    const s = starte({ offlineAnmeldung: async () => ME });
    await flushPromises();
    return { s, me };
  }

  it("gültige Sitzung: me kommt vom Server, nicht mehr offline", async () => {
    const { s, me } = await offlineGestartet();
    const vomServer = { ...ME, einsatz: "Echt" };
    me.mockResolvedValue(vomServer);
    expect(await s.pruefeAnmeldung()).toBe(true);
    expect(s.me.value).toEqual(vomServer);
    expect(s.offline.value).toBe(false);
  });

  it("abgelaufene Sitzung (401): Login wie sonst, Hinweis auf den Ablauf", async () => {
    const { s, me } = await offlineGestartet();
    me.mockImplementation(async () => {
      sitzungBeendet(); // wie `request()` bei jedem 401
      throw new ApiError(401, "Nicht angemeldet");
    });
    expect(await s.pruefeAnmeldung()).toBe(true);
    expect(s.me.value).toBeNull();
    expect(s.abgelaufen.value).toBe(true);
    expect(s.offline.value).toBe(false);
  });

  it("weiter ohne Antwort: bleibt offline, die Frage ist nicht entschieden", async () => {
    const { s } = await offlineGestartet();
    expect(await s.pruefeAnmeldung()).toBe(false);
    expect(s.me.value).toEqual(ME);
    expect(s.offline.value).toBe(true);
  });

  it("fragt den Server nicht, wenn die Anmeldung schon vom Server stammt", async () => {
    const me = vi.spyOn(api, "me").mockResolvedValue(ME);
    const s = starte({ offlineAnmeldung: async () => null });
    await flushPromises();
    me.mockClear();
    expect(await s.pruefeAnmeldung()).toBe(true);
    expect(me).not.toHaveBeenCalled();
  });
});

describe("Abmelden offline", () => {
  it("wartet nicht auf den Server und überlässt das Beenden der Serversitzung dem Aufrufer", async () => {
    vi.spyOn(api, "me").mockRejectedValue(KEINE_VERBINDUNG);
    const logout = vi.spyOn(api, "logout").mockReturnValue(new Promise(() => {})); // antwortet nie
    const s = starte({ offlineAnmeldung: async () => ME });
    await flushPromises();
    await s.abmelden();
    expect(s.me.value).toBeNull();
    expect(s.offline.value).toBe(false);
    expect(logout).not.toHaveBeenCalled();
  });

  it("mit Verbindung: Fehler des Servers kommen beim Aufrufer an, die Sitzung ist trotzdem lokal beendet", async () => {
    vi.spyOn(api, "me").mockResolvedValue(ME);
    vi.spyOn(api, "logout").mockRejectedValue(KEINE_VERBINDUNG);
    const s = starte();
    await flushPromises();
    await expect(s.abmelden()).rejects.toBe(KEINE_VERBINDUNG);
    expect(s.me.value).toBeNull();
  });
});
