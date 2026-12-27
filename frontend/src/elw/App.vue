<script setup lang="ts">
import { onMounted, ref } from "vue";
import { api } from "@/shared/api";
import LoginForm from "@/shared/LoginForm.vue";
import { useSitzung } from "@/shared/useSitzung";
import Eingang from "./Eingang.vue";

const { me, geladen, abgelaufen, wartet, angemeldet, abmelden } = useSitzung();

/** Mit `meldi server` verwaltet das ELW die Einsätze im Browser. Scheitert die Abfrage, fehlen die Links einfach. */
const verwaltung = ref(false);
onMounted(async () => {
  verwaltung.value = (await api.verwaltung.status().catch(() => null))?.aktiv ?? false;
});
</script>

<template>
  <template v-if="geladen">
    <Eingang v-if="me && me.rolle === 'elw'" :me="me" :verwaltung="verwaltung" @abmelden="abmelden" />
    <main v-else class="login-wrap">
      <div v-if="wartet" class="card" role="status" data-testid="server-wartet">
        <p>{{ wartet }}</p>
        <p v-if="verwaltung">Anderen Einsatz starten: <a href="/verwaltung/">Einsätze</a></p>
      </div>
      <LoginForm
        v-else
        titel="ELW – Anmeldung"
        rolle="elw"
        standard-funktion="ELW"
        :verwaltung="verwaltung"
        :hinweis="abgelaufen ? 'Anmeldung abgelaufen. Bitte neu anmelden.' : undefined"
        @angemeldet="angemeldet"
      />
    </main>
  </template>
</template>

<style scoped>
.login-wrap {
  padding: 16px;
}
</style>
