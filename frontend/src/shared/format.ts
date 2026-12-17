const zeit = new Intl.DateTimeFormat("de-DE", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
const datumZeit = new Intl.DateTimeFormat("de-DE", { dateStyle: "short", timeStyle: "medium" });

export const fmtZeit = (iso: string | null) => (iso ? zeit.format(new Date(iso)) : "–");
export const fmtDatumZeit = (iso: string | null) => (iso ? datumZeit.format(new Date(iso)) : "–");
/** Zeit des Absendens am Handy auf Serverzeit umgerechnet, damit sie neben dem Eingang stimmt. */
export const abgesendetServerzeit = (n: { abgesendet_at: string | null; uhr_abweichung_s: number | null }) =>
  n.abgesendet_at ? new Date(new Date(n.abgesendet_at).getTime() + (n.uhr_abweichung_s ?? 0) * 1000).toISOString() : null;
export const fmtSek = (s: number) => `${s.toFixed(1).replace(".", ",")} s`;
