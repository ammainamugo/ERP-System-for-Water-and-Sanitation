/* v4.31: me on the staff app — payslips and P9, leave balances, asking for leave with a relief officer, my team's calendar,
   and changes to my bank or contact details (HR approves; an SMS confirms on the phone on record). */
import { useEffect, useState } from "react";
import { get, post } from "../api";
import { n0, n2 } from "../format";

export default function FieldPeople() {
  const [me, setMe] = useState<any>(null), [lv, setLv] = useState<any>(null), [slips, setSlips] = useState<any[]>([]);
  const [f, setF] = useState<any>(null), [bank, setBank] = useState<any>(null);
  const [err, setErr] = useState(""), [msg, setMsg] = useState("");
  const load = () => {
    get("/people/my/me").then(setMe).catch((e) => setErr(e.message));
    get("/people/my/leave").then(setLv).catch(() => {});
    get<any[]>("/people/my/payslips").then(setSlips).catch(() => {});
  };
  useEffect(load, []);
  const run = async (fn: () => Promise<any>, ok: string) => { setErr(""); try { await fn(); setMsg(ok); load(); } catch (e: any) { setErr(e.message); } };
  if (err && !me) return <div className="err">{err}</div>;
  if (!me) return <p>Loading…</p>;
  const year = new Date().getFullYear();
  return <>
    {msg && <div className="callout ok" onClick={() => setMsg("")}>{msg}</div>}
    {err && <div className="err">{err}</div>}
    <div className="card" style={{ marginBottom: 10 }}><b>{me.full_name}</b><div className="small-note">{me.staff_no} · {me.position_title ?? ""} · {me.department ?? ""}</div>
      <div className="small-note">Salary to {me.bank_masked ? `${me.bank_masked.bank} ${me.bank_masked.account_no}` : "no bank account on file"}</div></div>
    <h3>Leave</h3>
    <div className="tiles">{lv?.balances.map((b: any) => <button key={b.type} onClick={() => setF({ type: b.type })}><b>{n2(b.available)}</b><span>{b.name} days{b.pending ? ` (${n2(b.pending)} asked)` : ""}</span></button>)}</div>
    {f && <div className="card" style={{ marginTop: 8 }}>
      <label className="f">Leave<select value={f.type} onChange={(e) => setF({ ...f, type: e.target.value })}>{lv.types.map((t: any) => <option key={t.code} value={t.code}>{t.name}</option>)}</select></label>
      <label className="f">First day<input type="date" value={f.starts_on ?? ""} onChange={(e) => setF({ ...f, starts_on: e.target.value })} /></label>
      <label className="f">Last day<input type="date" value={f.ends_on ?? ""} onChange={(e) => setF({ ...f, ends_on: e.target.value })} /></label>
      <label className="f">Relief officer<select value={f.relief ?? ""} onChange={(e) => setF({ ...f, relief: e.target.value })}><option value="">—</option>{lv.colleagues.map((c: any) => <option key={c.id} value={c.staff_no}>{c.full_name}</option>)}</select></label>
      <label className="f">Reason<input value={f.reason ?? ""} onChange={(e) => setF({ ...f, reason: e.target.value })} /></label>
      <div className="small-note">Weekends and public holidays are not counted.</div>
      <div style={{ display: "flex", gap: 8, marginTop: 8 }}><button style={{ flex: 1 }} onClick={() => run(() => post("/people/my/leave", f).then((r) => { setF(null); if (r.warning) setMsg(`Sent. Note: ${r.warning}`); }), "Sent for approval")}>Ask</button>
        <button className="secondary" onClick={() => setF(null)}>Back</button></div></div>}
    {lv?.relieving?.length > 0 && <div className="callout info">You are the relief officer for: {lv.relieving.map((r: any) => `${r.full_name} (${r.starts_on} – ${r.ends_on})`).join("; ")}</div>}
    {lv?.requests.slice(0, 6).map((r: any) => <div key={r.id} className="card" style={{ marginTop: 6 }}><div style={{ display: "flex", justifyContent: "space-between" }}><b>{r.type_name}</b>
      <span className={`badge ${r.status === "APPROVED" ? "ok" : r.status === "REQUESTED" ? "warn" : r.status === "REJECTED" ? "bad" : ""}`}>{r.status.toLowerCase()}</span></div>
      <div className="small-note">{r.starts_on} – {r.ends_on} · {n2(r.days)} day(s){r.relief_name ? ` · relief ${r.relief_name}` : ""}</div>
      {["REQUESTED", "APPROVED"].includes(r.status) && r.starts_on > new Date().toISOString().slice(0, 10) && <button className="secondary small" onClick={() => run(() => post(`/people/my/leave/${r.no}/call-off`, {}), "Withdrawn")}>Withdraw</button>}</div>)}
    <h3>Payslips</h3>
    {slips.map((s) => <a key={s.id} className="card" style={{ display: "flex", justifyContent: "space-between", marginBottom: 6 }} href={`/api/people/my/payslips/${s.id}/pdf`} target="_blank" rel="noreferrer">
      <span>{String(s.period).slice(0, 7)}</span><span className="small-note">gross {n0(s.gross)} · PAYE {n0(s.paye)}</span><b>{n0(s.net)}</b></a>)}
    {!slips.length && <p className="small-note">No payslip yet.</p>}
    <a className="secondary button-like" href={`/api/people/my/p9?year=${year - 1}&format=csv`}>P9 for {year - 1}</a>
    <h3>My details</h3>
    {!bank ? <button className="secondary" style={{ width: "100%" }} onClick={() => setBank({})}>Change my bank account</button> : <div className="card">
      <label className="f">Bank<input value={bank.bank ?? ""} onChange={(e) => setBank({ ...bank, bank: e.target.value })} /></label>
      <label className="f">Branch<input value={bank.branch ?? ""} onChange={(e) => setBank({ ...bank, branch: e.target.value })} /></label>
      <label className="f">Account number<input value={bank.account_no ?? ""} onChange={(e) => setBank({ ...bank, account_no: e.target.value })} /></label>
      <div className="small-note">HR approves the change; you get an SMS when it is made.</div>
      <button style={{ width: "100%", marginTop: 8 }} onClick={() => run(() => post("/people/my/changes", { kind: "BANK", bank }).then(() => setBank(null)), "Sent to HR")}>Send to HR</button></div>}
    {me.changes?.filter((c: any) => c.status === "PENDING").map((c: any) => <div key={c.id} className="small-note">{c.no}: {c.kind.toLowerCase()} change waiting for HR</div>)}
  </>;
}
