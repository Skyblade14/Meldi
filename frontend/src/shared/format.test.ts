import { describe, expect, it } from "vitest";
import { fmtBytes } from "./format";

describe("fmtBytes", () => {
  it("zeigt Bytes ohne Nachkommastelle", () => {
    expect(fmtBytes(0)).toBe("0 B");
    expect(fmtBytes(1023)).toBe("1023 B");
  });

  it("wechselt an den Grenzen die Einheit", () => {
    expect(fmtBytes(1024)).toBe("1,0 KB");
    expect(fmtBytes(1024 ** 2)).toBe("1,0 MB");
    expect(fmtBytes(1024 ** 3)).toBe("1,0 GB");
    expect(fmtBytes(1024 ** 4)).toBe("1,0 TB");
  });

  it("nimmt das deutsche Komma", () => {
    expect(fmtBytes(4.2 * 1024 ** 3)).toBe("4,2 GB");
    expect(fmtBytes(512 * 1024 ** 2)).toBe("512,0 MB");
    expect(fmtBytes(1.5 * 1024)).toBe("1,5 KB");
  });

  it("springt nicht auf 1024,0 der kleineren Einheit", () => {
    expect(fmtBytes(1024 ** 2 - 1)).toBe("1,0 MB");
    expect(fmtBytes(1024 ** 3 - 1)).toBe("1,0 GB");
  });

  it("zeigt – ohne Wert", () => {
    expect(fmtBytes(null)).toBe("–");
    expect(fmtBytes(NaN)).toBe("–");
  });
});
