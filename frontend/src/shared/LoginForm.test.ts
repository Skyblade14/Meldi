import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, api } from "./api";
import LoginForm from "./LoginForm.vue";
import type { Me, Rolle } from "./types";
import { setzeZugang } from "./zugang";

const PASSWORT = "Löschzug-Geheim 2026";
const me: Me = { name: "Erika", rolle: "elw", funktion: "S2", einsatz: "Test", einsatz_uid: "a".repeat(32) };

const zeige = async (rolle: Rolle, code: string | null = null) => {
  setzeZugang(code);
  const w = mount(LoginForm, { props: { titel: "Anmeldung", rolle, standardFunktion: "ELW" } });
  await flushPromises();
  return w;
};
type Formular = Awaited<ReturnType<typeof zeige>>;
const feld = (w: Formular) => w.find<HTMLInputElement>('[data-testid="elw-passwort"]');
const absenden = async (w: Formular) => {
  await w.get("form").trigger("submit");
  await flushPromises();
};

describe("LoginForm.vue", () => {
  beforeEach(() => {
    vi.spyOn(api, "funktionen").mockResolvedValue([]);
  });
  afterEach(() => {
    vi.restoreAllMocks();
    setzeZugang(null);
  });

  it("ELW ohne Code: Formular mit Passwortfeld, nie der Hinweis auf den QR-Code", async () => {
    const login = vi.spyOn(api, "login");
    const mitPasswort = vi.spyOn(api, "loginMitPasswort").mockResolvedValue(me);
    const w = await zeige("elw");
    expect(w.find('[data-testid="zugang-fehlt"]').exists()).toBe(false);
    expect(feld(w).attributes()).toMatchObject({ type: "password", autocomplete: "off" });
    await w.get('input[autocomplete="name"]').setValue("Erika");
    await w.get("input[list]").setValue("S2");
    await feld(w).setValue(PASSWORT);
    await absenden(w);
    expect(mitPasswort).toHaveBeenCalledExactlyOnceWith("Erika", "S2", PASSWORT);
    expect(login).not.toHaveBeenCalled();
    expect(w.emitted("angemeldet")).toEqual([[me]]);
    expect(feld(w).element.value).toBe("");
  });

  it("ELW ohne Code: Der Hinweis führt zum Startfenster oder zur Verwaltung, je nach Betrieb", async () => {
    const w = await zeige("elw");
    expect(w.text()).toContain("im Startfenster „Im Browser öffnen“ wählen");
    expect(w.find('a[href="/verwaltung/"]').exists()).toBe(false);
    await w.setProps({ verwaltung: true });
    expect(w.text()).toContain("Läuft noch kein Einsatz? Unter „Einsätze“ starten.");
    expect(w.get('a[href="/verwaltung/"]').text()).toBe("Einsätze");
    expect(w.text()).not.toContain("Startfenster");
  });

  it("ELW mit Code: ohne Passwortfeld wie bisher", async () => {
    const login = vi.spyOn(api, "login").mockResolvedValue(me);
    const w = await zeige("elw", "code123");
    expect(feld(w).exists()).toBe(false);
    await w.get('input[autocomplete="name"]').setValue("Erika");
    await absenden(w);
    expect(login).toHaveBeenCalledExactlyOnceWith("Erika", "elw", "ELW", "code123");
  });

  it.each([403, 429, 0])("Fehler %i der Passwort-Anmeldung leert nur das Passwort", async (status) => {
    vi.spyOn(api, "loginMitPasswort").mockRejectedValue(new ApiError(status, "Das geht so nicht."));
    const w = await zeige("elw");
    await w.get('input[autocomplete="name"]').setValue("Erika");
    await feld(w).setValue(PASSWORT);
    await absenden(w);
    expect(w.findAll(".fehler").map((p) => p.text())).toEqual(["Das geht so nicht."]);
    expect(feld(w).element.value).toBe("");
    expect(w.get<HTMLInputElement>('input[autocomplete="name"]').element.value).toBe("Erika");
    expect(w.get<HTMLInputElement>("input[list]").element.value).toBe("ELW");
    expect(w.get("button.primary").attributes("disabled")).toBeUndefined();
    expect(w.emitted("angemeldet")).toBeUndefined();
  });

  it("abgelehnter Code am ELW: Fehler und Passwortfeld, ein neuer Code nimmt beides wieder weg", async () => {
    vi.spyOn(api, "login").mockRejectedValue(new ApiError(403, "Dieser QR-Code gilt nicht für diese Ansicht."));
    const w = await zeige("elw", "melder-code");
    await absenden(w);
    expect(w.get(".fehler").text()).toBe("Dieser QR-Code gilt nicht für diese Ansicht.");
    await feld(w).setValue(PASSWORT);
    setzeZugang("neuer-code");
    await flushPromises();
    expect(feld(w).exists()).toBe(false);
    expect(w.find(".fehler").exists()).toBe(false);
    setzeZugang(null);
    await flushPromises();
    expect(feld(w).element.value).toBe(""); // die alte Eingabe ist vergessen
  });

  it.each<Rolle>(["melder", "beobachter"])("%s ohne Code: nur der Hinweis, nie ein Passwortfeld", async (rolle) => {
    const w = await zeige(rolle);
    expect(w.get('[data-testid="zugang-fehlt"]').text()).toContain("Bitte den QR-Code im ELW scannen");
    expect(w.find("form").exists()).toBe(false);
    expect(feld(w).exists()).toBe(false);
  });

  it.each<Rolle>(["melder", "beobachter"])("%s mit abgelehntem Code: wieder der Hinweis mit dem Fehler", async (rolle) => {
    vi.spyOn(api, "login").mockRejectedValue(new ApiError(403, "Zugangscode ungültig"));
    const w = await zeige(rolle, "alt");
    expect(feld(w).exists()).toBe(false);
    await absenden(w);
    expect(w.get('[data-testid="zugang-fehlt"] .fehler').text()).toBe("Zugangscode ungültig");
    expect(feld(w).exists()).toBe(false);
  });
});
