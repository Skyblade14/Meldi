const zeit = new Intl.DateTimeFormat("de-DE", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
const datumZeit = new Intl.DateTimeFormat("de-DE", { dateStyle: "short", timeStyle: "medium" });

export const fmtZeit = (iso: string | null) => (iso ? zeit.format(new Date(iso)) : "–");
export const fmtDatumZeit = (iso: string | null) => (iso ? datumZeit.format(new Date(iso)) : "–");
/** Zeit des Absendens am Handy auf Serverzeit umgerechnet, damit sie neben dem Eingang stimmt. */
export const abgesendetServerzeit = (n: { abgesendet_at: string | null; uhr_abweichung_s: number | null }) =>
  n.abgesendet_at ? new Date(new Date(n.abgesendet_at).getTime() + (n.uhr_abweichung_s ?? 0) * 1000).toISOString() : null;
export const fmtSek = (s: number) => `${s.toFixed(1).replace(".", ",")} s`;

/** Speichergrößen wie im Explorer: Basis 1024, deutsches Komma, eine Nachkommastelle ab KB. */
export function fmtBytes(bytes: number | null): string {
  if (bytes === null || !Number.isFinite(bytes)) return "–";
  const einheiten = ["B", "KB", "MB", "GB", "TB"];
  let wert = Math.max(0, bytes);
  let i = 0;
  // 1023,96 KB würde als „1024,0 KB“ erscheinen, deshalb mit der gerundeten Zahl vergleichen.
  while (Math.round(wert * 10) / 10 >= 1024 && i < einheiten.length - 1) {
    wert /= 1024;
    i++;
  }
  if (i === 0) return `${Math.round(wert)} B`;
  return `${wert.toFixed(1).replace(".", ",")} ${einheiten[i]}`;
}
