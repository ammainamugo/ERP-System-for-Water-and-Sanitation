/** Measurement units, one way everywhere (v4.10) — same rules as backend/app/units.py.
 *  money KES · volume m³ · energy kWh · count No. · rates KES/m³, kWh/m³ · time days, hours · share % */
export const UNITS = { money: "KES", volume: "m³", energy: "kWh", count: "No.", distance: "m" } as const;
const PARTS: [RegExp, string][] = [[/^(kshs?\.?|kes)$/i, "KES"], [/^(m3|m\^3|cu\.? ?m|cubic met(re|er)s?)$/i, "m³"], [/^kwh$/i, "kWh"],
  [/^(no\.?|nos\.?|#|number)$/i, "No."], [/^days?$/i, "days"], [/^(hours?|hrs?)$/i, "hours"]];
export function normalizeUnit(u?: string | null): string {
  if (!u) return "";
  return u.split("/").map((p) => { const s = p.trim(); const hit = PARTS.find(([rx]) => rx.test(s)); return hit ? hit[1] : s; }).join("/");
}
