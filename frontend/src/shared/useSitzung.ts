import { onMounted, ref } from "vue";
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

/** Anmeldung einer Ansicht. Läuft sie ab, wechselt die Ansicht von selbst zum Login, egal bei welcher Anfrage. */
export function useSitzung(optionen: SitzungOptionen = {}) {
  const me = ref<Me | null>(null);
  const geladen = ref(false);
  const abgelaufen = ref(false);
  /** `me` stammt aus dem Puffer, nicht vom Server: Der Server hat die Sitzung noch nicht bestätigt. */
  const offline = ref(false);
  /** Der Start scheiterte ohne Antwort des ELW und es gibt keine Offline-Anmeldung. */
  const keineVerbindung = ref(false);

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
      if (e instanceof ApiError && e.status === 0) {
        const lokal = await optionen.offlineAnmeldung?.().catch(() => null);
        if (lokal) {
          me.value = lokal;
          offline.value = true;
        } else {
          keineVerbindung.value = true;
        }
      }
    }
    geladen.value = true;
  });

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
      return !(e instanceof ApiError && e.status === 0); // bei 401 hat `beiAbgelaufenerSitzung` den Login schon gezeigt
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

  return { me, geladen, abgelaufen, offline, keineVerbindung, pruefeAnmeldung, angemeldet, abmelden };
}
