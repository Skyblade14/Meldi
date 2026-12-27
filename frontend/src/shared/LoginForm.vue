<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { api, ApiError } from "./api";
import type { Funktion, Me, Rolle } from "./types";
import { zugangsCode } from "./zugang";

const props = defineProps<{
  titel: string;
  rolle: Rolle;
  standardName?: string;
  standardFunktion?: string;
  hinweis?: string;
  /** Das ELW verwaltet die Einsätze im Browser, es gibt kein Startfenster. */
  verwaltung?: boolean;
}>();
const emit = defineEmits<{ angemeldet: [Me] }>();

const name = ref(props.standardName ?? "");
const funktion = ref(props.standardFunktion ?? "");
const funktionen = ref<Funktion[]>([]);
const fehler = ref<string | null>(null);
const laeuft = ref(false);
const mitFunktion = props.rolle !== "beobachter";
const codeFehler = ref<string | null>(null);
const ohneCode = computed(() => !zugangsCode.value || codeFehler.value !== null);
/** Weitere ELW-Plätze melden sich mit dem Passwort an, das Startfenster bringt einen Code mit. */
const mitPasswort = computed(() => props.rolle === "elw" && ohneCode.value);
/** Nur hier im Speicher, nie im Browser-Speicher (CLAUDE.md). */
const passwort = ref("");

/** Melder und Beobachter ohne gültigen Code sehen kein Formular, nur den Hinweis, woher der Code kommt. */
const WOHER: Record<Exclude<Rolle, "elw">, string> = {
  melder: "Das ELW zeigt ihn, ebenso jeder angemeldete Melder unter „Zugang“ (oben rechts).",
  beobachter: "Den Beobachter-Code zeigt das ELW.",
};

function zeigeFehler(e: unknown) {
  if (e instanceof ApiError && e.status === 403) codeFehler.value = e.message;
  else fehler.value = e instanceof Error ? e.message : String(e);
}

async function ladeFunktionen() {
  if (!mitFunktion || !zugangsCode.value) return;
  try {
    funktionen.value = await api.funktionen();
  } catch (e) {
    zeigeFehler(e);
  }
}

onMounted(ladeFunktionen);
// Neuer Scan bei offener Seite: alter Fehler gilt nicht mehr
watch(zugangsCode, () => {
  codeFehler.value = null;
  passwort.value = "";
  ladeFunktionen();
});

async function anmeldenMitPasswort() {
  fehler.value = null;
  laeuft.value = true;
  try {
    emit("angemeldet", await api.loginMitPasswort(name.value, funktion.value, passwort.value));
  } catch (e) {
    fehler.value = e instanceof Error ? e.message : String(e);
  } finally {
    passwort.value = "";
    laeuft.value = false;
  }
}

async function anmelden() {
  if (mitPasswort.value) return anmeldenMitPasswort();
  const code = zugangsCode.value;
  if (!code) return;
  fehler.value = null;
  laeuft.value = true;
  try {
    emit("angemeldet", await api.login(name.value, props.rolle, mitFunktion ? funktion.value : undefined, code));
  } catch (e) {
    zeigeFehler(e);
  } finally {
    laeuft.value = false;
  }
}
</script>

<template>
  <section v-if="rolle !== 'elw' && ohneCode" class="card login" data-testid="zugang-fehlt">
    <h1>Bitte den QR-Code im ELW scannen</h1>
    <p v-if="codeFehler" class="fehler">{{ codeFehler }}</p>
    <p v-else-if="hinweis" class="fehler">{{ hinweis }}</p>
    <p>Meldi öffnet sich nur über den QR-Code des Einsatzes. {{ WOHER[rolle] }}</p>
    <p class="muted">Den Code nicht abfotografieren oder per Messenger weitergeben.</p>
  </section>
  <form v-else class="card login" @submit.prevent="anmelden">
    <h1>{{ titel }}</h1>
    <p v-if="codeFehler" class="fehler">{{ codeFehler }}</p>
    <p v-else-if="hinweis" class="fehler">{{ hinweis }}</p>
    <label>
      Name
      <input v-model="name" autocomplete="name" autocapitalize="words" required />
    </label>
    <label v-if="mitFunktion">
      Funktion
      <input v-model="funktion" list="funktionen" placeholder="z.B. EA Brand" required />
      <datalist id="funktionen">
        <option v-for="f in funktionen" :key="f.id" :value="f.name" />
      </datalist>
    </label>
    <div v-if="mitFunktion && funktionen.length" class="chips">
      <button
        v-for="f in funktionen"
        :key="f.id"
        type="button"
        class="chip"
        :class="{ aktiv: funktion === f.name }"
        @click="funktion = f.name"
      >
        {{ f.name }}
      </button>
    </div>
    <template v-if="mitPasswort">
      <label>
        ELW-Passwort
        <input v-model="passwort" type="password" autocomplete="off" required data-testid="elw-passwort" />
      </label>
      <p v-if="verwaltung" class="muted passwort-hinweis">
        Läuft noch kein Einsatz? Unter „<a href="/verwaltung/">Einsätze</a>“ starten.
      </p>
      <p v-else class="muted passwort-hinweis">
        Am ELW-Rechner geht es ohne Passwort: im Startfenster „Im Browser öffnen“ wählen.
      </p>
    </template>
    <p v-if="fehler" class="fehler">{{ fehler }}</p>
    <button class="primary" :disabled="laeuft">Anmelden</button>
  </form>
</template>

<style scoped>
.login {
  max-width: 420px;
  margin: 24px auto;
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.passwort-hinweis {
  margin: 0;
}
h1 {
  margin: 0;
  font-size: 1.4rem;
}
</style>
