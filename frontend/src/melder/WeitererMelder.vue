<script setup lang="ts">
import { onMounted, onUnmounted, ref } from "vue";
import { api } from "@/shared/api";

const emit = defineEmits<{ schliessen: [] }>();
const schliessen = ref<HTMLButtonElement | null>(null);
const fehler = ref(false);

const taste = (e: KeyboardEvent) => e.key === "Escape" && emit("schliessen");
onMounted(() => {
  schliessen.value?.focus();
  window.addEventListener("keydown", taste);
});
onUnmounted(() => window.removeEventListener("keydown", taste));
</script>

<template>
  <div class="vollbild" role="dialog" aria-modal="true" aria-labelledby="weiterer-melder-titel">
    <h2 id="weiterer-melder-titel">Weiteren Melder hinzufügen</h2>
    <p>Die andere Person scannt diesen Code mit der Kamera ihres Handys und meldet sich an.</p>
    <!-- Schwarz auf Weiß auch im Dunkelmodus, sonst lesen manche Kameras den Code nicht -->
    <img
      v-if="!fehler"
      class="qr"
      :src="api.qrUrl('melder')"
      alt="QR-Code für die Melder-Anmeldung"
      @error="fehler = true"
    />
    <p v-else class="fehler">Der QR-Code ließ sich nicht laden. Bitte erneut versuchen oder den Code im ELW scannen.</p>
    <p class="muted">Nicht abfotografieren oder per Messenger weitergeben. Dein Text bleibt erhalten.</p>
    <button ref="schliessen" class="primary" @click="emit('schliessen')">Schließen</button>
  </div>
</template>

<style scoped>
.vollbild {
  position: fixed;
  inset: 0;
  z-index: 30;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 12px;
  padding: 24px 16px max(24px, env(safe-area-inset-bottom));
  overflow: auto;
  background: var(--bg);
  text-align: center;
}
h2 {
  margin: 0;
}
p {
  margin: 0;
  max-width: 420px;
}
.qr {
  width: min(80vw, 60vh, 360px);
  aspect-ratio: 1;
  background: #fff;
}
.primary {
  min-width: 200px;
}
</style>
