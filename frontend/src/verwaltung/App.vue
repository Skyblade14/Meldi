<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { fmtDatumZeit } from "@/shared/format";
import Anmeldung from "./Anmeldung.vue";
import { KEINE_ANTWORT, useVerwaltung } from "./useVerwaltung";

const v = useVerwaltung();
const { phase, daten, fehler, haengt, laufender } = v;

const HINWEISE = {
  ordner_fehlt: "Der Ordner des letzten Einsatzes ist nicht erreichbar. Meldi setzt ihn fort, sobald er wieder da ist.",
  start_fehlgeschlagen: "Der Einsatz ließ sich nicht starten. Ursache im Log des Servers (server.log).",
};
const hinweis = computed(() => (daten.value?.hinweis ? HINWEISE[daten.value.hinweis] : null));

const neuerName = ref("");
const rueckfrage = ref<{ absaetze: string[]; knopf: string; ja: () => void } | null>(null);

const WECHSEL_FOLGEN =
  "läuft gerade. Danach sind alle Melder und Beobachter abgemeldet und müssen den neuen QR-Code scannen. " +
  "Nicht übermittelte Nachrichten auf den Handys verfallen. ELW-Plätze bleiben angemeldet.";
const NEUER_ORDNER =
  "Nachrichten und Protokoll werden neu geschrieben. Aufnahmen und Fotos aus dem alten Ordner fehlen und werden vermerkt.";

const NUR_LOKAL = "Der Hauptordner ist nicht erreichbar, der neue Ordner entsteht nur auf diesem Rechner.";

const prueft = ref(false);

/**
 * Führt `aktion` mit frischem Stand aus. Kommt keiner, passiert nichts, und die Seite zeigt den Fehler.
 * Mit `legtAn` auch dann nicht, wenn sich die Erreichbarkeit des Hauptordners geändert hat: Lokal angelegt wird nur auf
 * ausdrücklichen Klick, und den passenden Knopf zeigt die Seite erst jetzt.
 */
async function mitFrischemStand(aktion: () => void, legtAn = false) {
  if (prueft.value) return;
  const erreichbar = daten.value?.hauptordner.erreichbar;
  prueft.value = true;
  try {
    if (!(await v.aktualisiere())) return;
    if (legtAn && daten.value?.hauptordner.erreichbar !== erreichbar) return;
    aktion();
  } finally {
    prueft.value = false;
  }
}

/** Fragt nur nach, wenn es etwas zu bedenken gibt. Beides zusammen steht in einer Rückfrage. */
function wechsle(ja: () => void, neuerOrdner = false) {
  const absaetze: string[] = [];
  if (laufender.value) absaetze.push(`»${laufender.value.bezeichnung}« ${WECHSEL_FOLGEN}`);
  if (neuerOrdner) absaetze.push(NEUER_ORDNER);
  if (neuerOrdner && !daten.value?.hauptordner.erreichbar) absaetze.push(NUR_LOKAL);
  if (!absaetze.length) return ja();
  rueckfrage.value = { absaetze, knopf: laufender.value ? "Jetzt wechseln" : "In neuem Ordner fortsetzen", ja };
}

const starte = () => mitFrischemStand(() => wechsle(() => void v.anlegen(neuerName.value)), true);

const setzeFort = (kennung: string, neuerOrdnerAngeboten: boolean) =>
  mitFrischemStand(() => {
    const e = daten.value?.einsaetze.find((x) => x.kennung === kennung);
    // Hat sich der Eintrag geändert, zeigt die Liste jetzt den richtigen Knopf.
    if (!e || kennung === daten.value?.aktiv || e.ordner_fehlt !== neuerOrdnerAngeboten) return;
    wechsle(() => void v.fortsetzen(kennung, e.ordner_fehlt), e.ordner_fehlt);
  }, neuerOrdnerAngeboten);

const beende = () =>
  mitFrischemStand(() => {
    if (!laufender.value) return;
    rueckfrage.value = {
      absaetze: [
        `»${laufender.value.bezeichnung}« beenden? Alle Melder und Beobachter sind dann abgemeldet, und die QR-Codes gelten nicht, bis der Einsatz fortgesetzt wird.`,
      ],
      knopf: "Einsatz beenden",
      ja: () => void v.beenden(),
    };
  });

// Startet Meldi inzwischen neu, etwa weil der Ordner wieder da ist, gilt eine offene Rückfrage nicht mehr.
watch([() => daten.value?.start_id, () => daten.value?.aktiv], () => (rueckfrage.value = null), { flush: "sync" });

/** Fokus in den Dialog, auf den harmlosen Knopf. Sonst wirkt Escape nicht. */
const vFokus = { mounted: (el: HTMLElement) => el.focus() };

function bestaetige() {
  const ja = rueckfrage.value?.ja;
  rueckfrage.value = null;
  ja?.();
}
</script>

<template>
  <main>
    <h1>Einsätze</h1>

    <template v-if="phase === 'fehler'">
      <p class="fehler" role="alert">{{ fehler }}</p>
      <button class="secondary" @click="v.lade">Erneut versuchen</button>
    </template>

    <p v-else-if="phase === 'aus'">Die Einsätze verwaltet auf diesem Rechner das Startfenster.</p>

    <Anmeldung v-else-if="phase === 'anmeldung'" :fehler="fehler" :anmelden="v.anmelden" />

    <section v-else-if="phase === 'wechsel'" class="card" data-testid="wechsel-laeuft" aria-live="polite">
      <p>Meldi startet neu …</p>
      <p v-if="haengt" class="fehler">{{ KEINE_ANTWORT }}</p>
    </section>

    <template v-else-if="phase === 'liste' && daten">
      <section class="card kopf">
        <strong data-testid="laufender-einsatz">{{ laufender ? laufender.bezeichnung : "Es läuft kein Einsatz." }}</strong>
        <div class="knoepfe">
          <a v-if="laufender" class="secondary knopf" href="/elw/">Zur ELW-Ansicht</a>
          <button v-if="laufender" class="secondary gefahr" @click="beende">Einsatz beenden</button>
          <button class="secondary" @click="v.abmelden">Abmelden</button>
        </div>
      </section>

      <p v-if="hinweis" class="card warnung" role="alert" data-testid="verwaltung-hinweis">{{ hinweis }}</p>
      <p v-if="fehler" class="fehler" role="alert">{{ fehler }}</p>

      <form class="card neu" @submit.prevent="starte">
        <h2>Neuer Einsatz</h2>
        <label>
          Einsatzname
          <input v-model="neuerName" maxlength="200" autocomplete="off" required />
        </label>
        <p v-if="!daten.hauptordner.erreichbar" class="fehler" data-testid="hauptordner-hinweis">
          Der Hauptordner ist nicht erreichbar.
        </p>
        <p v-else-if="daten.hauptordner.pfad === null" class="muted">
          Kein Hauptordner eingestellt, Einsätze liegen nur auf diesem Rechner.
        </p>
        <button class="primary">{{ daten.hauptordner.erreichbar ? "Einsatz starten" : "Lokal anlegen" }}</button>
      </form>

      <section v-if="daten.einsaetze.length">
        <h2>Bisherige Einsätze</h2>
        <ul>
          <li v-for="e in daten.einsaetze" :key="e.kennung" class="card" data-testid="einsatz-zeile">
            <div class="angaben">
              <strong>{{ e.bezeichnung }}</strong>
              <span class="muted">Beginn {{ fmtDatumZeit(e.beginn) }} · {{ e.nachrichten }} {{ e.nachrichten === 1 ? "Nachricht" : "Nachrichten" }}</span>
              <span v-if="e.ordner" class="muted pfad">{{ e.ordner }}</span>
              <span v-if="e.ordner_fehlt" class="fehler">Ordner nicht erreichbar</span>
            </div>
            <strong v-if="e.kennung === daten.aktiv" class="laeuft">läuft</strong>
            <button v-else class="secondary" @click="setzeFort(e.kennung, e.ordner_fehlt)">
              {{ e.ordner_fehlt ? "In neuem Ordner fortsetzen" : "Fortsetzen" }}
            </button>
          </li>
        </ul>
      </section>
    </template>

    <div v-if="rueckfrage" class="schleier" @keydown.esc="rueckfrage = null">
      <div class="card dialog" role="dialog" aria-modal="true" aria-label="Rückfrage" data-testid="rueckfrage">
        <p v-for="a in rueckfrage.absaetze" :key="a">{{ a }}</p>
        <button class="secondary gefahr" @click="bestaetige">{{ rueckfrage.knopf }}</button>
        <button v-fokus class="secondary" @click="rueckfrage = null">Abbrechen</button>
      </div>
    </div>
  </main>
</template>

<style scoped>
main {
  max-width: 820px;
  margin: 0 auto;
  padding: 24px 16px;
  display: flex;
  flex-direction: column;
  gap: 16px;
}
h1,
h2,
p {
  margin: 0;
}
h2 {
  font-size: 1.15rem;
}
.kopf,
li {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}
.kopf > strong {
  font-size: 1.2rem;
}
.knoepfe {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.knopf {
  display: inline-flex;
  align-items: center;
  color: inherit;
  text-decoration: none;
}
.neu {
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.warnung {
  border-color: var(--warn);
  background: var(--warn-bg);
}
ul {
  list-style: none;
  margin: 12px 0 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.angaben {
  flex: 1 1 300px;
  display: flex;
  flex-direction: column;
  gap: 2px;
  overflow-wrap: anywhere;
}
.pfad {
  font-size: 0.85rem;
}
.laeuft {
  color: var(--ok);
}
.gefahr {
  border-color: var(--danger);
  color: var(--danger);
}
.schleier {
  position: fixed;
  inset: 0;
  z-index: 100;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 16px;
  background: color-mix(in srgb, var(--bg) 70%, transparent);
}
.dialog {
  max-width: 480px;
  width: 100%;
  display: flex;
  flex-direction: column;
  gap: 12px;
  border-width: 2px;
}
</style>
