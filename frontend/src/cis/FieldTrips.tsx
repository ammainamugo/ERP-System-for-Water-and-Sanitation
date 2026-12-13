/* v4.30: trips on the staff app. Anyone asks for a vehicle for a job; a driver sees the trips given to them, records the odometer
   when leaving and when back. The trip's kilometres are charged to what it was for. */
import { useEffect, useState } from "react";
import { get, post } from "../api";
import { dateTime, n0 } from "../format";
import { useAuth } from "../auth";

export default function FieldTrips() {
  const { me } = useAuth();
  const [mine, setMine] = useState<any[]>([]);
  const [opt, setOpt] = useState<any>(null);
  const [f, setF] = useState<any>(null);
  const [err, setErr] = useState(""), [msg, setMsg] = useState("");
  const load = () => get<any[]>("/fleet/my/tickets").then(setMine).catch((e) => setErr(e.message));
  useEffect(() => { load(); get("/fleet/my/options").then(setOpt).catch(() => {}); }, []);
  const run = async (fn: () => Promise<any>, ok: string) => { setErr(""); try { await fn(); setMsg(ok); load(); } catch (e: any) { setErr(e.message); } };
  const driving = mine.filter((t) => t.driver?.toLowerCase() === me?.username?.toLowerCase() && ["APPROVED", "OUT"].includes(t.status));
  return <>
    {msg && <div className="callout ok" onClick={() => setMsg("")}>{msg}</div>}
    {err && <div className="err">{err}</div>}
    {driving.map((t) => <div key={t.id} className="card" style={{ marginBottom: 10, borderLeft: "4px solid var(--accent, #0e7c86)" }}>
      <div className="small-note mono">{t.no} · {t.reg_no}</div><h2 style={{ margin: "2px 0" }}>{t.purpose}</h2>
      <div className="small-note">{t.target_kind.toLowerCase()} {t.target}{t.destination ? ` · to ${t.destination}` : ""} · leaves {dateTime(t.depart_at)}</div>
      {t.status === "APPROVED" ? <button className="big" style={{ width: "100%", marginTop: 8 }} onClick={() => { const o = prompt("Odometer now (km)"); if (o) run(() => post(`/fleet/my/tickets/${t.id}/start`, { odometer: o }), "Have a safe trip"); }}>Leaving — record the odometer</button>
        : <button className="big" style={{ width: "100%", marginTop: 8 }} onClick={() => { const o = prompt("Odometer now (km)"); if (o) run(() => post(`/fleet/my/tickets/${t.id}/finish`, { odometer: o }), "Trip closed"); }}>Back — record the odometer (out at {n0(t.odo_out)})</button>}
    </div>)}
    {!f ? <button className="big" style={{ width: "100%" }} onClick={() => setF({ target_kind: opt?.jobs?.length ? "JOB" : "WORK", target: opt?.jobs?.[0]?.job_no ?? "" })}>Ask for a vehicle</button>
      : <div className="card">
        <label>What for<input value={f.purpose ?? ""} onChange={(e) => setF({ ...f, purpose: e.target.value })} placeholder="Install meters at Kabati" /></label>
        <label>Charged to<select value={f.target_kind} onChange={(e) => setF({ ...f, target_kind: e.target.value, target: "" })}>{Object.entries(opt?.targets ?? {}).map(([k, l]) => <option key={k} value={k}>{l as string}</option>)}</select></label>
        <label>{f.target_kind === "JOB" ? "My job" : "Reference"}{f.target_kind === "JOB" && opt?.jobs?.length
          ? <select value={f.target} onChange={(e) => setF({ ...f, target: e.target.value })}>{opt.jobs.map((j: any) => <option key={j.job_no} value={j.job_no}>{j.job_no} · {j.name ?? j.acc_no}</option>)}</select>
          : <input value={f.target ?? ""} onChange={(e) => setF({ ...f, target: e.target.value })} />}</label>
        <label>Destination<input value={f.destination ?? ""} onChange={(e) => setF({ ...f, destination: e.target.value })} /></label>
        <label>Leaving<input type="datetime-local" value={f.depart_at ?? ""} onChange={(e) => setF({ ...f, depart_at: e.target.value })} /></label>
        <div style={{ display: "flex", gap: 8, marginTop: 10 }}><button style={{ flex: 1 }} onClick={() => run(() => post("/fleet/my/tickets", f).then(() => setF(null)), "Sent to the transport office")}>Send</button>
          <button className="secondary" onClick={() => setF(null)}>Back</button></div>
      </div>}
    <h3>My trips</h3>
    {mine.map((t) => <div key={t.id} className="card" style={{ marginBottom: 8 }}>
      <div style={{ display: "flex", justifyContent: "space-between" }}><b className="mono">{t.no}</b><span className={`badge ${t.status === "CLOSED" ? "ok" : t.status === "REQUESTED" ? "warn" : t.status === "REJECTED" ? "bad" : "info"}`}>{t.status.toLowerCase()}</span></div>
      <div>{t.purpose}</div><div className="small-note">{t.reg_no ? `${t.reg_no} · ${t.driver}` : "waiting for a vehicle"}{t.km != null ? ` · ${t.km} km` : ""}</div>
    </div>)}
  </>;
}
