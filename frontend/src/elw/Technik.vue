<script setup lang="ts">
import { computed } from "vue";
import { fmtBytes, fmtDatumZeit, fmtSek, fmtZeit } from "@/shared/format";
import type { Technik, TechnikMeldung, TechnikStufe } from "@/shared/types";

const props = defineProps<{
  daten: Technik | null;
  /** Meldung, wenn die letzte Abfrage scheiterte. Die Werte in `daten` sind dann veraltet. */
  fehler: string | null;
  laeuft: boolean;
}>();
defineEmits<{ schliessen: []; pruefen: [] }>();

const STUFEN: Record<TechnikStufe | "unbekannt", string> = { ok: "in Ordnung", warnung: "Warnung", fehler: "Fehler", unbekannt: "unbekannt" };
const RANG: Record<TechnikStufe, number> = { ok: 0, warnung: 1, fehler: 2 };

type Bereich = TechnikMeldung["bereich"];

/** Schlechteste Stufe der Meldungen eines Bereichs, sonst ok. */
const meldungen = (bereich: Bereich): TechnikMeldung[] => props.daten?.meldungen.filter((m) => m.bereich === bereich) ?? [];
function stufeVon(bereich: Bereich): TechnikStufe {
  return meldungen(bereich).reduce<TechnikStufe>((s, m) => (RANG[m.stufe] > RANG[s] ? m.stufe : s), "ok");
}

const stt = computed(() => {
  const s = props.daten?.spracherkennung;
  if (!s) return null;
  const zustand = !s.aktiv ? "deaktiviert" : s.ladefehler ? "Modell konnte nicht geladen werden" : s.bereit ? "bereit" : "lädt";
  return { ...s, zustand };
});
const jaNein = (b: boolean | null) => (b === null ? "unbekannt" : b ? "ja" : "nein");
</script>

<template>
  <aside class="card panel" data-testid="technik-panel">
    <header>
      <h2>Technik</h2>
      <button class="secondary" @click="$emit('schliessen')">Schließen</button>
    </header>
    <p v-if="fehler" class="fehler" data-testid="technik-keine-antwort">Keine Antwort vom Server</p>

    <p v-if="!daten" class="muted">{{ fehler ? "Es liegen noch keine Werte vor." : "Wird geprüft …" }}</p>
    <table v-else :class="{ veraltet: fehler }">
      <tbody>
        <tr data-testid="technik-zeile-spracherkennung">
          <td><span :class="['ampel', stufeVon('spracherkennung')]" :title="STUFEN[stufeVon('spracherkennung')]"></span></td>
          <th scope="row">Spracherkennung</th>
          <td v-if="stt">
            <div>{{ stt.zustand }}<template v-if="stt.aktiv && stt.modell"> · Modell {{ stt.modell }}</template></div>
            <div class="muted">
              Warteschlange {{ stt.warteschlange }} · Antwortzeit
              <template v-if="stt.antwortzeit_s !== null">Ø {{ fmtSek(stt.antwortzeit_s) }} (letzte {{ stt.anzahl_gemessen }})</template>
              <template v-else>noch keine Messung</template>
            </div>
            <p v-for="m in meldungen('spracherkennung')" :key="m.text" :class="['hinweis', m.stufe]">{{ m.text }}</p>
          </td>
        </tr>

        <tr data-testid="technik-zeile-ablage">
          <td><span :class="['ampel', stufeVon('ablage')]" :title="STUFEN[stufeVon('ablage')]"></span></td>
          <th scope="row">Einsatzablage (NAS)</th>
          <td>
            <div class="pfad">{{ daten.ablage.pfad }}</div>
            <div class="muted">
              Beschreibbar: {{ jaNein(daten.ablage.beschreibbar) }} · Frei: {{ fmtBytes(daten.ablage.frei_bytes) }}
              <template v-if="daten.ablage.gesamt_bytes !== null"> von {{ fmtBytes(daten.ablage.gesamt_bytes) }}</template>
            </div>
            <div v-if="daten.ablage.haengt_seit_s !== null" class="muted">Antwortet seit {{ Math.round(daten.ablage.haengt_seit_s) }} s nicht</div>
            <div v-if="daten.ablage.letzter_fehler_at" class="muted">
              Letzter Fehler beim Absenden: {{ fmtZeit(daten.ablage.letzter_fehler_at) }}
            </div>
            <p v-for="m in meldungen('ablage')" :key="m.text" :class="['hinweis', m.stufe]">{{ m.text }}</p>
          </td>
        </tr>

        <tr data-testid="technik-zeile-lokal">
          <td><span :class="['ampel', stufeVon('lokal')]" :title="STUFEN[stufeVon('lokal')]"></span></td>
          <th scope="row">Rechner (lokal)</th>
          <td>
            <div class="pfad">{{ daten.lokal.pfad }}</div>
            <div class="muted">
              Frei: {{ fmtBytes(daten.lokal.frei_bytes) }} von {{ fmtBytes(daten.lokal.gesamt_bytes) }} · Datenbank:
              {{ fmtBytes(daten.lokal.datenbank_bytes) }}
            </div>
            <p v-for="m in meldungen('lokal')" :key="m.text" :class="['hinweis', m.stufe]">{{ m.text }}</p>
          </td>
        </tr>

        <tr data-testid="technik-zeile-verbindungen">
          <td></td>
          <th scope="row">Verbindungen</th>
          <td>{{ daten.verbindungen }} offene Live-Verbindung{{ daten.verbindungen === 1 ? "" : "en" }}</td>
        </tr>

        <tr data-testid="technik-zeile-server">
          <td></td>
          <th scope="row">Server</th>
          <td>
            <div>{{ daten.version ?? "Entwicklungsstand" }}</div>
            <div class="muted">Läuft seit {{ fmtDatumZeit(daten.laeuft_seit) }} · Serverzeit {{ fmtZeit(daten.stand) }}</div>
          </td>
        </tr>
      </tbody>
    </table>

    <footer>
      <span class="muted" data-testid="technik-stand">Stand: {{ daten ? fmtZeit(daten.stand) : "–" }}</span>
      <button class="secondary" data-testid="technik-jetzt-pruefen" :disabled="laeuft" @click="$emit('pruefen')">Jetzt prüfen</button>
    </footer>
  </aside>
</template>

<style scoped>
.panel {
  position: fixed;
  top: 64px;
  right: 16px;
  z-index: 20;
  width: min(620px, calc(100vw - 32px));
  max-height: calc(100vh - 96px);
  overflow: auto;
}
header,
footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}
footer {
  margin-top: 12px;
}
h2 {
  margin: 0;
  font-size: 1.1rem;
}
.fehler {
  margin-top: 8px;
  font-weight: 600;
}
table {
  width: 100%;
  border-collapse: collapse;
  margin-top: 8px;
}
table.veraltet {
  opacity: 0.45;
}
th,
td {
  text-align: left;
  vertical-align: top;
  padding: 8px;
  border-bottom: 1px solid var(--border);
}
td:first-child {
  width: 1%;
  padding-right: 0;
}
th {
  white-space: nowrap;
}
.pfad {
  overflow-wrap: anywhere;
}
.hinweis {
  margin: 6px 0 0;
  font-weight: 600;
}
.hinweis.warnung {
  color: var(--warn);
}
.hinweis.fehler {
  color: var(--danger);
}
.hinweis.ok {
  color: var(--ok);
}
</style>
