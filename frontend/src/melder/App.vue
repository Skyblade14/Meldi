<script setup lang="ts">
import { computed, nextTick, onUnmounted, ref, watch } from "vue";
import { api, ApiError, ZEIT_PRUEFUNG_MS } from "@/shared/api";
import LoginForm from "@/shared/LoginForm.vue";
import type { Me } from "@/shared/types";
import { useSitzung } from "@/shared/useSitzung";
import MessageForm from "./MessageForm.vue";
import {
  alleEintraege,
  HOECHSTALTER_MS,
  leereAlles,
  leseAbmeldemarke,
  leseSitzung,
  loescheAbmeldemarke,
  loescheEintrag,
  raeumeAuf,
  schreibeAbmeldemarke,
  schreibeSitzung,
} from "./puffer";
import Rueckfrage, { type Aktion } from "./Rueckfrage.vue";
import { type Kontext, ordneZu, PRUEFUNG_INTERVALL_MS, useWarteschlange, verbunden } from "./useWarteschlange";
import WeitererMelder from "./WeitererMelder.vue";

/**
 * Ohne Antwort des ELW beim Start gilt die letzte Anmeldung aus dem Puffer (Plan 1.5). Der Code wird dafür nie
 * gespeichert, nur Name, Funktion und Einsatz. Eine Anmeldung ohne Änderung seit 48 h zählt nicht mehr. Wer sich ohne
 * Verbindung abgemeldet hat (Abmeldemarke), ist nicht angemeldet, auch wenn noch eine Sitzung im Puffer stünde.
 */
async function offlineAnmeldung(): Promise<Me | null> {
  if (await leseAbmeldemarke()) return null;
  const s = await leseSitzung();
  if (!s || Date.now() - Date.parse(s.aktualisiert_at) > HOECHSTALTER_MS) return null;
  return { name: s.name, rolle: "melder", funktion: s.funktion, einsatz: s.einsatz, einsatz_uid: s.einsatz_uid };
}

const {
  me,
  geladen,
  abgelaufen,
  offline,
  keineVerbindung,
  pruefeAnmeldung,
  angemeldet,
  abmelden: meldeAb,
} = useSitzung({ zeitMs: ZEIT_PRUEFUNG_MS, vorLaden: schliesseAbmeldungAb, offlineAnmeldung });

const darfErfassen = computed(() => !!me.value && me.value.rolle !== "beobachter");
/** Bleibt beim Ablauf der Sitzung stehen, damit das Formular samt Text bis zur neuen Anmeldung im Speicher bleibt. */
const formularFuer = ref<Me | null>(null);
const formular = ref<InstanceType<typeof MessageForm> | null>(null);
const qrOffen = ref(false);
/** Zählt hoch, wenn die App den Puffer verändert hat: Die Liste im Formular lädt dann neu. */
const pufferStand = ref(0);
const hinweise = ref<string[]>([]);
/** Name und Funktion für die Neuanmeldung, wenn Nachrichten einer anderen Person warten. */
const vorbelegung = ref<{ name: string; funktion: string } | null>(null);

// Solange der Server die Sitzung nicht bestätigt hat, wird nichts gesendet.
const kontext = (): Kontext | null =>
  me.value && me.value.rolle !== "beobachter" && !offline.value
    ? { einsatz_uid: me.value.einsatz_uid, name: me.value.name, funktion: me.value.funktion }
    : null;

const warteschlange = useWarteschlange(kontext, {
  nachVersand: (e) => {
    versand.value = e;
  },
});
const versand = ref<(typeof warteschlange)["letztesErgebnis"]["value"]>(null);

const nachrichten = (n: number) => `${n} ${n === 1 ? "Nachricht" : "Nachrichten"}`;

// --- Rückfragen ---

const rueckfrage = ref<{ text: string; aktionen: Aktion[]; antwort: (wert: string) => void } | null>(null);

function frage(text: string, aktionen: Aktion[]): Promise<string> {
  return new Promise((antwort) => {
    rueckfrage.value?.antwort("abbrechen"); // höchstens eine Frage zugleich
    rueckfrage.value = { text, aktionen, antwort };
  });
}

function beantworte(wert: string) {
  const r = rueckfrage.value;
  rueckfrage.value = null;
  r?.antwort(wert);
}

// --- Anmeldung und Puffer ---

/** Name, Funktion und Funktionsliste für die Knöpfe bei „An“ ohne Verbindung. Räumt dabei den Puffer auf. */
async function bereiteVor(m: Me) {
  try {
    // Nach einer Neuanmeldung gehört das offene Formular der neuen Person: Seinen Entwurf unter ihrem Namen sichern,
    // bevor die Rückfrage zu Einträgen anderer Personen ihn für fremd hält.
    await nextTick();
    await formular.value?.sichere();
    // Offline stammt `m` aus dem Puffer: Die Anmeldung bleibt, wie sie ist, und Rückfragen folgen nach der Rückkehr.
    if (!offline.value) {
      const bisher = await leseSitzung().catch(() => undefined);
      let funktionen: string[];
      try {
        funktionen = (await api.funktionen()).map((f) => f.name);
      } catch {
        funktionen = bisher?.einsatz_uid === m.einsatz_uid ? bisher.funktionen : [];
      }
      await schreibeSitzung({ name: m.name, funktion: m.funktion, einsatz: m.einsatz, einsatz_uid: m.einsatz_uid, funktionen });
    }

    const weg = await raeumeAuf(m.einsatz_uid);
    if (weg.andererEinsatz)
      hinweise.value.push(`${weg.andererEinsatz} nicht übermittelte ${weg.andererEinsatz === 1 ? "Nachricht" : "Nachrichten"} aus einem beendeten Einsatz verworfen`);
    if (weg.veraltet)
      hinweise.value.push(`${weg.veraltet} nicht übermittelte ${weg.veraltet === 1 ? "Nachricht" : "Nachrichten"} nach über 48 Stunden verworfen`);

    if (!offline.value) await frageNachFremden(m);
  } catch {
    // Ohne Puffer (z. B. privater Tab) arbeitet Meldi wie bisher.
  }
  pufferStand.value++;
  void warteschlange.pruefeVerbindung();
}

// Kommt die Verbindung zurück, entscheidet der Server, ob die Offline-Anmeldung noch gilt: Gültig, dann geht es mit
// dem neuen `me` normal weiter (`watch(me)` sendet). Abgelaufen (401), dann erscheint der Login, der Puffer bleibt.
watch(verbunden, async (da) => {
  if (da && offline.value && !(await pruefeAnmeldung())) verbunden.value = false; // der ELW antwortet doch nicht
});

/** Nie still unter fremdem Namen senden: Nachrichten einer anderen Person werden neu angemeldet oder gelöscht. */
async function frageNachFremden(m: Me) {
  const ich: Kontext = { einsatz_uid: m.einsatz_uid, name: m.name, funktion: m.funktion };
  const fremde = ordneZu(await alleEintraege(), ich).andere_person;
  const personen = new Map<string, typeof fremde>();
  for (const e of fremde) {
    const schluessel = `${e.absender.name.trim()}\n${e.absender.funktion.trim()}`;
    personen.set(schluessel, [...(personen.get(schluessel) ?? []), e]);
  }
  for (const liste of personen.values()) {
    const { name, funktion } = liste[0].absender;
    const wahl = await frage(`${nachrichten(liste.length)} von ${name} (${funktion}). Als ${name} neu anmelden, oder löschen?`, [
      { wert: "anmelden", label: `Als ${name} neu anmelden` },
      { wert: "loeschen", label: "Löschen", gefahr: true },
    ]);
    if (wahl === "loeschen") {
      for (const e of liste) await loescheEintrag(e.sende_id);
    } else if (wahl === "anmelden") {
      await formular.value?.sichere(); // Der Entwurf der aktuellen Person bleibt für sie im Puffer.
      vorbelegung.value = { name, funktion };
      try {
        await meldeAb();
      } catch {
        // Auch ohne Antwort des Servers: lokal abmelden
      }
      return;
    }
  }
}

watch(me, (m) => {
  if (m && m.rolle !== "beobachter") {
    formularFuer.value = m;
    vorbelegung.value = null;
    // Die erste erfolgreiche Prüfung der Verbindung stößt dann `watch(verbunden)` an.
    if (offline.value) verbunden.value = false;
    warteschlange.starte();
    void bereiteVor(m);
  } else {
    if (!abgelaufen.value) formularFuer.value = null; // Wer sich selbst abmeldet, gibt das Handy vielleicht weiter
    if (!abgelaufen.value) warteschlange.stoppe();
  }
  if (!m) qrOffen.value = false;
});

// --- Abmelden ohne Verbindung ---

let abmeldungLaeuft = false;
let abmeldeTimer: ReturnType<typeof setInterval> | undefined;

function stoppeAbmeldeversuche() {
  clearInterval(abmeldeTimer);
  abmeldeTimer = undefined;
  window.removeEventListener("online", schliesseAbmeldungAb);
}

/** Bis das ELW wieder antwortet: bei `online` und alle 15 s erneut versuchen. */
function planeAbmeldeversuche() {
  if (abmeldeTimer) return;
  abmeldeTimer = setInterval(() => void schliesseAbmeldungAb(), PRUEFUNG_INTERVALL_MS);
  window.addEventListener("online", schliesseAbmeldungAb);
}

/**
 * Abmelden ohne Verbindung leert den Puffer, aber die Serversitzung (Cookie) lebt weiter: Nach dem Neuladen wäre die
 * Person wieder angemeldet, auch wenn das Handy inzwischen weitergegeben wurde. Die Marke im Puffer merkt sich das,
 * bis der ELW erreichbar ist: beim Start der Seite (vor der Prüfung der Anmeldung) oder sofort bei der Rückkehr.
 */
async function schliesseAbmeldungAb(): Promise<void> {
  if (abmeldungLaeuft) return; // `online` und Zeitgeber kommen oft zugleich: Nur ein Versuch, sonst ein überflüssiges 401
  abmeldungLaeuft = true;
  try {
    if (!(await leseAbmeldemarke())) return stoppeAbmeldeversuche();
    if (me.value) {
      // Inzwischen neu angemeldet: Das Cookie gehört zur neuen Sitzung und bleibt.
      await loescheAbmeldemarke();
      return stoppeAbmeldeversuche();
    }
    try {
      await api.logout();
    } catch (e) {
      if (e instanceof ApiError && e.status === 0) return planeAbmeldeversuche(); // das ELW antwortet noch nicht
      // Eine Antwort des Servers (z. B. 401: Sitzung schon weg) genügt: Es gibt nichts mehr zu beenden.
    }
    await loescheAbmeldemarke();
    stoppeAbmeldeversuche();
    keineVerbindung.value = false; // Die Sitzung ist beendet: weiter mit dem Login statt mit der Meldung
  } catch {
    // Kein Puffer: Es gibt keine Marke.
  } finally {
    abmeldungLaeuft = false;
  }
}

onUnmounted(stoppeAbmeldeversuche);

const neuLaden = () => location.reload();

async function abmelden() {
  await formular.value?.sichere(); // auch der Stand, der noch nicht gespeichert war, zählt als offen
  const offen = (await alleEintraege().catch(() => [])).length;
  if (offen) {
    const wahl = await frage(`${nachrichten(offen)} nicht übermittelt. Trotzdem abmelden und löschen?`, [
      { wert: "abmelden", label: "Abmelden und löschen", gefahr: true },
      { wert: "abbrechen", label: "Abbrechen" },
    ]);
    if (wahl !== "abmelden") return;
  }
  // Ab hier schreibt das Formular nichts mehr, ein noch laufender Schreibzugriff ist abgewartet.
  await formular.value?.schliesse();
  // Aus dem Puffer angemeldet heißt: Der ELW hat nicht geantwortet, die Serversitzung lebt also noch.
  let sitzungBleibt = offline.value;
  try {
    await meldeAb();
  } catch (e) {
    // Ohne Antwort des ELW lebt die Serversitzung weiter. Eine Antwort wie 401 heißt: Sie ist schon beendet.
    sitzungBleibt = !(e instanceof ApiError && e.status === 401);
  }
  await nextTick();
  try {
    await leereAlles();
    if (sitzungBleibt) await schreibeAbmeldemarke(); // nur die Marke, keine Person
  } catch {
    // kein Puffer, nichts zu löschen
  }
  if (sitzungBleibt) planeAbmeldeversuche();
  hinweise.value = [];
  pufferStand.value++;
}
</script>

<template>
  <header class="top">
    <strong>Meldi</strong>
    <template v-if="me && darfErfassen">
      <span class="wer">{{ offline ? "Offline · " : "" }}{{ me.funktion }} · {{ me.name }}</span>
      <button class="secondary" @click="abmelden">Abmelden</button>
    </template>
  </header>
  <p v-if="!verbunden" class="offline-leiste" role="status" data-testid="offline-leiste">
    Keine Verbindung zum ELW, Nachrichten werden gesammelt
  </p>
  <main v-if="geladen">
    <p v-for="h in hinweise" :key="h" class="hinweis card" role="note" data-testid="hinweis">
      <span>{{ h }}</span>
      <button class="secondary" @click="hinweise = hinweise.filter((x) => x !== h)">OK</button>
    </p>
    <!-- v-show am Element, nicht an MessageForm: Bei mehreren Wurzelknoten ignoriert Vue es still, und das Formular
         ließe sich während der Neuanmeldung mit dem alten Cookie absenden. -->
    <div v-if="formularFuer" v-show="darfErfassen">
      <MessageForm
        ref="formular"
        :me="formularFuer"
        :versende="warteschlange.versende"
        :versand="versand"
        :puffer-stand="pufferStand"
      />
    </div>
    <button v-if="darfErfassen && !offline" class="secondary weiter" @click="qrOffen = true">Weiteren Melder hinzufügen</button>
    <WeitererMelder v-if="qrOffen && darfErfassen" @schliessen="qrOffen = false" />
    <div v-if="keineVerbindung && !me" class="card keine-verbindung" role="alert" data-testid="keine-verbindung">
      <p>Keine Verbindung zum ELW. Seite neu laden, sobald das ELW-WLAN erreichbar ist.</p>
      <button @click="neuLaden">Neu laden</button>
    </div>
    <LoginForm
      v-else-if="!darfErfassen"
      titel="Anmelden als Melder"
      rolle="melder"
      :standard-name="vorbelegung?.name"
      :standard-funktion="vorbelegung?.funktion"
      :hinweis="
        vorbelegung
          ? `Es warten nicht übermittelte Nachrichten von ${vorbelegung.name} (${vorbelegung.funktion}). Bitte als ${vorbelegung.name} anmelden.`
          : abgelaufen
            ? 'Anmeldung abgelaufen. Bitte neu anmelden, der eingegebene Text bleibt erhalten.'
            : undefined
      "
      @angemeldet="angemeldet"
    />
  </main>
  <Rueckfrage v-if="rueckfrage" :text="rueckfrage.text" :aktionen="rueckfrage.aktionen" @wahl="beantworte" />
</template>

<style scoped>
.top {
  position: sticky;
  top: 0;
  z-index: 10;
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 10px 16px;
  padding-top: max(10px, env(safe-area-inset-top));
  background: var(--accent);
  color: var(--on-accent);
}
.wer {
  flex: 1;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 0.9rem;
}
.top .secondary {
  min-height: 44px;
  background: transparent;
  color: inherit;
  border-color: currentColor;
}
.offline-leiste {
  position: sticky;
  top: 64px;
  z-index: 9;
  margin: 0;
  padding: 8px 16px;
  background: var(--warn-bg);
  color: var(--warn);
  font-weight: 600;
  text-align: center;
}
.hinweis {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin: 0 0 16px;
  border-color: var(--warn);
}
.keine-verbindung button {
  width: 100%;
  min-height: 44px;
}
.weiter {
  width: 100%;
  min-height: 44px;
  margin-top: 24px;
}
main {
  padding: 16px;
  max-width: 640px;
  margin: 0 auto;
}
</style>
