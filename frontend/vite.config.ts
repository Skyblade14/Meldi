import { fileURLToPath, URL } from "node:url";
import vue from "@vitejs/plugin-vue";
import { defineConfig } from "vitest/config";
import { SW_EINSTIEG, swPlugin } from "./build/swPlugin.ts";

const backend = process.env.MELDI_BACKEND ?? "http://127.0.0.1:8000";

export default defineConfig({
  plugins: [vue(), swPlugin()],
  resolve: { alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) } },
  build: {
    outDir: "dist",
    emptyOutDir: true,
    rollupOptions: {
      input: {
        start: fileURLToPath(new URL("./index.html", import.meta.url)),
        melder: fileURLToPath(new URL("./melder/index.html", import.meta.url)),
        elw: fileURLToPath(new URL("./elw/index.html", import.meta.url)),
        beobachter: fileURLToPath(new URL("./beobachter/index.html", import.meta.url)),
        verwaltung: fileURLToPath(new URL("./verwaltung/index.html", import.meta.url)),
        // Service Worker der Melder-Seite, unter festem Namen (`melder/sw.js`), sonst fände der Browser kein Update
        [SW_EINSTIEG]: fileURLToPath(new URL("./src/melder/sw.ts", import.meta.url)),
      },
      output: {
        entryFileNames: (chunk) => (chunk.name === SW_EINSTIEG ? "melder/sw.js" : "assets/[name]-[hash].js"),
      },
    },
  },
  test: {
    environment: "happy-dom",
    include: ["src/**/*.test.ts", "build/**/*.test.ts"],
    restoreMocks: true,
  },
  server: {
    host: "127.0.0.1",
    proxy: { "/api": { target: backend, ws: true } },
  },
});
