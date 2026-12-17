<script setup lang="ts">
export interface Aktion {
  wert: string;
  label: string;
  /** Unwiderruflich, etwa Löschen */
  gefahr?: boolean;
}

defineProps<{ text: string; aktionen: Aktion[] }>();
const emit = defineEmits<{ wahl: [string] }>();
</script>

<template>
  <div class="schleier">
    <div class="card dialog" role="alertdialog" aria-modal="true" aria-labelledby="rueckfrage-text">
      <p id="rueckfrage-text">{{ text }}</p>
      <div class="aktionen">
        <button
          v-for="a in aktionen"
          :key="a.wert"
          type="button"
          class="secondary"
          :class="{ gefahr: a.gefahr }"
          @click="emit('wahl', a.wert)"
        >
          {{ a.label }}
        </button>
      </div>
    </div>
  </div>
</template>

<style scoped>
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
  max-width: 420px;
  width: 100%;
  display: flex;
  flex-direction: column;
  gap: 16px;
  border-width: 2px;
}
p {
  margin: 0;
  font-size: 1.05rem;
}
.aktionen {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.gefahr {
  border-color: var(--danger);
  color: var(--danger);
}
</style>
