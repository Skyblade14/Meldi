/**
 * Vite-Plugin für den Service Worker der Melder-Seite: Beim Build schreibt es die Liste der Dateien, die die
 * Melder-Seite braucht, samt Kennung des Builds in `melder/sw.js` (Platzhalter in `src/melder/sw.ts`).
 */
import type { Plugin } from "vite";

export const SW_EINSTIEG = "melder/sw";
export const SW_DATEI = "melder/sw.js";
const HTML = "melder/index.html";
const SEITE = "/melder/";
const PLATZHALTER = /(["'`])__MELDI_BUILD__\1/;

/** Das, was das Plugin vom Bundle von Rollup braucht. */
export type Buendel = Record<
  string,
  | { type: "asset"; source: string | Uint8Array }
  | {
      type: "chunk";
      code: string;
      imports: string[];
      dynamicImports: string[];
      viteMetadata?: { importedCss?: Set<string>; importedAssets?: Set<string> };
    }
>;

/**
 * Pfade (mit führendem Schrägstrich) aller Dateien, die die Melder-Seite braucht: die Seite selbst, was sie im HTML
 * einbindet, dazu alles, was diese Skripte (auch erst später) importieren, samt CSS. Nichts von ELW, Beobachter
 * oder Start, was nicht tatsächlich gemeinsam genutzt wird.
 */
export function melderDateien(buendel: Buendel): string[] {
  const seite = buendel[HTML];
  if (!seite || seite.type !== "asset") throw new Error(`${HTML} fehlt im Build`);
  const html = typeof seite.source === "string" ? seite.source : new TextDecoder().decode(seite.source);

  const dateien = new Set<string>();
  const besuche = (name: string): void => {
    if (name === SW_DATEI || dateien.has(name)) return;
    dateien.add(name);
    const teil = buendel[name];
    if (teil?.type !== "chunk") return;
    for (const n of [...teil.imports, ...teil.dynamicImports]) besuche(n);
    for (const n of teil.viteMetadata?.importedCss ?? []) besuche(n);
    for (const n of teil.viteMetadata?.importedAssets ?? []) besuche(n);
  };
  for (const [, pfad] of html.matchAll(/\b(?:src|href)="\/([^"/][^"]*)"/g)) {
    besuche(pfad.split(/[?#]/)[0]);
  }
  dateien.delete(HTML);
  return [SEITE, ...[...dateien].sort().map((n) => `/${n}`)];
}

async function kennung(dateien: string[], buendel: Buendel): Promise<string> {
  // Die Dateinamen enthalten schon die Hashes ihres Inhalts, nur die Seite selbst nicht.
  const html = buendel[HTML];
  const text = [...dateien, html.type === "asset" ? String(html.source) : ""].join("\n");
  const summe = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return [...new Uint8Array(summe)]
    .slice(0, 6)
    .map((b) => b.toString(16).padStart(2, "0"))
    .join("");
}

export function swPlugin(): Plugin {
  return {
    name: "meldi-service-worker",
    apply: "build",
    enforce: "post", // erst nach `vite:build-html`: Erst dann liegt die gebaute Seite im Bundle
    generateBundle: {
      order: "post",
      async handler(_optionen, buendel) {
      const worker = (buendel as unknown as Buendel)[SW_DATEI];
      if (!worker || worker.type !== "chunk") throw new Error(`${SW_DATEI} fehlt im Build`);
      if (worker.imports.length || worker.dynamicImports.length) {
        throw new Error("Der Service Worker darf keine Module nachladen (er ist ein klassisches Skript)");
      }
      const alle = buendel as unknown as Buendel;
      const dateien = melderDateien(alle);
      const build = { hash: await kennung(dateien, alle), dateien };
      if (!PLATZHALTER.test(worker.code)) throw new Error("Platzhalter für den Build fehlt im Service Worker");
      worker.code = worker.code.replace(PLATZHALTER, () => JSON.stringify(build));
      },
    },
  };
}
