/* v4.31: my work on the staff app — work orders (start, photo before and after, hours, findings) and exhauster trips (pickup and
   discharge at the treatment works, each with the GPS position and a photo). */
import { useEffect, useState } from "react";
import { get, post } from "../api";
import { position } from "./common";

export default function FieldWork() {
  const [jobs, setJobs] = useState<any[]>([]), [trips, setTrips] = useState<any[]>([]), [stp, setStp] = useState<any[]>([]);
  const [err, setErr] = useState(""), [msg, setMsg] = useState("");
  const [open, setOpen] = useState<any>(null), [f, setF] = useState<any>({});
  const load = () => { get<any[]>("/ops/my/jobs").then(setJobs).catch((e) => setErr(e.message)); get<any[]>("/ops/my/exhauster").then(setTrips).catch(() => {}); get<any[]>("/ops/my/stp").then(setStp).catch(() => {}); };
  useEffect(load, []);
  const run = async (fn: () => Promise<any>, ok: string) => { setErr(""); try { await fn(); setMsg(ok); load(); } catch (e: any) { setErr(e.message); } };
  const photo = (no: string, stage: string, file: File) => { const fd = new FormData(); fd.append("stage", stage); fd.append("file", file); return post(`/ops/my/jobs/${no}/photos`, fd); };
  const asData = (file: File) => new Promise<string>((res) => { const r = new FileReader(); r.onload = () => res(String(r.result)); r.readAsDataURL(file); });
  const gps = async () => { const p = await position(); if (!p) throw new Error("Turn on location: the trip is recorded with the GPS position"); return { latitude: p.coords.latitude, longitude: p.coords.longitude }; };
  return <>
    {msg && <div className="callout ok" onClick={() => setMsg("")}>{msg}</div>}
    {err && <div className="err">{err}</div>}
    {trips.map((t) => <div key={t.id} className="card" style={{ marginBottom: 10, borderLeft: "4px solid #92400e" }}>
      <div className="small-note mono">{t.no} · {t.reg_no} · {String(t.scheduled_at).slice(11, 16)}</div><h2 style={{ margin: "2px 0" }}>{t.name}</h2>
      <div className="small-note">{t.landmark ?? ""} · {t.tank_m3} m³ · {t.phone}</div>
      {t.status === "SCHEDULED" && <label className="big button-like" style={{ display: "block", textAlign: "center", marginTop: 8 }}>At the tank — photo and GPS
        <input type="file" accept="image/*" capture="environment" style={{ display: "none" }} onChange={async (e) => { const file = e.target.files?.[0]; if (file) run(async () => post(`/ops/my/exhauster/${t.no}/pickup`, { ...(await gps()), photo: await asData(file) }), "Pickup recorded"); }} /></label>}
      {t.status === "ON_SITE" && <><label className="f">Discharged at<select value={f[t.no] ?? ""} onChange={(e) => setF({ ...f, [t.no]: e.target.value })}><option value="">choose the works…</option>{stp.map((w) => <option key={w.code} value={w.code}>{w.name}</option>)}</select></label>
        <label className="big button-like" style={{ display: "block", textAlign: "center", marginTop: 8 }}>At the plant — photo and GPS
          <input type="file" accept="image/*" capture="environment" style={{ display: "none" }} onChange={async (e) => { const file = e.target.files?.[0]; if (file) run(async () => post(`/ops/my/exhauster/${t.no}/discharge`, { works: f[t.no], m3: t.tank_m3, ...(await gps()), photo: await asData(file) }), "Discharge recorded"); }} /></label></>}
      {t.status === "DISCHARGED" && <div className="callout ok">Discharged: the office closes the trip.</div>}
    </div>)}
    {jobs.map((w) => <div key={w.id} className="card" style={{ marginBottom: 8 }}>
      <div style={{ display: "flex", justifyContent: "space-between" }}><b className="mono">{w.no}</b><span className={`badge ${w.priority === "P1" ? "bad" : "warn"}`}>{w.priority} · {w.status.toLowerCase().replace("_", " ")}</span></div>
      <div>{w.title}</div><div className="small-note">{w.asset_code ?? ""} {w.asset_name ?? ""}</div>
      {open !== w.no ? <button className="secondary small" onClick={() => { setOpen(w.no); setF({}); if (w.status !== "IN_PROGRESS") run(() => post(`/ops/my/jobs/${w.no}/start`, {}), "Started"); }}>Open the job card</button> : <>
        <div style={{ display: "flex", gap: 6, marginTop: 6 }}>{["BEFORE", "AFTER"].map((s) => <label key={s} className="secondary small button-like">Photo {s.toLowerCase()}<input type="file" accept="image/*" capture="environment" style={{ display: "none" }}
          onChange={(e) => e.target.files?.[0] && run(() => photo(w.no, s, e.target.files![0]), "Photo kept")} /></label>)}</div>
        <label className="f">Hours worked<input type="number" value={f.hours ?? ""} onChange={(e) => setF({ ...f, hours: e.target.value })} /></label>
        <button className="secondary small" onClick={() => run(() => post(`/ops/my/jobs/${w.no}/labour`, { hours: f.hours }), "Hours recorded")}>Record hours</button>
        <label className="f">What you found and did<input value={f.findings ?? ""} onChange={(e) => setF({ ...f, findings: e.target.value })} /></label>
        <button style={{ width: "100%", marginTop: 6 }} onClick={() => run(() => post(`/ops/my/jobs/${w.no}/complete`, { findings: f.findings }), "Done: your supervisor closes it")}>Job done</button></>}
    </div>)}
    {!jobs.length && !trips.length && <p className="small-note">Nothing assigned to you.</p>}
  </>;
}
