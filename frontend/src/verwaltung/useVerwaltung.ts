import { computed, onMounted, onUnmounted, ref } from "vue";
import { api, ApiError, beiAbgelaufenerSitzung } from "@/shared/api";
import type { Einsaetze, Wechsel } from "@/shared/types";

export const ABFRAGE_MS = 1_000;
export const FRIST_MS = 120_000;
/** Solange Meldi auf den Einsatzordner wartet: Danach startet der Server von selbst mit dem Einsatz neu. */
export const ORDNER_ABFRAGE_MS = 5_000;
export const KEINE_ANTWORT = "Der Server antwortet nicht. Bitte am Server prüfen (server.log).";

const text = (e: unknown) => (e instanceof Error ? e.message : String(e));

/**
 * Einsätze verwalten. Für jeden Wechsel startet der Server neu, die Seite wartet darauf und geht dann zur ELW-Ansicht.
 * `gehe` öffnet eine andere Seite, in Tests ersetzbar.
 */
export function useVerwaltung(gehe: (pfad: string) => void = (pfad) => location.assign(pfad)) {
  const phase = ref<"laedt" | "fehler" | "aus" | "anmeldung" | "liste" | "wechsel">("laedt");
  const daten = ref<Einsaetze | null>(null);
  const fehler = ref<string | null>(null);
  /** Der neue Server kam nicht innerhalb der Frist. */
  const haengt = ref(false);
  const laufender = computed(() => daten.value?.einsaetze.find((e) => e.kennung === daten.value?.aktiv) ?? null);
  let verlassen = false;

  beiAbgelaufenerSitzung(() => {
    if (phase.value === "liste") fehler.value = "Anmeldung abgelaufen. Bitte neu anmelden.";
    daten.value = null;
    phase.value = "anmeldung";
  });

  async function ladeListe() {
    daten.value = await api.verwaltung.einsaetze();
    phase.value = "liste";
  }

  /** Vor jeder Aktion: Inzwischen kann ein anderer Einsatz laufen, etwa von einem anderen ELW-Platz gestartet. */
  async function aktualisiere(): Promise<boolean> {
    fehler.value = null;
    try {
      await ladeListe();
      return true;
    } catch (e) {
      if (!(e instanceof ApiError && e.status === 401)) fehler.value = text(e);
      return false;
    }
  }

  async function pruefeOrdner() {
    if (phase.value !== "liste" || daten.value?.hinweis !== "ordner_fehlt") return;
    const { start_id } = daten.value;
    try {
      const status = await api.verwaltung.status();
      if (status.start_id !== start_id && phase.value === "liste") await lade();
    } catch {
      // Der Server startet gerade neu, der nächste Versuch kommt gleich.
    }
  }

  /** Erst `status`: `einsaetze` ohne Anmeldung ergäbe 401, und das gälte als abgelaufene Sitzung. */
  async function lade() {
    fehler.value = null;
    try {
      const status = await api.verwaltung.status();
      if (!status.aktiv) phase.value = "aus";
      else if (status.angemeldet) await ladeListe();
      else phase.value = "anmeldung";
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) return;
      fehler.value = text(e);
      phase.value = "fehler";
    }
  }

  async function anmelden(name: string, funktion: string, passwort: string) {
    fehler.value = null;
    try {
      await api.verwaltung.anmelden(name, funktion, passwort);
    } catch (e) {
      fehler.value = text(e);
      return;
    }
    await lade();
  }

  async function abmelden() {
    fehler.value = null;
    try {
      await api.verwaltung.abmelden();
    } catch (e) {
      fehler.value = text(e);
      return;
    }
    daten.value = null;
    phase.value = "anmeldung";
  }

  async function wechsle(anfrage: () => Promise<Wechsel>) {
    fehler.value = null;
    haengt.value = false;
    phase.value = "wechsel";
    let wechsel: Wechsel;
    try {
      wechsel = await anfrage();
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) return;
      // Der Stand kann sich geändert haben, etwa durch einen Wechsel an einem anderen Platz
      await lade();
      fehler.value ??= text(e);
      return;
    }
    await warteAufNeustart(wechsel);
  }

  async function warteAufNeustart({ kennung, start_id }: Wechsel) {
    const ende = Date.now() + FRIST_MS;
    while (!verlassen) {
      await new Promise((weiter) => setTimeout(weiter, ABFRAGE_MS));
      try {
        const status = await api.verwaltung.status();
        if (status.start_id !== start_id) {
          if (!status.angemeldet) {
            phase.value = "anmeldung";
            return;
          }
          const neu = await api.verwaltung.einsaetze();
          daten.value = neu;
          if (kennung !== null && neu.aktiv === kennung) gehe("/elw/");
          else phase.value = "liste"; // beendet, oder der Einsatz ließ sich nicht starten: Der Hinweis steht in `daten`
          return;
        }
      } catch {
        if (phase.value !== "wechsel") return; // 401: `beiAbgelaufenerSitzung` zeigt schon die Anmeldung
        // Sonst ist der neue Server noch nicht da.
      }
      if (Date.now() >= ende) haengt.value = true; // weiter abfragen: Vielleicht kommt er noch
    }
  }

  const lokal = () => daten.value?.hauptordner.erreichbar === false;

  const ordnerTimer = setInterval(() => void pruefeOrdner(), ORDNER_ABFRAGE_MS);
  onMounted(lade);
  onUnmounted(() => {
    verlassen = true;
    clearInterval(ordnerTimer);
  });

  return {
    phase,
    daten,
    fehler,
    haengt,
    laufender,
    lade,
    aktualisiere,
    anmelden,
    abmelden,
    anlegen: (bezeichnung: string) => {
      const l = lokal();
      return wechsle(() => api.verwaltung.anlegen(bezeichnung, l));
    },
    fortsetzen: (kennung: string, neuerOrdner: boolean) => {
      const l = neuerOrdner && lokal();
      return wechsle(() => api.verwaltung.fortsetzen(kennung, neuerOrdner, l));
    },
    beenden: () => wechsle(() => api.verwaltung.beenden()),
  };
}
