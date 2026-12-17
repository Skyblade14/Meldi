import { createApp } from "vue";
import "@/shared/style.css";
import { uebernimmZugangAusAdresse } from "@/shared/zugang";
import App from "./App.vue";

uebernimmZugangAusAdresse(); // vor allem anderen: Der Code soll so kurz wie möglich in der Adressleiste stehen

createApp(App).mount("#app");

// Service Worker: Die Seite startet auch ohne Verbindung zum ELW. Nur im Build und nur mit vertrauenswürdigem HTTPS,
// sonst lehnt der Browser ab. Das ist kein Fehler, die Seite läuft dann wie bisher nur mit Verbindung.
if (import.meta.env.PROD && "serviceWorker" in navigator) {
  navigator.serviceWorker.register("/melder/sw.js", { scope: "/melder/" }).catch(() => undefined);
}
