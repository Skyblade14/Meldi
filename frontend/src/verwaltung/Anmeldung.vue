<script setup lang="ts">
import { ref } from "vue";

const props = defineProps<{ fehler: string | null; anmelden: (name: string, funktion: string, passwort: string) => Promise<void> }>();

const name = ref("");
const funktion = ref("ELW");
/** Nur hier im Speicher, nie im Browser-Speicher (CLAUDE.md). */
const passwort = ref("");
const laeuft = ref(false);

async function absenden() {
  laeuft.value = true;
  try {
    await props.anmelden(name.value, funktion.value, passwort.value);
  } finally {
    passwort.value = "";
    laeuft.value = false;
  }
}
</script>

<template>
  <form class="card" @submit.prevent="absenden">
    <label>
      Name
      <input v-model="name" autocomplete="name" autocapitalize="words" required />
    </label>
    <label>
      Funktion
      <input v-model="funktion" required />
    </label>
    <label>
      ELW-Passwort
      <input v-model="passwort" type="password" autocomplete="off" required data-testid="elw-passwort" />
    </label>
    <p v-if="fehler" class="fehler">{{ fehler }}</p>
    <button class="primary" :disabled="laeuft">Anmelden</button>
  </form>
</template>

<style scoped>
form {
  max-width: 420px;
  display: flex;
  flex-direction: column;
  gap: 14px;
}
</style>
