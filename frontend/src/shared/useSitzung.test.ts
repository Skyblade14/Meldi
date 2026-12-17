import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { defineComponent } from "vue";
import { api, ApiError, sitzungBeendet } from "./api";
import type { Me } from "./types";
import { type SitzungOptionen, useSitzung } from "./useSitzung";

const ME: Me = { name: "Max Muster", rolle: "melder", funktion: "EA Brand", einsatz: "Übung", einsatz_uid: "u1" };
const KEINE_VERBINDUNG = new ApiError(0, "Keine Verbindung zum ELW");

function starte(optionen?: SitzungOptionen) {
  let sitzung!: ReturnType<typeof useSitzung>;
  mount(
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
