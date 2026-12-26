import { describe, expect, it } from "vitest";
import { bereinigeAn, bereinigeInhalt } from "./wieServer";

const zeichen = (von: number, bis: number) => Array.from({ length: bis - von + 1 }, (_, i) => String.fromCharCode(von + i));
/** Die Zeichen aus `_STEUERZEICHEN` in `backend/app/schemas/felder.py`. */
const STEUERZEICHEN = [...zeichen(0x00, 0x08), ...zeichen(0x0a, 0x1f), ...zeichen(0x7f, 0x9f), "\u2028", "\u2029"];

describe("bereinigeAn", () => {
  it("ersetzt jedes Steuerzeichen durch ein Leerzeichen", () => {
    for (const z of STEUERZEICHEN) expect(bereinigeAn(`a${z}b`), `U+${z.charCodeAt(0).toString(16)}`).toBe("a b");
  });

  it("macht aus einer Folge ein Leerzeichen", () => {
    expect(bereinigeAn("a\r\n\x00\u2028b")).toBe("a b");
  });

  it("lässt Tab, Umlaute, Emoji und geschützte Leerzeichen stehen", () => {
    const text = "EA\tBrand Übung ß 🚒 \xa0x";
    expect(bereinigeAn(text)).toBe(text);
  });

  it("entfernt die Ränder auch nach dem Ersetzen", () => {
    expect(bereinigeAn("\x00 ELW \u2028")).toBe("ELW");
  });
});

describe("bereinigeInhalt", () => {
  it("bleibt mehrzeilig", () => {
    expect(bereinigeInhalt("\n a\nb \n")).toBe("a\nb");
  });

  it("entfernt U+0085 am Rand, aber nicht in der Mitte", () => {
    expect(bereinigeInhalt("\x85 a\x85b \x85")).toBe("a\x85b");
  });
});
