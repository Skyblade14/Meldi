<script setup lang="ts">
import { computed, nextTick, onMounted, ref } from "vue";
import { ApiError, api } from "@/shared/api";
import { fmtZeit } from "@/shared/format";
import type { Rolle, ZertifikatZugang, Zugang } from "@/shared/types";

defineProps<{ einsatz: string }>();
defineEmits<{ schliessen: [] }>();

const TEXTE: Record<Rolle, { titel: string; text: string }> = {
  melder: { titel: "Melder", text: "Nachrichten erfassen. Angemeldete Melder können diesen Code weitergeben." },
  beobachter: { titel: "Beobachter", text: "Alle Nachrichten mitlesen, z.B. die Einsatzleitung am Handy." },
  elw: { titel: "ELW", text: "ELW-Ansicht an einem weiteren Platz. Öffnet auch die beiden anderen Ansichten." },
};
const ZERTIFIKAT = {
  titel: "Zertifikat (einmal je Handy)",
  text: "Zuerst scannen, Zertifikat laden und installieren. Danach den Melder-Code scannen.",
};

const ROLLEN: Rolle[] = ["melder", "beobachter", "elw"];

/** Was gerade auf dem Druckblatt steht. Bleibt nach dem Drucken stehen, sichtbar ist es nur beim Drucken. */
interface Blatt {
  titel: string;
  text: string;
  bild: string;
  zusatz: string[];
}

const liste = ref<Zugang[]>([]);
const zertifikat = ref<ZertifikatZugang | null>(null);
const fehler = ref<string | null>(null);
/** Hinweis des Servers, wenn es keine öffentliche Adresse gibt (409): Dann gibt es weder Codes noch Drucken. */
const ohneAdresse = ref<string | null>(null);
const bestaetigen = ref<Rolle | null>(null);
const laeuft = ref(false);
const blatt = ref<Blatt | null>(null);
const blattBild = ref<HTMLImageElement | null>(null);
/** Ohne Adresse gibt es keine Codes, aber ersetzen lässt sich jeder (Widerruf), daher alle drei Rollen ohne Datum. */
const zeilen = computed<{ rolle: Rolle; erstellt_at: string | null }[]>(() =>
  ohneAdresse.value ? ROLLEN.map((rolle) => ({ rolle, erstellt_at: null })) : liste.value,
);

function meldeFehler(e: unknown) {
  fehler.value = e instanceof Error ? e.message : String(e);
}

async function laden() {
  try {
    [liste.value, zertifikat.value] = await Promise.all([api.zugaenge(), api.zertifikat()]);
    fehler.value = null;
  } catch (e) {
    if (e instanceof ApiError && e.status === 409) ohneAdresse.value = e.message;
    else meldeFehler(e);
  }
}

async function ersetzen(rolle: Rolle) {
  laeuft.value = true;
  try {
    const neu = await api.ersetzeZugang(rolle);
    if (neu) liste.value = neu;
    fehler.value = null;
    bestaetigen.value = null;
  } catch (e) {
    meldeFehler(e);
  } finally {
    laeuft.value = false;
  }
}

async function drucken(neu: Blatt) {
  blatt.value = neu;
  await nextTick();
  // Sonst druckt der Browser ein leeres Feld: Das Bild lädt neu, API-Antworten werden nicht zwischengespeichert.
  await blattBild.value?.decode().catch(() => undefined);
  window.print();
}

function druckeCode(z: { rolle: Rolle; erstellt_at: string }) {
  void drucken({
    titel: TEXTE[z.rolle].titel,
    text: TEXTE[z.rolle].text,
    bild: api.qrUrl(z.rolle, z.erstellt_at),
    zusatz: [`Code seit ${fmtZeit(z.erstellt_at)}. Wird er im ELW ersetzt, gilt dieser Ausdruck nicht mehr.`],
  });
}

function druckeZertifikat(z: ZertifikatZugang) {
  void drucken({
    titel: ZERTIFIKAT.titel,
    text: ZERTIFIKAT.text,
    bild: api.zertifikatQrUrl,
    zusatz: [`Öffnet ${z.link}`, `Fingerabdruck zum Vergleich mit der Seite: ${z.fingerabdruck}`],
  });
}

onMounted(laden);
</script>

<template>
  <aside class="card panel" aria-labelledby="zugang-titel">
    <header>
      <h2 id="zugang-titel">Zugang</h2>
      <button class="secondary" @click="$emit('schliessen')">Schließen</button>
    </header>
    <p v-if="!ohneAdresse" class="muted">
      Zum Anmelden die Kamera des Handys auf den Code richten. Codes nicht abfotografieren oder per Messenger
      verschicken. Ausdrucke nach dem Einsatz vernichten.
    </p>
    <p v-if="fehler" class="fehler">{{ fehler }}</p>
    <p v-if="ohneAdresse" class="hinweis" role="status" data-testid="zugang-ohne-adresse">{{ ohneAdresse }}</p>
    <div class="codes">
      <section v-if="zertifikat && !ohneAdresse" class="code" data-testid="zugang-zertifikat">
        <h3>{{ ZERTIFIKAT.titel }}</h3>
        <template v-if="zertifikat.fingerabdruck">
          <img class="qr" :src="api.zertifikatQrUrl" alt="QR-Code Zertifikat" />
          <p>{{ ZERTIFIKAT.text }}</p>
          <p class="muted fingerabdruck">Fingerabdruck: {{ zertifikat.fingerabdruck }}</p>
          <div class="knoepfe">
            <button class="secondary" @click="druckeZertifikat(zertifikat)">Drucken</button>
          </div>
        </template>
        <p v-else class="muted">Zertifikat wird erzeugt. Zugang gleich noch einmal öffnen.</p>
      </section>
      <section v-for="z in zeilen" :key="z.rolle" class="code" :data-testid="`zugang-${z.rolle}`">
        <h3>{{ TEXTE[z.rolle].titel }}</h3>
        <img
          v-if="z.erstellt_at"
          class="qr"
          :src="api.qrUrl(z.rolle, z.erstellt_at)"
          :alt="`QR-Code ${TEXTE[z.rolle].titel}`"
        />
        <p>{{ TEXTE[z.rolle].text }}</p>
        <p v-if="z.erstellt_at" class="muted">Code seit {{ fmtZeit(z.erstellt_at) }}</p>
        <div v-if="bestaetigen === z.rolle" class="bestaetigen" role="alert">
          <p>Alle mit diesem Code angemeldeten Geräte werden abgemeldet und brauchen den neuen Code.</p>
          <button class="primary gefahr" :disabled="laeuft" @click="ersetzen(z.rolle)">Jetzt ersetzen</button>
          <button class="secondary" :disabled="laeuft" @click="bestaetigen = null">Abbrechen</button>
        </div>
        <div v-else class="knoepfe">
          <button v-if="z.erstellt_at" class="secondary" @click="druckeCode({ ...z, erstellt_at: z.erstellt_at })">
            Drucken
          </button>
          <button class="secondary" @click="bestaetigen = z.rolle">Code ersetzen</button>
        </div>
      </section>
    </div>
  </aside>
  <!-- Direkt unter <body>: Beim Drucken blendet das CSS alles andere aus, ohne leere Seiten für die Nachrichtenliste. -->
  <Teleport to="body">
    <article v-if="blatt" class="druckblatt" data-testid="druckblatt">
      <p class="einsatz">Meldi · {{ einsatz }}</p>
      <h1>{{ blatt.titel }}</h1>
      <img ref="blattBild" :key="blatt.bild" :src="blatt.bild" :alt="`QR-Code ${blatt.titel}`" />
      <p>{{ blatt.text }}</p>
      <p v-for="zeile in blatt.zusatz" :key="zeile" class="zusatz">{{ zeile }}</p>
      <p class="zusatz">Nicht abfotografieren oder verschicken. Nach dem Einsatz vernichten.</p>
    </article>
  </Teleport>
</template>

<style scoped>
.panel {
  position: fixed;
  top: 64px;
  right: 16px;
  z-index: 20;
  width: min(900px, calc(100vw - 32px));
  max-height: calc(100vh - 96px);
  overflow: auto;
}
header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}
h2 {
  margin: 0;
  font-size: 1.1rem;
}
h3 {
  margin: 0;
  font-size: 1rem;
}
.codes {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
  gap: 16px;
  margin-top: 12px;
}
.code {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.code p {
  margin: 0;
}
.hinweis {
  margin: 12px 0 0;
  color: var(--warn);
}
.qr {
  width: 100%;
  max-width: 240px;
  aspect-ratio: 1;
  background: #fff;
}
.fingerabdruck {
  font-family: ui-monospace, monospace;
  font-size: 0.8rem;
  word-break: break-all;
}
.knoepfe {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.bestaetigen {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.gefahr {
  background: var(--danger);
}
</style>

<!-- Nicht scoped: Das Blatt hängt direkt an <body>, und beim Drucken muss alles andere verschwinden. -->
<style>
@media screen {
  .druckblatt {
    display: none;
  }
}
@media print {
  body > :not(.druckblatt) {
    display: none !important;
  }
  body {
    background: #fff;
  }
  /* Papier ist weiß, auch wenn die Ansicht dunkel ist. */
  .druckblatt {
    color: #000;
    font-size: 14pt;
    text-align: center;
  }
  .druckblatt h1 {
    font-size: 24pt;
    margin: 0.5em 0;
  }
  .druckblatt img {
    width: 12cm;
    height: 12cm;
  }
  .druckblatt .einsatz,
  .druckblatt .zusatz {
    font-size: 11pt;
    overflow-wrap: anywhere;
  }
}
</style>
