/**
 * Service Worker der Melder-Seite (Gültigkeitsbereich `/melder/`). Die Melder-Seite startet damit auch ohne
 * Verbindung zum ELW-Rechner. Was er wie beantwortet, steht in `sw-logik.ts`.
 *
 * Eigene Typen statt der Bibliothek `WebWorker`, damit der Rest des Frontends mit `DOM` geprüft werden kann.
 */
import { type Aktion, antworte, type Build, entscheide, installiere, raeumeAuf, type Umgebung } from "./sw-logik";

interface Ereignis {
  waitUntil(zusage: Promise<unknown>): void;
}
interface AbrufEreignis extends Ereignis {
  request: Request;
  respondWith(antwort: Promise<Response>): void;
}
interface WorkerUmfeld {
  location: Location;
  addEventListener(art: "install" | "activate", f: (e: Ereignis) => void): void;
  addEventListener(art: "fetch", f: (e: AbrufEreignis) => void): void;
}

// Der Platzhalter wird beim Build durch die Liste der Dateien der Melder-Seite ersetzt (`build/swPlugin.ts`).
const BUILD = "__MELDI_BUILD__" as unknown as Build;

const worker = self as unknown as WorkerUmfeld;
const umgebung: Umgebung = {
  caches: caches as unknown as Umgebung["caches"],
  holen: (anfrage) => fetch(anfrage),
  warte: (ms) => new Promise((fertig) => setTimeout(fertig, ms)),
};

worker.addEventListener("install", (e) => e.waitUntil(installiere(BUILD, umgebung))); // bewusst ohne skipWaiting
worker.addEventListener("activate", (e) => e.waitUntil(raeumeAuf(BUILD, umgebung)));
worker.addEventListener("fetch", (e) => {
  const aktion: Aktion | null = entscheide(e.request, BUILD, worker.location.origin);
  if (aktion) e.respondWith(antworte(aktion, e.request, BUILD, umgebung));
});
