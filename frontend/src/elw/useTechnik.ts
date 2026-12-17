import { computed, getCurrentScope, onScopeDispose, ref } from "vue";
import { api } from "@/shared/api";
import type { Technik, TechnikStufe } from "@/shared/types";

export const TECHNIK_TAKT_MS = 15_000;

/**
 * Fragt die Technik-Anzeige im Takt ab, solange der Aufrufer lebt (die ELW-Ansicht, nicht nur das Panel,
 * damit der Punkt am Knopf auch bei geschlossenem Panel stimmt).
 * Bei einem Fehler bleiben die letzten Daten stehen, die Stufe wird „unbekannt“.
 */
export function useTechnik(taktMs = TECHNIK_TAKT_MS) {
  const daten = ref<Technik | null>(null);
  const fehler = ref<string | null>(null);
  const laeuft = ref(false);
  const stufe = computed<TechnikStufe | "unbekannt">(() => (fehler.value || !daten.value ? "unbekannt" : daten.value.stufe));

  let timer: ReturnType<typeof setInterval> | undefined;
  let beendet = false;
  // Nur die jüngste Antwort zählt, sonst überholt eine späte alte Antwort „Jetzt prüfen“.
  let zaehler = 0;

  async function frage(frisch: boolean) {
    const nr = ++zaehler;
    laeuft.value = true;
    try {
      const antwort = await api.technik(frisch);
      if (beendet || nr !== zaehler) return;
      daten.value = antwort;
      fehler.value = null;
    } catch (e) {
      if (beendet || nr !== zaehler) return;
      fehler.value = e instanceof Error ? e.message : String(e);
    } finally {
      if (nr === zaehler) laeuft.value = false;
    }
  }

  const jetztPruefen = () => frage(true);

  function stoppe() {
    beendet = true;
    clearInterval(timer);
  }

  void frage(false);
  timer = setInterval(() => void frage(false), taktMs);
  if (getCurrentScope()) onScopeDispose(stoppe);

  return { daten, stufe, fehler, laeuft, jetztPruefen, stoppe };
}
