/**
 * Dieselbe Bereinigung wie auf dem Server (`backend/app/schemas/felder.py`), vor dem Absenden. Speichert der ELW etwas
 * anderes, als das Handy gesendet hat, hält das Formular die Antwort für den Text eines früheren Versuchs.
 */

/** Wie `_STEUERZEICHEN`: alle Steuerzeichen samt Zeilentrennern, ohne den Tabulator. */
const STEUERZEICHEN = /[\x00-\x08\x0a-\x1f\x7f-\x9f\u2028\u2029]+/g;
/** U+0085 entfernt der Server am Rand, `trim()` in JavaScript nicht. */
const RAENDER = /^[\s\x85]+|[\s\x85]+$/g;

/** „An“ ist einzeilig: Folgen von Steuerzeichen werden zu einem Leerzeichen. */
export const bereinigeAn = (an: string) => an.replace(STEUERZEICHEN, " ").replace(RAENDER, "");

/** Der Inhalt bleibt mehrzeilig, nur die Ränder fallen weg. */
export const bereinigeInhalt = (inhalt: string) => inhalt.replace(RAENDER, "");
