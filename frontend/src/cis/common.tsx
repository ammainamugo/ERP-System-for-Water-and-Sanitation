import { MiniMap, googleSatellite, googleStreetView } from "./geo";
import { ReactNode } from "react";
import { Bar, CartesianGrid, ComposedChart, Line, ResponsiveContainer, Tooltip, XAxis, YAxis, Area } from "recharts";
import { useAuth } from "../auth";
import { monthShort, n0 } from "../format";
import { Icon } from "../icons";

/** The signed-in user, shown where actions are recorded under their name. */
export function UserBox() {
  const { me } = useAuth();
  if (!me) return null;
  return <div className="user-chip" title="Every action is recorded in the audit trail under your name"><span className="dot" />{me.full_name}<small>{me.profile}</small></div>;
}

export const STATUS_TONE: Record<string, string> = {
  OK: "ok", ACCEPTED: "ok", CORRECTED: "ok", FLAGGED: "bad", REREAD: "warn", ESTIMATE: "info", SERVICE: "warn",
  ISSUED: "ok", CANCEL_PENDING: "warn", CANCELLED: "bad", QUEUED: "warn", ASSIGNED: "info", DONE: "ok", REPLACE: "bad",
  READING: "info", DRAFT: "warn", BILLED: "ok",
};
export const Status = ({ s }: { s?: string | null }) => s ? <span className={`badge ${STATUS_TONE[s] ?? ""}`}>{s.replace(/_/g, " ").toLowerCase()}</span> : null;

export function Flags({ flags, text }: { flags?: string[] | null; text?: Record<string, string> }) {
  if (!flags?.length) return <span className="muted">–</span>;
  return <span className="flag-list">{flags.map((f) => (
    <span key={f} className={`badge ${["NEGATIVE", "VERY_HIGH", "NO_PREVIOUS"].includes(f) ? "bad" : "warn"}`} title={text?.[f]}>{f.replace(/_/g, " ").toLowerCase()}</span>
  ))}</span>;
}

export function Modal({ title, onClose, children, wide }: { title: ReactNode; onClose: () => void; children: ReactNode; wide?: boolean }) {
  return (
    <div className="modal-back" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div className={`modal ${wide ? "wide" : ""}`}>
        <div className="modal-head"><h2 style={{ margin: 0, flex: 1 }}>{title}</h2>
          <button className="ghost" onClick={onClose} aria-label="Close"><Icon name="x" /></button></div>
        <div style={{ marginTop: 12 }}>{children}</div>
      </div>
    </div>
  );
}

/** Monthly consumption with the moving average of actual readings and the acceptance band the rules apply. */
export function ConsumptionChart({ history, current, rules, height = 230 }: {
  history: any[]; current?: { period: string; m3: number | null; low?: number | null; high?: number | null } | null; rules: any; height?: number;
}) {
  const win = rules?.window ?? 6;
  const acts: number[] = [];
  const data = history.map((h: any) => {
    const avg = acts.length ? acts.slice(-win).reduce((a, b) => a + b, 0) / Math.min(acts.length, win) : null;
    if (h.kind === "ACTUAL" && h.consumption !== null) acts.push(Number(h.consumption));
    const hi = avg === null ? null : Math.max(avg * (rules?.high_factor ?? 2), avg + (rules?.abs_tolerance_m3 ?? 5));
    const lo = avg === null ? null : Math.max(0, Math.min(avg * (rules?.low_factor ?? 0.4), avg - (rules?.abs_tolerance_m3 ?? 5)));
    return { p: monthShort(h.period), actual: h.kind === "ACTUAL" ? Number(h.consumption) : null,
      est: h.kind !== "ACTUAL" && h.consumption !== null ? Number(h.consumption) : null, avg, band: avg === null ? null : [lo, hi] };
  });
  if (current) data.push({ p: monthShort(current.period) + " ●", actual: null, est: null, avg: null, band: current.low != null ? [current.low, current.high] : null,
    cur: current.m3 } as any);
  return (
    <div style={{ height }}>
      <ResponsiveContainer>
        <ComposedChart data={data} margin={{ top: 6, right: 8, left: -12, bottom: 0 }} barCategoryGap={3}>
          <CartesianGrid stroke="#eef1f5" vertical={false} />
          <XAxis dataKey="p" tick={{ fontSize: 10.5 }} interval="preserveStartEnd" />
          <YAxis tick={{ fontSize: 10.5 }} />
          <Tooltip formatter={(v: any, k: any) => [Array.isArray(v) ? `${n0(v[0])} – ${n0(v[1])} m³` : `${n0(v)} m³`, k]} />
          <Area dataKey="band" name="Accepted range" fill="#1E73BE" fillOpacity={0.1} stroke="none" isAnimationActive={false} />
          <Bar stackId="m" dataKey="actual" name="Actual" fill="#1E73BE" radius={[3, 3, 0, 0]} isAnimationActive={false} />
          <Bar stackId="m" dataKey="est" name="Estimated" fill="#9AA5B1" radius={[3, 3, 0, 0]} isAnimationActive={false} />
          <Bar stackId="m" dataKey="cur" name="This reading" fill="#D9480F" radius={[3, 3, 0, 0]} isAnimationActive={false} />
          <Line dataKey="avg" name={`Moving average (${win})`} stroke="#1F2933" strokeWidth={2} dot={false} isAnimationActive={false} connectNulls />
        </ComposedChart>
      </ResponsiveContainer>
    </div>
  );
}

/** Directions link target. Clicks on it open the in-app route (geo.tsx DirectionsHost) unless the user picked Google Maps. */
export const directions = (lat: number, lon: number) => `https://www.google.com/maps/dir/?api=1&destination=${lat},${lon}`;

export function MapBox({ lat, lon, height = 220 }: { lat?: number | null; lon?: number | null; height?: number }) {
  if (lat == null || lon == null || Number(lat) === 0) return <div className="muted small-note">No GPS position recorded for this meter yet. The first field reading with GPS records it.</div>;
  return (
    <div>
      <MiniMap lat={Number(lat)} lon={Number(lon)} height={height} />
      <div className="small-note" style={{ marginTop: 4 }}>{Number(lat).toFixed(6)}, {Number(lon).toFixed(6)} ·{" "}
        <a href={directions(lat, lon)} target="_blank" rel="noreferrer">Directions</a> ·{" "}
        <a href={googleSatellite(Number(lat), Number(lon), 20)} target="_blank" rel="noreferrer">Google Maps</a> ·{" "}
        <a href={googleStreetView(Number(lat), Number(lon))} target="_blank" rel="noreferrer">Street View</a></div>
    </div>
  );
}

export const thisMonth = () => { const d = new Date(); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-01`; };

/** Phone photo -> JPEG data URL, longest side 1280 px. */
export async function shrink(file: File): Promise<string> {
  const img = await new Promise<HTMLImageElement>((res, rej) => { const i = new Image(); i.onload = () => res(i); i.onerror = rej; i.src = URL.createObjectURL(file); });
  const s = Math.min(1, 1280 / Math.max(img.width, img.height));
  const c = document.createElement("canvas"); c.width = Math.round(img.width * s); c.height = Math.round(img.height * s);
  c.getContext("2d")!.drawImage(img, 0, 0, c.width, c.height);
  return c.toDataURL("image/jpeg", 0.72);
}

export const position = () => new Promise<GeolocationPosition | null>((res) => {
  if (!navigator.geolocation) return res(null);
  navigator.geolocation.getCurrentPosition(res, () => res(null), { enableHighAccuracy: true, timeout: 15000, maximumAge: 30000 });
});

export function PhotoInput({ label, value, onChange }: { label: string; value: string | null; onChange: (v: string | null) => void }) {
  return (
    <label className="f photo-in">{label}
      <input type="file" accept="image/*" capture="environment" onChange={async (e) => { const f = e.target.files?.[0]; if (f) onChange(await shrink(f)); }} />
      {value && <img src={value} alt="" />}
    </label>
  );
}

export const Photo = ({ src, label }: { src?: string | null; label: string }) => src ? (
  <a href={`/api/cis/photos/${src}`} target="_blank" rel="noreferrer" className="photo-tile"><img src={`/api/cis/photos/${src}`} alt={label} /><span>{label}</span></a>
) : <div className="photo-tile empty"><span>{label}: none</span></div>;
