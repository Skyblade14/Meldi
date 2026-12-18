<script setup lang="ts">
import { onBeforeUnmount, ref } from "vue";

/** Kopiert einen Feldwert mit einem Klick in die Zwischenablage (→ EDP Web), ohne Markieren und Strg+C. */
const props = defineProps<{ text: string; feld: string }>();

const zustand = ref<"bereit" | "kopiert" | "fehler">("bereit");
let timer: ReturnType<typeof setTimeout> | undefined;

/** Ohne sicheren Kontext (HTTP im LAN-Test) fehlt navigator.clipboard, dann der alte Weg über ein Textfeld. */
function perTextfeld(text: string): boolean {
  const feld = document.createElement("textarea");
  feld.value = text;
  feld.setAttribute("readonly", "");
  feld.style.position = "fixed";
  feld.style.opacity = "0";
  document.body.append(feld);
  feld.select();
  try {
    return document.execCommand("copy");
  } finally {
    feld.remove();
  }
}

async function kopieren() {
  const text = props.text.trim();
  let ok: boolean;
  try {
    await navigator.clipboard.writeText(text);
    ok = true;
  } catch {
    ok = perTextfeld(text);
  }
  zustand.value = ok ? "kopiert" : "fehler";
  clearTimeout(timer);
  timer = setTimeout(() => (zustand.value = "bereit"), 1500);
}

onBeforeUnmount(() => clearTimeout(timer));
</script>

<template>
  <button
    type="button"
    :class="['kopier-knopf', zustand]"
    :aria-label="`${feld} kopieren`"
    :title="zustand === 'fehler' ? 'Kopieren nicht möglich' : `${feld} kopieren`"
    data-testid="kopieren"
    @click.stop="kopieren"
  >
    <span v-if="zustand === 'kopiert'" aria-hidden="true">✓</span>
    <span v-else-if="zustand === 'fehler'" aria-hidden="true">✗</span>
    <svg v-else viewBox="0 0 16 16" width="16" height="16" aria-hidden="true">
      <rect x="5.5" y="5.5" width="8" height="9" rx="1.5" fill="none" stroke="currentColor" stroke-width="1.5" />
      <path d="M3.5 10.5h-.5a1.5 1.5 0 0 1-1.5-1.5V3A1.5 1.5 0 0 1 3 1.5h5A1.5 1.5 0 0 1 9.5 3v.5" fill="none" stroke="currentColor" stroke-width="1.5" />
    </svg>
    <span class="sr-only" role="status">{{ zustand === "kopiert" ? "kopiert" : zustand === "fehler" ? "Kopieren nicht möglich" : "" }}</span>
  </button>
</template>

<style scoped>
.kopier-knopf {
  position: relative;
  flex: none;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 32px;
  height: 32px;
  padding: 0;
  border: 1px solid var(--border);
  border-radius: var(--radius);
  background: var(--surface);
  color: var(--muted);
  font-weight: 700;
  line-height: 1;
}
.kopier-knopf:hover {
  color: var(--text);
}
.kopier-knopf.kopiert {
  color: var(--ok);
  border-color: var(--ok);
}
.kopier-knopf.fehler {
  color: var(--danger);
  border-color: var(--danger);
}
@media (pointer: coarse) {
  .kopier-knopf {
    width: 44px;
    height: 44px;
  }
}
.sr-only {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip: rect(0 0 0 0);
  white-space: nowrap;
}
</style>
