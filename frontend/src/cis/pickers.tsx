import { useEffect, useRef, useState } from "react";
import L from "leaflet";
import "leaflet/dist/leaflet.css";
import { shrink } from "./common";
import { bestFix, drawFix, makeMap, DEFAULT_CENTER } from "./geo";

export type Att = { kind: string; name: string; data: string };

export const toDataUrl = (f: File) => new Promise<string>((res, rej) => { const r = new FileReader(); r.onload = () => res(String(r.result)); r.onerror = rej; r.readAsDataURL(f); });

/** Attach documents (PDF or photo); photos are shrunk before upload. */
export function DocPicker({ kinds, value, onChange, required = [], allowed }: {
  kinds: Record<string, string>; value: Att[]; onChange: (v: Att[]) => void; required?: string[]; allowed?: string[];
}) {
  const [kind, setKind] = useState((allowed ?? Object.keys(kinds))[0]);
  const [err, setErr] = useState("");
  const add = async (f: File) => {
    setErr("");
    if (f.size > 8 * 1024 * 1024 && !f.type.startsWith("image/")) { setErr("Files must be under 8 MB"); return; }
    const data = f.type.startsWith("image/") ? await shrink(f) : await toDataUrl(f);
    onChange([...value, { kind, name: f.name, data }]);
  };
  const missing = required.filter((k) => !value.some((v) => v.kind === k || (k === "OWNERSHIP" && ["TITLE_DEED", "ALLOTMENT_LETTER", "SALE_AGREEMENT"].includes(v.kind))));
  return (
    <div className="doc-picker">
      <div style={{ display: "flex", gap: 8, alignItems: "end", flexWrap: "wrap" }}>
        <label className="f">Document<select value={kind} onChange={(e) => setKind(e.target.value)}>{(allowed ?? Object.keys(kinds)).map((k) => <option key={k} value={k}>{kinds[k]}</option>)}</select></label>
        <label className="f file-btn">Choose file (PDF or photo)<input type="file" accept="application/pdf,image/*" onChange={(e) => { const f = e.target.files?.[0]; if (f) add(f); e.target.value = ""; }} /></label>
      </div>
      {err && <div className="err">{err}</div>}
      {value.length > 0 && <ul className="doc-list">{value.map((v, i) => <li key={i}><b>{kinds[v.kind] ?? v.kind}</b> · {v.name}
        <button type="button" className="ghost small" onClick={() => onChange(value.filter((_, j) => j !== i))}>remove</button></li>)}</ul>}
      {missing.length > 0 && <div className="small-note">Still needed: {missing.map((m) => m === "OWNERSHIP" ? "proof of ownership (title deed, sale agreement or allotment letter)" : kinds[m] ?? m).join("; ")}</div>}
    </div>
  );
}

/** Pick the GPS point of a premises: the phone's GPS (it waits for a good fix and shows the accuracy), a tap on the map,
 *  or drag the pin. Satellite view helps to put the pin on the right roof. */
export function PointPicker({ lat, lon, onChange, height = 280 }: { lat?: number | null; lon?: number | null; onChange: (lat: number, lon: number, acc?: number) => void; height?: number }) {
  const el = useRef<HTMLDivElement>(null);
  const map = useRef<L.Map | null>(null);
  const mk = useRef<L.Marker | null>(null);
  const fixLayer = useRef<L.LayerGroup | null>(null);
  const cb = useRef(onChange); cb.current = onChange;
  const stop = useRef<(() => void) | null>(null);
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState(false);
  const [acc, setAcc] = useState<number | null>(null);
  useEffect(() => {
    if (!el.current || map.current) return;
    const m = makeMap(el.current, { center: lat != null && lon != null ? [lat, lon] : DEFAULT_CENTER, zoom: lat ? 18 : 13 });
    fixLayer.current = L.layerGroup().addTo(m);
    m.on("click", (e: any) => { setAcc(null); cb.current(+e.latlng.lat.toFixed(6), +e.latlng.lng.toFixed(6)); setMsg("Point set on the map — drag the pin to adjust"); });
    map.current = m;
    return () => { stop.current?.(); m.remove(); map.current = null; };
  }, []);
  useEffect(() => {
    const m = map.current;
    if (!m || lat == null || lon == null) return;
    if (!mk.current) {
      mk.current = L.marker([lat, lon], { draggable: true, icon: L.divIcon({ className: "pin-icon", html: "<span></span>", iconSize: [26, 26], iconAnchor: [13, 26] }) }).addTo(m);
      mk.current.on("dragend", () => { const p = mk.current!.getLatLng(); setAcc(null); cb.current(+p.lat.toFixed(6), +p.lng.toFixed(6)); setMsg("Pin moved"); });
    } else mk.current.setLatLng([lat, lon]);
    if (!m.getBounds().pad(-0.2).contains([lat, lon])) m.setView([lat, lon], Math.max(m.getZoom(), 18));
  }, [lat, lon]);
  const here = () => {
    if (busy) { stop.current?.(); return; }
    setBusy(true); setMsg("Getting a GPS fix — stand still outside if you can…");
    stop.current = bestFix((f) => {
      setAcc(f.acc);
      if (fixLayer.current) drawFix(fixLayer.current, f);
      cb.current(f.lat, f.lon, f.acc);
      if (map.current) map.current.setView([f.lat, f.lon], Math.max(map.current.getZoom(), 18));
      if (!f.final) setMsg(`±${Math.round(f.acc)} m — improving…`);
    }, { target: 8, maxMs: 30000, done: (best, why) => {
      setBusy(false); stop.current = null;
      setMsg(!best ? why : best.acc <= 8 ? `Good fix: ±${Math.round(best.acc)} m` : `Best fix ±${Math.round(best.acc)} m${why === "cancel" ? "" : " (weak signal)"} — check the pin on the satellite view and drag it if needed`);
    } });
  };
  return (
    <div>
      <div style={{ display: "flex", gap: 8, alignItems: "center", marginBottom: 6, flexWrap: "wrap" }}>
        <button type="button" className="secondary small" onClick={here}>{busy ? "Stop — use this fix" : "Use my current location"}</button>
        <span className="small-note">{msg || "…or tap the premises on the map, then drag the pin"}</span>
        {lat != null && <span className="small-note mono">{lat}, {lon}{acc != null ? ` · ±${Math.round(acc)} m` : ""}</span>}
        {acc != null && <span className={`badge ${acc <= 10 ? "ok" : acc <= 30 ? "warn" : "bad"}`}>{acc <= 10 ? "accurate" : acc <= 30 ? "fair" : "poor"}</span>}
      </div>
      <div ref={el} style={{ height, borderRadius: 10, border: "1px solid var(--line)" }} />
    </div>
  );
}
