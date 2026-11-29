<script setup lang="ts">
import { onMounted, ref } from "vue";
import { api } from "@/shared/api";
import { fmtZeit } from "@/shared/format";
import type { Rolle, Zugang } from "@/shared/types";

defineEmits<{ schliessen: [] }>();

const TEXTE: Record<Rolle, { titel: string; text: string }> = {
  melder: { titel: "Melder", text: "Nachrichten erfassen. Angemeldete Melder können diesen Code weitergeben." },
  beobachter: { titel: "Beobachter", text: "Alle Nachrichten mitlesen, z.B. die Einsatzleitung am Handy." },
  elw: { titel: "ELW", text: "ELW-Ansicht an einem weiteren Platz. Öffnet auch die beiden anderen Ansichten." },
};

const liste = ref<Zugang[]>([]);
const fehler = ref<string | null>(null);
const bestaetigen = ref<Rolle | null>(null);
const laeuft = ref(false);

async function laden() {
  try {
    liste.value = await api.zugaenge();
    fehler.value = null;
  } catch (e) {
    fehler.value = e instanceof Error ? e.message : String(e);
  }
}

async function ersetzen(rolle: Rolle) {
  laeuft.value = true;
  try {
    liste.value = await api.ersetzeZugang(rolle);
    fehler.value = null;
    bestaetigen.value = null;
  } catch (e) {
    fehler.value = e instanceof Error ? e.message : String(e);
  } finally {
    laeuft.value = false;
  }
}

onMounted(laden);
</script>

<template>
  <aside class="card panel" aria-labelledby="zugang-titel">
    <header>
      <h2 id="zugang-titel">Zugang</h2>
      <button class="secondary" @click="$emit('schliessen')">Schließen</button>
    </header>
    <p class="muted">
      Zum Anmelden die Kamera des Handys auf den Code richten. Codes nicht abfotografieren oder per Messenger
      verschicken. Ausdrucke nach dem Einsatz vernichten.
    </p>
    <p v-if="fehler" class="fehler">{{ fehler }}</p>
    <div class="codes">
      <section v-for="z in liste" :key="z.rolle" class="code" :data-testid="`zugang-${z.rolle}`">
        <h3>{{ TEXTE[z.rolle].titel }}</h3>
        <img class="qr" :src="api.qrUrl(z.rolle, z.erstellt_at)" :alt="`QR-Code ${TEXTE[z.rolle].titel}`" />
        <p>{{ TEXTE[z.rolle].text }}</p>
        <p class="muted">Code seit {{ fmtZeit(z.erstellt_at) }}</p>
        <div v-if="bestaetigen === z.rolle" class="bestaetigen" role="alert">
          <p>Alle mit diesem Code angemeldeten Geräte werden abgemeldet und brauchen den neuen Code.</p>
          <button class="primary gefahr" :disabled="laeuft" @click="ersetzen(z.rolle)">Jetzt ersetzen</button>
          <button class="secondary" :disabled="laeuft" @click="bestaetigen = null">Abbrechen</button>
        </div>
        <button v-else class="secondary" @click="bestaetigen = z.rolle">Code ersetzen</button>
      </section>
    </div>
  </aside>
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
.qr {
  width: 100%;
  max-width: 240px;
  aspect-ratio: 1;
  background: #fff;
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
