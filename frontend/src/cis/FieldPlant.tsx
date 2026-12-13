/* v4.31: the plant log on the staff app — the works' bulk meter, pump hours, power and chemicals every morning (kept on the
   phone when there is no network), and the day's water-quality tests. */
import { useEffect, useState } from "react";
import { get } from "../api";

export default function FieldPlant({ send }: { send: (url: string, body: any, label: string) => Promise<any> }) {
  const [works, setWorks] = useState<any[]>([]), [params, setParams] = useState<any[]>([]);
  const [f, setF] = useState<any>({ log_date: new Date().toISOString().slice(0, 10) });
  const [t, setT] = useState<any>({});
  const [err, setErr] = useState(""), [msg, setMsg] = useState("");
  useEffect(() => {
    get<any[]>("/ops/works").then((w) => { setWorks(w); const mine = w.find((x) => x.active); if (mine) { setF((o: any) => ({ ...o, works: mine.code })); setT({ works: mine.code }); } }).catch((e) => setErr(e.message));
    get<any[]>("/ops/params").then(setParams).catch(() => {});
  }, []);
  const w = works.find((x) => x.code === f.works);
  const run = async (fn: () => Promise<any>, ok: (r: any) => string) => { setErr(""); try { const r = await fn(); setMsg(ok(r)); } catch (e: any) { setErr(e.message); } };
  const n = (k: string, label: string, obj = f, set = setF) => <label className="f">{label}<input type="number" inputMode="decimal" value={obj[k] ?? ""} onChange={(e) => set({ ...obj, [k]: e.target.value })} /></label>;
  return <>
    {msg && <div className="callout ok" onClick={() => setMsg("")}>{msg}</div>}
    {err && <div className="err">{err}</div>}
    <div className="card">
      <label className="f">Works<select value={f.works ?? ""} onChange={(e) => { setF({ ...f, works: e.target.value }); setT({ ...t, works: e.target.value }); }}>{works.filter((x) => x.active).map((x) => <option key={x.code} value={x.code}>{x.name}</option>)}</select></label>
      {w && <div className="small-note">Last log {w.last_log ?? "never"} · due by 10:00 every day</div>}
      <label className="f">Day<input type="date" value={f.log_date} onChange={(e) => setF({ ...f, log_date: e.target.value })} /></label>
      {n("meter_start", "Bulk meter at start")}{n("meter_end", "Bulk meter now")}
      {f.meter_start && f.meter_end && <div className="small-note">= {Number(f.meter_end) - Number(f.meter_start)} m³</div>}
      <label className="f">Pump (asset code)<input value={f.pump ?? ""} onChange={(e) => setF({ ...f, pump: e.target.value.toUpperCase() })} /></label>{n("hours", "Its run hours")}
      {n("kwh", "Energy (kWh)")}{n("supply_hours", "Hours of supply")}
      <label className="f">Chemical<input value={f.chem ?? ""} placeholder="HTH, alum…" onChange={(e) => setF({ ...f, chem: e.target.value })} /></label>{n("qty", "Quantity (kg)")}
      <button className="big" style={{ width: "100%", marginTop: 8 }} onClick={() => run(() => send("/ops/logs", { works: f.works, log_date: f.log_date, meter_start: f.meter_start, meter_end: f.meter_end, kwh: f.kwh, supply_hours: f.supply_hours, source: "APP",
        pumps: f.pump ? [{ asset: f.pump, hours: f.hours }] : [], chemicals: f.chem ? [{ code: f.chem.toUpperCase(), name: f.chem, qty: f.qty, unit: "kg" }] : [] }, `Plant log ${f.works} ${f.log_date}`),
        (r) => r?.queued ? "Saved on the phone: it goes when the network returns" : r?.pm_opened?.length ? `Logged. Service due: job ${r.pm_opened.join(", ")} opened` : "Logged")}>Send the log</button>
    </div>
    <h3>Water quality</h3>
    <div className="card">
      <label className="f">Test<select value={t.param ?? ""} onChange={(e) => setT({ ...t, param: e.target.value })}><option value="">choose…</option>{params.filter((p) => (w?.kind === "STP") === (p.kind === "EFFLUENT")).map((p) => <option key={p.code} value={p.code}>{p.name} ({p.min_value != null ? `${p.min_value}–` : "≤ "}{p.max_value ?? ""} {p.unit ?? ""})</option>)}</select></label>
      {n("value", "Result", t, setT)}<label className="f">Point<input value={t.point ?? ""} placeholder="outlet, reservoir, tap at…" onChange={(e) => setT({ ...t, point: e.target.value })} /></label>
      <button style={{ width: "100%", marginTop: 8 }} onClick={() => run(() => send("/ops/tests", t, `Test ${t.param}`), (r) => r?.queued ? "Saved on the phone" : r.passed ? "Within the limit" : r.ticket_ref ? `FAILED: incident ${r.ticket_ref} opened — follow the incident plan` : "Outside the limit: recorded")}>Record</button>
    </div>
  </>;
}
