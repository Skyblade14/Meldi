import { mount } from "@vue/test-utils";
import { describe, expect, it } from "vitest";
import type { Eintrag } from "./puffer";
import NichtUebermittelt from "./NichtUebermittelt.vue";

const blob = new Blob(["x"]);
const eintrag = (id: string, e: Partial<Eintrag> = {}): Eintrag => ({
  sende_id: id,
  zustand: "wartet",
  einsatz_uid: "u",
  absender: { name: "Max", funktion: "EA Brand" },
  an: "Einsatzleitung",
  inhalt: "Feuer im Keller",
  eingabe: {},
  aufnahmen: [],
  fotos: [],
  erfasst_at: "2026-12-17T14:32:00",
  abgesendet_at: "2026-12-17T14:35:00",
  aktualisiert_at: "",
  ...e,
});

const liste = (eintraege: Eintrag[]) => mount(NichtUebermittelt, { props: { eintraege } });
const zeilen = (w: ReturnType<typeof liste>) => w.findAll("[data-testid=puffer-eintrag]");
const knopf = (w: ReturnType<typeof liste>, text: string, i = 0) => zeilen(w)[i].findAll("button").find((b) => b.text() === text)!;

describe("Anzeige", () => {
  it("zeigt nichts ohne Einträge", () => {
    expect(liste([]).find("section").exists()).toBe(false);
  });

  it("zeigt einen Entwurf mit Zeit, Empfänger und Anzahl der Anhänge", () => {
    const a = { nr: 1, feld: "inhalt" as const, blob, spur: "roh" };
    const f = { blob };
    const w = liste([eintrag("a", { zustand: "entwurf", abgesendet_at: undefined, aufnahmen: [a], fotos: [f, f] })]);
    expect(zeilen(w)[0].attributes("data-zustand")).toBe("entwurf");
    expect(zeilen(w)[0].text()).toContain("Entwurf · aufgenommen 14:32:00 · an Einsatzleitung · 1 Aufnahme, 2 Fotos");
    expect(knopf(w, "Öffnen")).toBeTruthy();
    expect(knopf(w, "Löschen")).toBeTruthy();
  });

  it("zeigt einen nicht angekommenen Eintrag mit der Zeit der Aufnahme, nicht des Absendens", () => {
    const w = liste([eintrag("a")]);
    expect(zeilen(w)[0].text()).toContain("Nicht gesendet · aufgenommen 14:32:00 · an Einsatzleitung");
    expect(zeilen(w)[0].text()).not.toContain("14:35:00");
  });

  it("zeigt einen Entwurf, der schon abgesendet werden sollte, ebenso als nicht gesendet", () => {
    const w = liste([eintrag("a", { zustand: "entwurf" })]);
    expect(zeilen(w)[0].text()).toContain("Nicht gesendet · aufgenommen 14:32:00 · an Einsatzleitung");
  });

  it("erklärt, wie gesendet wird, und bietet kein „Jetzt senden“ an", () => {
    const w = liste([eintrag("a"), eintrag("b", { zustand: "entwurf" }), eintrag("c", { zustand: "fehler", fehler: "x" })]);
    expect(w.text()).toContain("Zum Senden öffnen, prüfen und absenden.");
    expect(w.findAll("button").some((b) => b.text() === "Jetzt senden")).toBe(false);
  });

  it("zeigt bei einem Fehler die Meldung des Servers", () => {
    const w = liste([eintrag("a", { zustand: "fehler", fehler: "Empfänger fehlt" })]);
    expect(zeilen(w)[0].text()).toContain("Nicht angenommen: Empfänger fehlt · aufgenommen 14:32:00");
  });

  it("zeigt den Hinweis eines Entwurfs", () => {
    const w = liste([eintrag("a", { zustand: "entwurf", hinweis: "Aufnahme 1 nicht erkannt, bitte prüfen" })]);
    expect(zeilen(w)[0].text()).toContain("Aufnahme 1 nicht erkannt, bitte prüfen");
  });
});

describe("Aktionen", () => {
  it("meldet Öffnen mit dem Eintrag", async () => {
    const w = liste([eintrag("a"), eintrag("b")]);
    await knopf(w, "Öffnen", 1).trigger("click");
    expect(w.emitted("oeffnen")![0][0]).toMatchObject({ sende_id: "b" });
  });

  it("sperrt Öffnen mit Grund, solange das Formular belegt ist", async () => {
    const w = mount(NichtUebermittelt, { props: { eintraege: [eintrag("a")], sperre: "Foto wird noch hochgeladen." } });
    expect(knopf(w, "Öffnen").attributes("disabled")).toBeDefined();
    expect(w.get("[data-testid=oeffnen-gesperrt]").text()).toContain("Foto wird noch hochgeladen.");
  });

  it("löscht erst nach der Rückfrage", async () => {
    const w = liste([eintrag("a")]);
    await knopf(w, "Löschen").trigger("click");
    expect(w.emitted("loeschen")).toBeUndefined();
    await knopf(w, "Abbrechen").trigger("click");
    expect(w.emitted("loeschen")).toBeUndefined();
    expect(knopf(w, "Öffnen")).toBeTruthy();
    await knopf(w, "Löschen").trigger("click");
    await knopf(w, "Ja, löschen").trigger("click");
    expect(w.emitted("loeschen")![0][0]).toMatchObject({ sende_id: "a" });
  });
});
