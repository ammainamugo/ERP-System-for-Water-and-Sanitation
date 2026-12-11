const nf0 = new Intl.NumberFormat("en-KE", { maximumFractionDigits: 0 });
const nf2 = new Intl.NumberFormat("en-KE", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

export const n0 = (v: any) => (v === null || v === undefined || v === "" ? "–" : nf0.format(Number(v)));
export const n2 = (v: any) => (v === null || v === undefined || v === "" ? "–" : nf2.format(Number(v)));
export const kes = (v: any) => (v === null || v === undefined ? "–" : `KES ${nf0.format(Number(v))}`);
export const pct = (v: any, d = 1) =>
  v === null || v === undefined || Number.isNaN(Number(v)) ? "–" : `${(Number(v) * 100).toFixed(d)}%`;

export const compact = (v: any) => {
  const x = Number(v);
  if (v === null || v === undefined || Number.isNaN(x)) return "–";
  const a = Math.abs(x);
  if (a >= 1e9) return (x / 1e9).toFixed(2) + "B";
  if (a >= 1e6) return (x / 1e6).toFixed(2) + "M";
  if (a >= 1e3) return (x / 1e3).toFixed(1) + "K";
  return x.toFixed(0);
};

export const month = (iso?: string | null) => {
  if (!iso) return "–";
  const d = new Date(iso.slice(0, 10) + "T00:00:00");
  return d.toLocaleDateString("en-GB", { month: "short", year: "numeric" });
};
export const monthShort = (iso: string) => {
  const d = new Date(iso.slice(0, 10) + "T00:00:00");
  return d.toLocaleDateString("en-GB", { month: "short", year: "2-digit" });
};
export const dateTime = (iso?: string | null) =>
  iso ? new Date(iso).toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" }) : "–";

export const varClass = (v: any, threshold = 0.2) => {
  if (v === null || v === undefined) return "";
  const x = Number(v);
  if (Math.abs(x) >= threshold) return x > 0 ? "var-up-strong" : "var-down-strong";
  return "";
};
