import { onMounted, onUnmounted, ref } from "vue";
import { api, ApiError, beiAbgelaufenerSitzung } from "./api";
import type { Me } from "./types";

export interface SitzungOptionen {
  /**
   * Läuft vor der Prüfung der Anmeldung, z. B. um eine beim Abmelden ohne Verbindung liegen gebliebene Serversitzung zu
   * beenden, bevor `me` sie wiederfindet. Fehler werden ignoriert.
   */
  vorLaden?: () => Promise<void>;
  /** Wartezeit auf `GET /api/auth/me` beim Start in ms. Ohne Angabe die übliche für JSON. */
  zeitMs?: number;
  /**
   * Nur die Melder-Seite: Antwortet der ELW beim Start nicht (Status 0), liefert dies die letzte Anmeldung aus dem
   * Offline-Puffer. Die Ansicht gilt dann als `offline` und wartet auf `pruefeAnmeldung()`. ELW und Beobachter geben
   * nichts an und zeigen ohne Verbindung den Login. Liefert `null`, wenn es keine (gültige) Anmeldung gibt, z. B. nach
   * dem Abmelden ohne Verbindung.
   */
  offlineAnmeldung?: () => Promise<Me | null>;
}

/** So oft fragt die Ansicht nach, solange der Server auf den Einsatzordner wartet. */
export const WARTE_MS = 5_000;

export const NICHT_BEREIT = "Meldi antwortet gerade nicht. Die Seite versucht es von selbst weiter.";

/**
 * Der Server kann noch nicht sagen, ob die Sitzung gilt: keine Antwort (0), er wartet auf den Einsatzordner (503), oder er
 * startet gerade neu und der Reverse Proxy antwortet an seiner Stelle (502, 504).
 */
const unentschieden = (e: unknown): e is ApiError => e instanceof ApiError && [0, 502, 503, 504].includes(e.status);

/** Anmeldung einer Ansicht. Läuft sie ab, wechselt die Ansicht von selbst zum Login, egal bei welcher Anfrage. */
export function useSitzung(optionen: SitzungOptionen = {}) {
  const me = ref<Me | null>(null);
  const geladen = ref(false);
  const abgelaufen = ref(false);
  /** `me` stammt aus dem Puffer, nicht vom Server: Der Server hat die Sitzung noch nicht bestätigt. */
  const offline = ref(false);
  /** Der Start scheiterte ohne Antwort des ELW und es gibt keine Offline-Anmeldung. */
  const keineVerbindung = ref(false);
  /** Meldung des Servers, solange er nicht bereit ist (nur ELW und Beobachter). Kein Login, die Sitzung gilt danach wohl noch. */
  const wartet = ref<string | null>(null);
  let timer: ReturnType<typeof setTimeout> | undefined;

  beiAbgelaufenerSitzung(() => {
    if (me.value) abgelaufen.value = true; // beim ersten Laden ist ein 401 der Normalfall
    me.value = null;
    offline.value = false;
  });

  onMounted(async () => {
    await optionen.vorLaden?.().catch(() => {});
    try {
      me.value = await api.me(optionen.zeitMs);
    } catch (e) {
      me.value = null;
      if (unentschieden(e)) {
        const lokal = await optionen.offlineAnmeldung?.().catch(() => null);
        if (lokal) {
          me.value = lokal;
          offline.value = true;
        } else if (e.status !== 0 && !optionen.offlineAnmeldung) {
          // Nicht auf der Melder-Seite: Wer sich dort abgemeldet hat, käme sonst von selbst wieder hinein.
          wartet.value = e.status === 503 ? e.message : NICHT_BEREIT;
          timer = setTimeout(frageErneut, WARTE_MS);
        } else {
          keineVerbindung.value = true;
        }
      }
    }
    geladen.value = true;
  });

  async function frageErneut() {
    try {
      me.value = await api.me(optionen.zeitMs);
    } catch (e) {
      if (unentschieden(e)) {
        // Auch ohne Antwort weiter warten: Mit dem Einsatz startet der Server gerade neu.
        timer = setTimeout(frageErneut, WARTE_MS);
        return;
      }
    }
    wartet.value = null;
  }

  onUnmounted(() => clearTimeout(timer));

  /**
   * Nach einer Offline-Anmeldung: Gilt die Sitzung noch? Gültig: normal weiter. Abgelaufen (401): `me` wird leer, die
   * Ansicht zeigt den Login wie bei jeder abgelaufenen Sitzung. Keine Antwort: bleibt offline, der Aufrufer versucht
   * es später erneut. Gibt zurück, ob die Frage entschieden ist.
   */
  async function pruefeAnmeldung(): Promise<boolean> {
    if (!offline.value) return true;
    try {
      const m = await api.me(optionen.zeitMs);
      me.value = m;
      offline.value = false;
      return true;
    } catch (e) {
      return !unentschieden(e); // bei 401 hat `beiAbgelaufenerSitzung` den Login schon gezeigt
    }
  }

  function angemeldet(m: Me) {
    me.value = m;
    abgelaufen.value = false;
    offline.value = false;
    keineVerbindung.value = false;
  }

  async function abmelden() {
    try {
      // Aus dem Puffer angemeldet heißt: Der ELW antwortet nicht. Nicht warten, die Seite soll sofort frei sein. Die
      // Serversitzung beendet der Aufrufer später (Abmeldemarke), er weiß über `offline`, dass sie noch lebt.
      if (!offline.value) await api.logout();
    } finally {
      me.value = null;
      abgelaufen.value = false;
      offline.value = false;
    }
  }

  return { me, geladen, abgelaufen, offline, keineVerbindung, wartet, pruefeAnmeldung, angemeldet, abmelden };
}
