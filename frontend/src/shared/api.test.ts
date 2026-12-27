import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api, ApiError, beiAbgelaufenerSitzung, beiEinsatzwechsel } from "./api";
import { setzeZugang } from "./zugang";

const antwort = (status: number, body?: unknown) =>
  new Response(body === undefined ? null : JSON.stringify(body), { status });

afterEach(() => {
  vi.useRealTimers();
  setzeZugang(null);
  beiAbgelaufenerSitzung(() => {});
  vi.unstubAllGlobals();
});

describe("Fehlerbehandlung", () => {
  it("meldet 401 zentral und wirft trotzdem", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(antwort(401, { detail: "Nicht angemeldet" })));
    const handler = vi.fn();
    beiAbgelaufenerSitzung(handler);
    await expect(api.nachrichten()).rejects.toMatchObject({ status: 401, message: "Nicht angemeldet" });
    expect(handler).toHaveBeenCalledOnce();
  });

  it("meldet andere Fehler nicht als abgelaufene Sitzung", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(antwort(503, { detail: "NAS weg" })));
    const handler = vi.fn();
    beiAbgelaufenerSitzung(handler);
    await expect(api.nachrichten()).rejects.toMatchObject({ status: 503, message: "NAS weg" });
    expect(handler).not.toHaveBeenCalled();
  });

  it("zeigt Validierungsfehler verständlich statt als JSON", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(antwort(422, { detail: [{ loc: ["body", "inhalt"], msg: "too long" }] })));
    await expect(api.me()).rejects.toThrow("Eingabe ungültig");
  });

  it("ohne Netz: Status 0 und deutscher Text", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
    const fehler = await api.me().catch((e) => e);
    expect(fehler).toBeInstanceOf(ApiError);
    expect(fehler).toMatchObject({ status: 0, message: "Keine Verbindung zum ELW" });
  });

  it("reicht die fehlenden IDs einer 409-Antwort am Fehler weiter", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(antwort(409, { detail: "1 Anhang fehlt", fehlende: ["a1", "b2"] })));
    const fehler = await api.sende({ an: "x", inhalt: "y", eingabe: {}, anhaenge: ["a1"], sende_id: "s" }).catch((e) => e);
    expect(fehler).toMatchObject({ status: 409, message: "1 Anhang fehlt", fehlende: ["a1", "b2"] });
  });

  it("kommt mit einer Fehlerantwort ohne JSON zurecht", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("<html>Bad Gateway</html>", { status: 502, statusText: "Bad Gateway" })));
    await expect(api.me()).rejects.toMatchObject({ status: 502, message: "Bad Gateway" });
  });
});

describe("Anfragen", () => {
  it("nutzt keinen Browser-Cache", async () => {
    const f = vi.fn().mockResolvedValue(antwort(200, []));
    vi.stubGlobal("fetch", f);
    await api.nachrichten({ nurEigene: true });
    expect(f.mock.calls[0][0]).toBe("/api/messages?nur_eigene=true");
    expect(f.mock.calls[0][1]).toMatchObject({ credentials: "same-origin", cache: "no-store" });
  });

  it("liefert bei 204 undefined", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(null, { status: 204 })));
    await expect(api.logout()).resolves.toBeUndefined();
  });

  it.each([
    ["audio/webm;codecs=opus", "aufnahme.webm"],
    ["audio/mp4", "aufnahme.m4a"],
    ["audio/ogg;codecs=opus", "aufnahme.ogg"],
  ])("benennt die Aufnahme nach dem Format: %s", async (typ, name) => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(antwort(200, {})));
    const anhaengen = vi.spyOn(FormData.prototype, "append");
    await api.transcribe(new Blob(["x"], { type: typ }), "inhalt");
    expect(anhaengen.mock.calls[0][2]).toBe(name);
  });
});

describe("Sende-ID bei Uploads", () => {
  const felder = () =>
    Object.fromEntries(
      vi.mocked(fetch).mock.calls[0][1]!.body instanceof FormData ? [...(vi.mocked(fetch).mock.calls[0][1]!.body as FormData).entries()] : [],
    );

  it("schickt sie bei der Erkennung mit", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(antwort(200, {})));
    await api.transcribe(new Blob(["x"]), "inhalt", "roh", "sende-id-0001");
    expect(felder()).toMatchObject({ field: "inhalt", sende_id: "sende-id-0001" });
  });

  it("schickt sie beim Foto mit", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(antwort(201, {})));
    await api.ladeFotoHoch({ blob: new Blob(["x"]) }, "sende-id-0001");
    expect(felder()).toMatchObject({ sende_id: "sende-id-0001" });
  });

  it("lässt das Feld ohne Sende-ID weg", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(antwort(200, {})));
    await api.transcribe(new Blob(["x"]), "inhalt");
    expect(felder()).not.toHaveProperty("sende_id");
  });
});

describe("Zugang", () => {
  it("schickt den Code beim Login im Body mit", async () => {
    const f = vi.fn().mockResolvedValue(antwort(200, {}));
    vi.stubGlobal("fetch", f);
    await api.login("Max", "melder", "EA Brand", "code123");
    expect(JSON.parse(f.mock.calls[0][1].body)).toEqual({ name: "Max", rolle: "melder", funktion: "EA Brand", zugang: "code123" });
  });

  it("schickt das ELW-Passwort im Body mit, ohne Code", async () => {
    const f = vi.fn().mockResolvedValue(antwort(200, {}));
    vi.stubGlobal("fetch", f);
    setzeZugang("code123");
    await api.loginMitPasswort("Erika", "ELW", "Löschzug-Geheim 2026");
    expect(f.mock.calls[0][0]).toBe("/api/auth/login");
    expect(f.mock.calls[0][1].method).toBe("POST");
    expect(JSON.parse(f.mock.calls[0][1].body)).toEqual({
      name: "Erika",
      rolle: "elw",
      funktion: "ELW",
      passwort: "Löschzug-Geheim 2026",
    });
  });

  it("schickt den Code für die Funktionen als Header, nie in der Adresse", async () => {
    const f = vi.fn().mockResolvedValue(antwort(200, []));
    vi.stubGlobal("fetch", f);
    setzeZugang("code123");
    await api.funktionen();
    expect(f.mock.calls[0][0]).toBe("/api/auth/funktionen");
    expect(f.mock.calls[0][1].headers).toEqual({ "X-Meldi-Zugang": "code123" });
  });

  it("ohne Code kein Header", async () => {
    const f = vi.fn().mockResolvedValue(antwort(200, []));
    vi.stubGlobal("fetch", f);
    await api.funktionen();
    expect(f.mock.calls[0][1].headers).toBeUndefined();
  });

  it("ein abgelehnter Code ist keine abgelaufene Sitzung", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(antwort(403, { detail: "Zugangscode ungültig" })));
    const handler = vi.fn();
    beiAbgelaufenerSitzung(handler);
    await expect(api.login("Max", "melder", "EA Brand", "alt")).rejects.toMatchObject({ status: 403 });
    expect(handler).not.toHaveBeenCalled();
  });

  it("QR-Adresse mit Stand für ein neues Bild nach dem Ersetzen", () => {
    expect(api.qrUrl("melder")).toBe("/api/zugang/melder/qr.svg");
    expect(api.qrUrl("elw", "2026-11-29T10:00:00+00:00")).toBe("/api/zugang/elw/qr.svg?stand=2026-11-29T10%3A00%3A00%2B00%3A00");
  });
});

describe("Zeitüberschreitung", () => {
  /** fetch, das nie antwortet, sondern nur auf den Abbruch reagiert. */
  const haengt = () =>
    vi.fn((_url: string, init: RequestInit) => new Promise<Response>((_, reject) => {
      init.signal?.addEventListener("abort", () => reject(new DOMException("aborted", "AbortError")));
    }));

  it("bricht JSON-Anfragen nach 20 s ab und meldet Status 0", async () => {
    vi.useFakeTimers();
    vi.stubGlobal("fetch", haengt());
    const ergebnis = api.nachrichten().catch((e) => e);
    await vi.advanceTimersByTimeAsync(19_999);
    expect(await Promise.race([ergebnis, "offen"])).toBe("offen");
    await vi.advanceTimersByTimeAsync(1);
    const fehler = await ergebnis;
    expect(fehler).toBeInstanceOf(ApiError);
    expect(fehler).toMatchObject({ status: 0, message: "Zeitüberschreitung, keine Antwort vom ELW" });
  });

  it("gibt Erkennung und Foto-Upload 60 s", async () => {
    vi.useFakeTimers();
    vi.stubGlobal("fetch", haengt());
    const erkennung = api.transcribe(new Blob(["x"], { type: "audio/webm" }), "inhalt").catch((e) => e);
    const foto = api.ladeFotoHoch({ blob: new Blob(["x"]) }).catch((e) => e);
    await vi.advanceTimersByTimeAsync(59_999);
    expect(await Promise.race([erkennung, foto, "offen"])).toBe("offen");
    await vi.advanceTimersByTimeAsync(1);
    expect(await erkennung).toMatchObject({ status: 0, message: "Zeitüberschreitung, keine Antwort vom ELW" });
    expect(await foto).toMatchObject({ status: 0 });
  });

  it("der Verbindungstest gibt nach 5 s auf", async () => {
    vi.useFakeTimers();
    vi.stubGlobal("fetch", haengt());
    const ergebnis = api.health().catch((e) => e);
    await vi.advanceTimersByTimeAsync(5_000);
    expect(await ergebnis).toMatchObject({ status: 0 });
  });

  it("bricht auch ab, wenn nur der Body hängt", async () => {
    vi.useFakeTimers();
    // Wie im Browser: Der Abbruch lässt auch das Lesen des Bodys scheitern.
    vi.stubGlobal(
      "fetch",
      vi.fn(async (_url: string, init: RequestInit) => ({
        ok: true,
        status: 200,
        json: () =>
          new Promise<never>((_, reject) => {
            init.signal?.addEventListener("abort", () => reject(new DOMException("aborted", "AbortError")));
          }),
      }) as unknown as Response),
    );
    const ergebnis = api.nachrichten().catch((e) => e);
    await vi.advanceTimersByTimeAsync(20_000);
    expect(await ergebnis).toMatchObject({ status: 0, message: "Zeitüberschreitung, keine Antwort vom ELW" });
  });

  it("räumt den Timer nach einer Antwort auf", async () => {
    vi.useFakeTimers();
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(antwort(200, [])));
    await api.nachrichten();
    expect(vi.getTimerCount()).toBe(0);
  });

  it("schickt ein Abbruch-Signal mit", async () => {
    const f = vi.fn().mockResolvedValue(antwort(200, []));
    vi.stubGlobal("fetch", f);
    await api.nachrichten();
    expect(f.mock.calls[0][1].signal).toBeInstanceOf(AbortSignal);
  });
});

describe("Einsatzwechsel", () => {
  const me = (uid: string) => ({ name: "Erika", rolle: "elw", funktion: "ELW", einsatz: "Brand", einsatz_uid: uid });
  const wechsel = vi.fn();
  /** Antwortet auf jede Anfrage mit `body`, gibt die Header der letzten Anfrage zurück. */
  const server = (status: number, body?: unknown) => {
    const f = vi.fn(async () => antwort(status, body));
    vi.stubGlobal("fetch", f);
    return () => ((f.mock.lastCall as unknown as [string, RequestInit])[1].headers ?? {}) as Record<string, string>;
  };

  beforeEach(async () => {
    wechsel.mockReset();
    beiEinsatzwechsel(wechsel);
    server(200, me("einsatz-a"));
    await api.login("Erika", "elw", "ELW", "code123"); // überschreibt, was frühere Tests gemerkt haben
  });

  it("nennt nach der Anmeldung den Einsatz bei jeder Anfrage und behält andere Header", async () => {
    let header = server(200, []);
    await api.nachrichten();
    expect(header()).toEqual({ "X-Meldi-Einsatz": "einsatz-a" });
    await api.sende({ an: "ELW", inhalt: "x", eingabe: {}, anhaenge: [], sende_id: "s" });
    expect(header()).toEqual({ "Content-Type": "application/json", "X-Meldi-Einsatz": "einsatz-a" });
    header = server(201, {});
    await api.ladeFotoHoch({ blob: new Blob(["x"]) });
    expect(header()).toEqual({ "X-Meldi-Einsatz": "einsatz-a" });
  });

  it("merkt sich den Einsatz auch aus `me` und der Anmeldung per Passwort", async () => {
    server(200, me("einsatz-b"));
    await api.loginMitPasswort("Erika", "ELW", "geheim");
    await api.me();
    const header = server(200, []);
    await api.nachrichten();
    expect(header()).toEqual({ "X-Meldi-Einsatz": "einsatz-b" });
    expect(wechsel).not.toHaveBeenCalled();
  });

  it.each<[string, () => Promise<unknown>]>([
    ["me", () => api.me()],
    ["login", () => api.login("Erika", "elw", "ELW", "code123")],
    ["loginMitPasswort", () => api.loginMitPasswort("Erika", "ELW", "geheim")],
    ["health", () => api.health()],
    ["verwaltung.status", () => api.verwaltung.status()],
    ["verwaltung.beenden", () => api.verwaltung.beenden()],
  ])("%s nennt keinen Einsatz", async (_name, anfrage) => {
    const header = server(200, me("einsatz-a"));
    await anfrage();
    expect(header()).not.toHaveProperty("X-Meldi-Einsatz");
  });

  it("412 meldet den Wechsel, nicht eine abgelaufene Sitzung", async () => {
    const abgelaufen = vi.fn();
    beiAbgelaufenerSitzung(abgelaufen);
    server(412, { detail: "Der Einsatz wurde gewechselt. Die Seite lädt neu." });
    await expect(api.nachrichten()).rejects.toMatchObject({ status: 412, message: "Der Einsatz wurde gewechselt. Die Seite lädt neu." });
    expect(wechsel).toHaveBeenCalledOnce();
    expect(abgelaufen).not.toHaveBeenCalled();
  });

  it("andere Fehler melden keinen Wechsel", async () => {
    server(409, { detail: "x" });
    await expect(api.nachrichten()).rejects.toMatchObject({ status: 409 });
    expect(wechsel).not.toHaveBeenCalled();
  });

  it("ein anderer Einsatz als der gemerkte meldet den Wechsel", async () => {
    server(200, me("einsatz-b"));
    await expect(api.me()).rejects.toMatchObject({ status: 412 });
    await expect(api.me()).rejects.toMatchObject({ status: 412 });
    expect(wechsel).toHaveBeenCalledTimes(2);
  });

  it("eine neue Anmeldung in einem anderen Einsatz ist kein Wechsel", async () => {
    server(200, me("einsatz-b"));
    await expect(api.login("Erika", "elw", "ELW", "neu")).resolves.toMatchObject({ einsatz_uid: "einsatz-b" });
    await expect(api.me()).resolves.toMatchObject({ einsatz_uid: "einsatz-b" });
    expect(wechsel).not.toHaveBeenCalled();
  });
});

describe("Verwaltung", () => {
  it.each<[string, () => Promise<unknown>, string, string, unknown]>([
    ["anmelden", () => api.verwaltung.anmelden("Erika", "S2", "geheim"), "POST", "/api/verwaltung/anmelden", { name: "Erika", funktion: "S2", passwort: "geheim" }],
    ["abmelden", () => api.verwaltung.abmelden(), "POST", "/api/verwaltung/abmelden", undefined],
    ["einsaetze", () => api.verwaltung.einsaetze(), "GET", "/api/verwaltung/einsaetze", undefined],
    ["anlegen", () => api.verwaltung.anlegen("Brand", true), "POST", "/api/verwaltung/einsaetze", { bezeichnung: "Brand", lokal: true }],
    ["fortsetzen", () => api.verwaltung.fortsetzen("abc", true, false), "POST", "/api/verwaltung/einsaetze/abc/fortsetzen", { neuer_ordner: true, lokal: false }],
    ["beenden", () => api.verwaltung.beenden(), "POST", "/api/verwaltung/beenden", undefined],
  ])("%s", async (_name, anfrage, methode, pfad, body) => {
    const f = vi.fn().mockResolvedValue(antwort(200, {}));
    vi.stubGlobal("fetch", f);
    await anfrage();
    const [url, init] = f.mock.calls[0];
    expect([url, init.method ?? "GET"]).toEqual([pfad, methode]);
    expect(init.body === undefined ? undefined : JSON.parse(init.body)).toEqual(body);
  });
});
