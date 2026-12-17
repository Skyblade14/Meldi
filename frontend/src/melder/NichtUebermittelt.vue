<script setup lang="ts">
import { ref } from "vue";
import { fmtZeit } from "@/shared/format";
import type { Eintrag } from "./puffer";

defineProps<{
  eintraege: Eintrag[];
  /** Sende-ID des Eintrags, den die Warteschlange gerade sendet: nicht zu öffnen, nicht zu löschen */
  sendend?: string | null;
  /** Grund, warum sich gerade kein Eintrag öffnen lässt (das Formular ist belegt) */
  sperre?: string | null;
}>();
const emit = defineEmits<{ oeffnen: [Eintrag]; loeschen: [Eintrag]; senden: [Eintrag] }>();

/** Löschen fragt in der Zeile nach: Der Eintrag lässt sich nicht wiederherstellen. */
const frageNach = ref<string | null>(null);

function anzahl(e: Eintrag): string {
  const teile: string[] = [];
  if (e.aufnahmen.length) teile.push(`${e.aufnahmen.length} ${e.aufnahmen.length === 1 ? "Aufnahme" : "Aufnahmen"}`);
  if (e.fotos.length) teile.push(`${e.fotos.length} ${e.fotos.length === 1 ? "Foto" : "Fotos"}`);
  return teile.join(", ");
}

function beschreibung(e: Eintrag): string {
  const an = `an ${e.an.trim() || "(kein Empfänger)"}`;
  const zeit = fmtZeit(e.zustand === "entwurf" ? e.erfasst_at : (e.abgesendet_at ?? e.erfasst_at));
  const teile =
    e.zustand === "wartet"
      ? ["Wartet", `abgesendet ${zeit}`, an]
      : e.zustand === "fehler"
        ? [`Nicht angenommen: ${e.fehler ?? "vom ELW abgelehnt"}`, zeit, an]
        : ["Entwurf", zeit, an];
  return [...teile, anzahl(e)].filter(Boolean).join(" · ");
}

const vorschau = (e: Eintrag) => (e.inhalt.length > 90 ? `${e.inhalt.slice(0, 90)}…` : e.inhalt);

function loesche(e: Eintrag) {
  frageNach.value = null;
  emit("loeschen", e);
}
</script>

<template>
  <section v-if="eintraege.length" class="nicht-uebermittelt" aria-labelledby="nu-titel">
    <h2 id="nu-titel">Nicht übermittelt</h2>
    <p v-if="sperre" class="muted" data-testid="oeffnen-gesperrt">Öffnen nicht möglich: {{ sperre }}</p>
    <article
      v-for="e in eintraege"
      :key="e.sende_id"
      class="card zeile"
      :class="e.zustand"
      data-testid="puffer-eintrag"
      :data-zustand="e.zustand"
    >
      <p class="kopf" :class="{ fehler: e.zustand === 'fehler' }">{{ beschreibung(e) }}</p>
      <p v-if="vorschau(e)" class="muted vorschau">{{ vorschau(e) }}</p>
      <p v-if="e.hinweis" class="hinweis">{{ e.hinweis }}</p>
      <p v-if="sendend === e.sende_id" class="muted" data-testid="wird-gesendet">Wird gerade gesendet</p>
      <div v-if="frageNach === e.sende_id" class="aktionen" role="group" aria-label="Löschen bestätigen">
        <span>Wirklich löschen?</span>
        <button type="button" class="secondary gefahr" @click="loesche(e)">Ja, löschen</button>
        <button type="button" class="secondary" @click="frageNach = null">Abbrechen</button>
      </div>
      <div v-else class="aktionen">
        <button type="button" class="secondary" :disabled="sendend === e.sende_id || !!sperre" @click="emit('oeffnen', e)">
          Öffnen
        </button>
        <button
          v-if="e.zustand === 'wartet'"
          type="button"
          class="secondary"
          :disabled="sendend === e.sende_id"
          @click="emit('senden', e)"
        >
          Jetzt senden
        </button>
        <button type="button" class="secondary" :disabled="sendend === e.sende_id" @click="frageNach = e.sende_id">Löschen</button>
      </div>
    </article>
  </section>
</template>

<style scoped>
.nicht-uebermittelt {
  display: flex;
  flex-direction: column;
  gap: 10px;
  margin-bottom: 16px;
}
h2 {
  margin: 0;
  font-size: 1.1rem;
}
.zeile {
  display: flex;
  flex-direction: column;
  gap: 6px;
  border-color: var(--warn);
}
.zeile.fehler {
  border-color: var(--danger);
}
p {
  margin: 0;
  overflow-wrap: anywhere;
}
.kopf {
  font-weight: 600;
}
.vorschau {
  white-space: pre-wrap;
}
.hinweis {
  color: var(--warn);
}
.aktionen {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}
.gefahr {
  border-color: var(--danger);
  color: var(--danger);
}
</style>
