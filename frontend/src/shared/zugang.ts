/**
 * Zugangscode aus dem QR-Code (`/melder/#z=<code>`).
 *
 * Der Code steht im Fragment, das der Browser nie an den Server schickt. Er wird beim Laden sofort aus der
 * Adressleiste entfernt und nur im Arbeitsspeicher dieser Seite gehalten, nie im Speicher des Browsers (siehe
 * CLAUDE.md). So gelingt eine Neuanmeldung nach Ablauf der Sitzung ohne neuen Scan, Neuladen heißt neu scannen.
 */
import { readonly, shallowRef } from "vue";

const code = shallowRef<string | null>(null);
let lauscht = false;

function uebernimm(): void {
  const fragment = new URLSearchParams(location.hash.slice(1));
  if (!fragment.has("z")) return;
  code.value = fragment.get("z") || null;
  history.replaceState(history.state, "", location.pathname + location.search);
}

/**
 * Als Erstes in jeder main.ts aufrufen, vor createApp. Lauscht danach auf neue Codes: Ist die Ansicht schon offen,
 * ändert ein weiterer Scan nur das Fragment, und die Seite lädt nicht neu.
 */
export function uebernimmZugangAusAdresse(): void {
  uebernimm();
  if (!lauscht) {
    window.addEventListener("hashchange", uebernimm);
    lauscht = true;
  }
}

export function zugang(): string | null {
  return code.value;
}

/** Für Komponenten, die auf einen neuen Code reagieren */
export const zugangsCode = readonly(code);

/** Nur für Tests */
export function setzeZugang(wert: string | null): void {
  code.value = wert;
}
