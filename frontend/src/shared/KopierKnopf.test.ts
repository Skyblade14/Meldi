import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import KopierKnopf from "./KopierKnopf.vue";

const writeText = vi.fn();

beforeEach(() => {
  vi.useFakeTimers();
  writeText.mockReset().mockResolvedValue(undefined);
  Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
});
afterEach(() => vi.useRealTimers());

const knopf = (text = "  Feuer im Keller \n") => mount(KopierKnopf, { props: { text, feld: "Inhalt" } });

describe("KopierKnopf", () => {
  it("kopiert den Text ohne Rand-Leerraum und bestätigt kurz", async () => {
    const w = knopf();
    expect(w.attributes("aria-label")).toBe("Inhalt kopieren");
    await w.trigger("click");
    await flushPromises();
    expect(writeText).toHaveBeenCalledWith("Feuer im Keller");
    expect(w.classes()).toContain("kopiert");
    expect(w.get("[role=status]").text()).toBe("kopiert");
    vi.advanceTimersByTime(1500);
    await w.vm.$nextTick();
    expect(w.classes()).not.toContain("kopiert");
  });

  it("weicht ohne Clipboard-API auf execCommand aus", async () => {
    writeText.mockRejectedValue(new Error("nicht erlaubt"));
    const exec = vi.fn(() => true);
    document.execCommand = exec;
    const w = knopf();
    await w.trigger("click");
    await flushPromises();
    expect(exec).toHaveBeenCalledWith("copy");
    expect(w.classes()).toContain("kopiert");
    expect(document.querySelector("textarea")).toBeNull(); // Hilfsfeld wieder entfernt
  });

  it("zeigt einen Fehler, wenn beides scheitert", async () => {
    writeText.mockRejectedValue(new Error("nicht erlaubt"));
    document.execCommand = vi.fn(() => false);
    const w = knopf();
    await w.trigger("click");
    await flushPromises();
    expect(w.classes()).toContain("fehler");
    expect(w.attributes("title")).toBe("Kopieren nicht möglich");
  });

  it("öffnet beim Klick nichts darunter (Tabellenzeile)", async () => {
    const aussen = vi.fn();
    const w = mount({ components: { KopierKnopf }, template: '<div @click="aussen"><KopierKnopf text="x" feld="Nr." /></div>', methods: { aussen } });
    await w.get("button").trigger("click");
    expect(aussen).not.toHaveBeenCalled();
  });
});
