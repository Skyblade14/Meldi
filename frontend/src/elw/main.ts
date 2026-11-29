import { createApp } from "vue";
import "@/shared/style.css";
import { uebernimmZugangAusAdresse } from "@/shared/zugang";
import App from "./App.vue";

uebernimmZugangAusAdresse(); // vor allem anderen: Der Code soll so kurz wie möglich in der Adressleiste stehen

createApp(App).mount("#app");
