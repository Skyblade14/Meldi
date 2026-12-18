import { afterEach, describe, expect, it } from "vitest";
import { setzeZugang, uebernimmZugangAusAdresse, zugang } from "./zugang";

afterEach(() => {
  setzeZugang(null);
  history.replaceState(null, "", "/");
});

describe("Zugangscode aus der Adresse", () => {
  // Als erster Test: Das Modul meldet den Lauscher nur beim ersten Aufruf an. So prüfen die Mutationstests (Stryker)
  // die Anmeldung mit diesem Test und nicht nur mit einem, der gar keinen Scan auslöst.
  it("übernimmt einen neuen Code ohne Neuladen", () => {
    history.replaceState(null, "", "/melder/");
    uebernimmZugangAusAdresse();
    location.hash = "#z=neu";
    window.dispatchEvent(new HashChangeEvent("hashchange"));
    expect(zugang()).toBe("neu");
    expect(location.hash).toBe("");
  });

  it("liest den Code und entfernt das Fragment", () => {
    history.replaceState(null, "", "/melder/?audio=roh#z=abc_-123");
    uebernimmZugangAusAdresse();
    expect(zugang()).toBe("abc_-123");
    expect(location.pathname + location.search + location.hash).toBe("/melder/?audio=roh");
  });

  it("legt nichts im Browser-Speicher ab", () => {
    localStorage.clear();
    sessionStorage.clear();
    history.replaceState(null, "", "/elw/#z=geheim");
    uebernimmZugangAusAdresse();
    expect(localStorage.length + sessionStorage.length).toBe(0);
  });

  it("ohne Fragment bleibt ein vorhandener Code im Speicher", () => {
    setzeZugang("vorher");
    history.replaceState(null, "", "/melder/#anders");
    uebernimmZugangAusAdresse();
    expect(zugang()).toBe("vorher");
    expect(location.hash).toBe("#anders");
  });

  it("leerer Code zählt als kein Code", () => {
    history.replaceState(null, "", "/melder/#z=");
    uebernimmZugangAusAdresse();
    expect(zugang()).toBeNull();
    expect(location.hash).toBe("");
  });
});
