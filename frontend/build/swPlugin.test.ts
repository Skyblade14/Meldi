import { describe, expect, it } from "vitest";
import { type Buendel, melderDateien, swPlugin } from "./swPlugin";

const HTML = `<!doctype html><html><head>
<script type="module" crossorigin src="/assets/melder-M.js"></script>
<link rel="modulepreload" crossorigin href="/assets/helfer-H.js">
<link rel="stylesheet" crossorigin href="/assets/melder-M.css">
</head><body></body></html>`;

function chunk(imports: string[] = [], extra: Partial<Extract<Buendel[string], { type: "chunk" }>> = {}): Buendel[string] {
  return { type: "chunk", code: "", imports, dynamicImports: [], ...extra };
}

function buendel(): Buendel {
  return {
    "melder/index.html": { type: "asset", source: HTML },
    "assets/melder-M.js": chunk(["assets/helfer-H.js", "assets/geteilt-G.js"], {
      dynamicImports: ["assets/foto-F.js"],
      viteMetadata: { importedCss: new Set(["assets/melder-M.css"]) },
    }),
    "assets/helfer-H.js": chunk(),
    "assets/geteilt-G.js": chunk(["assets/helfer-H.js"], { viteMetadata: { importedCss: new Set(["assets/geteilt-G.css"]) } }),
    "assets/foto-F.js": chunk(),
    "assets/melder-M.css": { type: "asset", source: "" },
    "assets/geteilt-G.css": { type: "asset", source: "" },
    // Gehört zu ELW und Beobachter, nicht zur Melder-Seite
    "elw/index.html": { type: "asset", source: '<script type="module" src="/assets/elw-E.js"></script>' },
    "assets/elw-E.js": chunk(["assets/helfer-H.js", "assets/detail-D.js"]),
    "assets/detail-D.js": chunk(),
    "beobachter/index.html": { type: "asset", source: '<script type="module" src="/assets/beo-B.js"></script>' },
    "assets/beo-B.js": chunk(),
    "melder/sw.js": chunk(),
  };
}

describe("melderDateien", () => {
  it("enthält die Seite, ihre Skripte, importierte und nachgeladene Chunks und das CSS", () => {
    expect(melderDateien(buendel())).toEqual([
      "/melder/",
      "/assets/foto-F.js",
      "/assets/geteilt-G.css",
      "/assets/geteilt-G.js",
      "/assets/helfer-H.js",
      "/assets/melder-M.css",
      "/assets/melder-M.js",
    ]);
  });

  it("enthält nichts von ELW oder Beobachter, nichts unter /api/ und den Worker nicht selbst", () => {
    const liste = melderDateien(buendel());
    expect(liste.filter((p) => /elw|beo|detail|api|sw\.js/.test(p))).toEqual([]);
    expect(liste.every((p) => p.startsWith("/melder/") || p.startsWith("/assets/"))).toBe(true);
  });

  it("nimmt Dateien aus public/ mit, die die Seite einbindet", () => {
    const b = buendel();
    b["melder/index.html"] = { type: "asset", source: `${HTML}<link rel="icon" href="/icon.svg">` };
    expect(melderDateien(b)).toContain("/icon.svg");
  });

  it("scheitert ohne gebaute Seite", () => {
    expect(() => melderDateien({})).toThrow("melder/index.html");
  });
});

describe("swPlugin", () => {
  type Hook = { handler: (o: unknown, b: Buendel) => Promise<void> };
  const erzeuge = () => (swPlugin().generateBundle as unknown as Hook).handler;

  it("schreibt Liste und Kennung in den Worker", async () => {
    const b = buendel();
    (b["melder/sw.js"] as { code: string }).code = 'var a=`__MELDI_BUILD__`,b=1;';
    await erzeuge()({}, b);
    const code = (b["melder/sw.js"] as { code: string }).code;
    const treffer = /^var a=(\{.*\}),b=1;$/.exec(code);
    const eingebaut = JSON.parse(treffer![1]);
    expect(eingebaut.hash).toMatch(/^[0-9a-f]{12}$/);
    expect(eingebaut.dateien).toEqual(melderDateien(buendel()));
  });

  it("die Kennung ändert sich mit dem Inhalt der Seite", async () => {
    const hashes: string[] = [];
    for (const html of [HTML, `${HTML}<!-- neu -->`]) {
      const b = buendel();
      b["melder/index.html"] = { type: "asset", source: html };
      (b["melder/sw.js"] as { code: string }).code = 'var a="__MELDI_BUILD__";';
      await erzeuge()({}, b);
      hashes.push(JSON.parse(/=(\{.*\});/.exec((b["melder/sw.js"] as { code: string }).code)![1]).hash);
    }
    expect(hashes[0]).not.toBe(hashes[1]);
  });

  it("scheitert, wenn der Worker Module nachlädt oder der Platzhalter fehlt", async () => {
    const mitImport = buendel();
    mitImport["melder/sw.js"] = chunk(["assets/helfer-H.js"], { code: '"__MELDI_BUILD__"' });
    await expect(erzeuge()({}, mitImport)).rejects.toThrow("Module");
    const ohne = buendel();
    await expect(erzeuge()({}, ohne)).rejects.toThrow("Platzhalter");
  });
});
