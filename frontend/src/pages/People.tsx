/** v4.31: people — one true staff record from offer letter to exit, a payroll that matches Business Central to the shilling,
 * and leave everyone trusts. The establishment and recruitment, staff records (ID, KRA PIN, NSSF, SHA, bank, next of kin,
 * contracts, appraisals, training, discipline), changes of details approved by HR, exits with clearance, leave with a relief
 * officer and the team calendar, the monthly payroll with its files, the statutory rates as dated data, the parallel run. */
import { ReactNode, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { download, openTab, post, put } from "../api";
import { useAuth } from "../auth";
import { ErrorBox, Loading, PageHeader, Stat, Tabs, useApi } from "../components/ui";
import { dateTime, n0, n2 } from "../format";
import { Icon } from "../icons";
import { useNotify } from "../notify";

const TONE: Record<string, string> = { ACTIVE: "ok", EXITED: "", SUSPENDED: "bad", REQUESTED: "warn", APPROVED: "ok", REJECTED: "bad", CANCELLED: "", PENDING: "warn",
  DRAFT: "warn", PAID: "ok", OPEN: "warn", CLEARED: "ok", FILLED: "ok", PROPOSED: "warn", HIRED: "ok", OFFERED: "info", SHORTLISTED: "info", APPLIED: "", INTERVIEWED: "info" };
const Badge = ({ s }: { s: string }) => <span className={`badge ${TONE[s] ?? ""}`}>{String(s).toLowerCase().replace(/_/g, " ")}</span>;
const thisMonth = () => new Date().toISOString().slice(0, 7);
const can = (me: any, m: string, a: string) => (me?.rights?.[m] ?? []).includes(a);

function useAct() {
  const notify = useNotify();
  return async (fn: () => Promise<any>, ok?: string | ((r: any) => string), after?: (r: any) => void) => {
    try { const r = await fn(); if (ok) notify({ tone: "success", title: "Done", text: typeof ok === "function" ? ok(r) : ok }); after?.(r); return r; }
    catch (e: any) { notify({ tone: "error", title: "Not done", text: typeof e.message === "string" ? e.message : JSON.stringify(e.message) }); return null; }
  };
}
function Modal({ title, sub, onClose, children }: { title: ReactNode; sub?: ReactNode; onClose: () => void; children: ReactNode }) {
  return <div className="modal-back" onClick={onClose}><div className="modal wide" onClick={(e) => e.stopPropagation()} role="dialog" aria-modal="true">
    <div className="modal-head"><div style={{ flex: 1 }}><h2 style={{ margin: 0 }}>{title}</h2>{sub && <div className="small-note">{sub}</div>}</div>
      <button className="ghost" onClick={onClose} aria-label="Close"><Icon name="x" size={18} /></button></div><div style={{ marginTop: 10 }}>{children}</div></div></div>;
}
const In = ({ f, set, k, label, type = "text", span }: { f: any; set: (x: any) => void; k: string; label: string; type?: string; span?: number }) =>
  <label style={span ? { gridColumn: `span ${span}` } : undefined}>{label}<input type={type} value={f[k] ?? ""} onChange={(e) => set({ ...f, [k]: e.target.value })} /></label>;

export default function People() {
  const { me } = useAuth();
  const [sp, setSp] = useSearchParams();
  const tab = sp.get("tab") ?? "overview";
  const go = (t: string, extra: Record<string, string> = {}) => setSp({ tab: t, ...extra });
  const tabs: [string, string][] = [["overview", "Overview"], ["staff", "Staff"], ["positions", "Establishment & recruitment"], ["leave", "Leave"], ["changes", "Changes & exits"]];
  if (can(me, "payroll", "view")) tabs.push(["payroll", "Payroll"], ["rates", "Statutory rates"], ["parallel", "Parallel run"]);
  tabs.push(["settings", "Settings"]);
  return <>
    <PageHeader title="People" sub="One staff record from offer letter to exit; a payroll that matches to the shilling, with every statutory file; leave that never counts a public holiday." />
    <Tabs tabs={tabs} value={tab} onChange={(t) => go(t)} />
    {tab === "overview" && <Overview go={go} />}
    {tab === "staff" && <Staff focus={sp.get("e")} />}
    {tab === "positions" && <Positions />}
    {tab === "leave" && <Leave />}
    {tab === "changes" && <Changes />}
    {tab === "payroll" && <Payroll />}
    {tab === "rates" && <Rates />}
    {tab === "parallel" && <Parallel />}
    {tab === "settings" && <Settings />}
  </>;
}

// ------------------------------------------------------------------ overview
function Overview({ go }: { go: (t: string, e?: Record<string, string>) => void }) {
  const d = useApi<any>("/people");
  if (!d.data) return <><ErrorBox error={d.error} /><Loading /></>;
  const x = d.data;
  return <>
    <div className="grid g4" style={{ marginBottom: 12 }}>
      <Stat label="Serving staff" value={n0(x.headcount.active)} hint={`${x.establishment.filled} of ${x.establishment.approved} approved posts filled · ${x.headcount.leaving} leaving`} onClick={() => go("staff")} />
      <Stat label="On leave today" value={n0(x.on_leave_today.length)} hint={`${x.leave_pending} request(s) waiting`} tone={x.leave_pending ? "warn" : undefined} onClick={() => go("leave")} />
      <Stat label="Waiting for HR" value={n0(x.changes)} hint={`changes of details · ${x.exits.length} exit(s) in clearance · ${x.vacancies} vacancy(ies)`} tone={x.changes ? "warn" : undefined} onClick={() => go("changes")} />
      <Stat label="Payroll" value={x.payroll ? x.payroll.status.toLowerCase() : "not started"} hint={x.last_payroll ? `last approved ${x.last_payroll.run_no}: KES ${n0(x.last_payroll.net)} net to ${x.last_payroll.employees}` : "no payroll approved yet"} onClick={() => go("payroll")} />
    </div>
    <div className="grid g2" style={{ alignItems: "start" }}>
      <div className="card" style={{ padding: 0 }}><h3 style={{ margin: 12 }}>Staff by department</h3><table><thead><tr><th className="l">Department</th><th>Staff</th><th>Basic pay a month</th></tr></thead><tbody>
        {x.by_department.map((r: any) => <tr key={r.department}><td className="l">{r.department}</td><td>{n0(r.n)}</td><td>{n0(r.basic)}</td></tr>)}
      </tbody></table></div>
      <div>
        <div className="card" style={{ padding: 0, marginBottom: 12 }}><h3 style={{ margin: 12 }}>On leave today</h3><table><tbody>
          {x.on_leave_today.map((r: any) => <tr key={r.no}><td className="l">{r.full_name}</td><td className="l small-note">{r.department}</td><td className="l">{r.type}</td><td className="small-note">back after {r.ends_on}</td></tr>)}
          {!x.on_leave_today.length && <tr><td className="l small-note">Everyone is in.</td></tr>}</tbody></table></div>
        <div className="card" style={{ padding: 0, marginBottom: 12 }}><h3 style={{ margin: 12 }}>Contracts ending soon</h3><table><tbody>
          {x.contracts.map((r: any) => <tr key={r.id}><td className="l">{r.full_name}</td><td className="l small-note">{r.department} · {r.contract_type.toLowerCase()}</td><td>{r.contract_end}</td><td><span className={`badge ${r.days_left < 30 ? "bad" : "warn"}`}>{r.days_left} days</span></td></tr>)}
          {!x.contracts.length && <tr><td className="l small-note">None in the next 60 days.</td></tr>}</tbody></table></div>
        <div className="card"><h3 style={{ marginTop: 0 }}>Coming public holidays</h3>{x.holidays.map((h: any) => <div key={h.day}>{h.day} · {h.name}</div>)}</div>
      </div>
    </div>
  </>;
}

// ------------------------------------------------------------------ staff
function Staff({ focus }: { focus: string | null }) {
  const { me } = useAuth();
  const [q, setQ] = useState(""), [status, setStatus] = useState("ACTIVE");
  const d = useApi<any[]>(`/people/staff?q=${encodeURIComponent(q)}&status=${status}`, [q, status]);
  const [open, setOpen] = useState<any>(focus);
  const [hire, setHire] = useState(false);
  return <>
    <div style={{ display: "flex", gap: 8, marginBottom: 10 }}><input placeholder="Name, staff number or ID" value={q} onChange={(e) => setQ(e.target.value)} style={{ minWidth: 260 }} />
      <select value={status} onChange={(e) => setStatus(e.target.value)}><option value="ACTIVE">Serving</option><option value="EXITED">Left</option><option value="">All</option></select>
      <div style={{ flex: 1 }} />{can(me, "hr", "add") && <button onClick={() => setHire(true)}>Hire</button>}</div>
    <div className="card" style={{ padding: 0 }}><table><thead><tr><th className="l">Staff</th><th className="l">Position</th><th className="l">Department</th><th className="l">Grade</th><th className="l">Since</th><th className="l">Contract</th><th>Basic</th><th className="l">Statutory numbers</th><th className="l">Login</th><th className="l">Status</th></tr></thead><tbody>
      {d.data?.map((e) => <tr key={e.id} className="click" onClick={() => setOpen(e.id)}><td className="l"><b>{e.full_name}</b> <span className="small-note mono">{e.staff_no}</span></td>
        <td className="l">{e.position_title ?? ""}</td><td className="l">{e.department ?? ""}</td><td className="l">{e.grade ?? ""}</td><td className="l small-note">{e.hire_date}</td>
        <td className="l small-note">{e.contract_type.toLowerCase()}{e.contract_end ? ` to ${e.contract_end}` : ""}</td><td>{n0(e.basic_pay)}</td>
        <td className="l">{[["PIN", e.has_pin], ["NSSF", e.has_nssf], ["SHA", e.has_sha]].map(([l, ok]) => <span key={l as string} className={`badge ${ok ? "ok" : "bad"}`}>{l as string}</span>)}</td>
        <td className="l small-note">{e.username ?? "—"}</td><td className="l"><Badge s={e.status} />{e.exit_date && e.status !== "EXITED" ? <span className="small-note"> leaves {e.exit_date}</span> : null}</td></tr>)}
    </tbody></table></div>
    {open && <StaffCard id={open} onClose={() => { setOpen(null); d.reload(); }} />}
    {hire && <Hire onClose={() => { setHire(false); d.reload(); }} />}
  </>;
}

function Hire({ onClose }: { onClose: () => void }) {
  const pos = useApi<any[]>("/people/positions");
  const [f, setF] = useState<any>({ contract_type: "PERMANENT", hire_date: new Date().toISOString().slice(0, 10), create_login: true, bank: {} });
  const [done, setDone] = useState<any>(null);
  const act = useAct();
  return <Modal title="Hire" sub="The record, the place in the establishment, the IPRS check and the login with the position's profile — the staff app works from day one." onClose={onClose}>
    {done ? <div className="callout ok"><b>{done.employee.full_name}</b> is staff number <b>{done.employee.staff_no}</b>.
      {done.login && <> Signs in as <b>{done.login.username}</b> ({done.login.profile}); the temporary password went to their phone by SMS.</>}
      <div className="small-note">IPRS: {done.iprs.ok === true ? "ID and name confirmed" : done.iprs.note}</div></div> : <>
      <div className="grid g3" style={{ gap: 10 }}>
        <In f={f} set={setF} k="full_name" label="Full name (as on the ID)" /><In f={f} set={setF} k="id_no" label="National ID number" /><In f={f} set={setF} k="dob" label="Date of birth" type="date" />
        <label>Position<select value={f.position ?? ""} onChange={(e) => setF({ ...f, position: e.target.value })}><option value="">choose…</option>
          {pos.data?.filter((p) => p.active).map((p) => <option key={p.id} value={p.code} disabled={p.filled >= p.approved}>{p.code} {p.title} — {p.department} ({p.filled}/{p.approved}){p.filled >= p.approved ? " full" : ""}</option>)}</select></label>
        <In f={f} set={setF} k="hire_date" label="First day" type="date" /><In f={f} set={setF} k="basic_pay" label="Basic pay a month" type="number" />
        <label>Terms<select value={f.contract_type} onChange={(e) => setF({ ...f, contract_type: e.target.value })}><option value="PERMANENT">Permanent</option><option value="CONTRACT">Contract</option><option value="CASUAL">Casual</option><option value="INTERN">Intern</option></select></label>
        {f.contract_type !== "PERMANENT" && <In f={f} set={setF} k="contract_end" label="Contract ends" type="date" />}
        <label>Gender<select value={f.gender ?? ""} onChange={(e) => setF({ ...f, gender: e.target.value })}><option value="">—</option><option value="F">Female</option><option value="M">Male</option></select></label>
        <In f={f} set={setF} k="phone" label="Phone" /><In f={f} set={setF} k="email" label="Email" /><In f={f} set={setF} k="kra_pin" label="KRA PIN" />
        <In f={f} set={setF} k="nssf_no" label="NSSF number" /><In f={f} set={setF} k="sha_no" label="SHA number" />
        <label>Bank<input value={f.bank.bank ?? ""} onChange={(e) => setF({ ...f, bank: { ...f.bank, bank: e.target.value } })} /></label>
        <label>Branch<input value={f.bank.branch ?? ""} onChange={(e) => setF({ ...f, bank: { ...f.bank, branch: e.target.value } })} /></label>
        <label>Account number<input value={f.bank.account_no ?? ""} onChange={(e) => setF({ ...f, bank: { ...f.bank, account_no: e.target.value } })} /></label>
        <label className="check"><input type="checkbox" checked={!!f.create_login} onChange={(e) => setF({ ...f, create_login: e.target.checked })} /> Give the system login now</label>
      </div>
      <button style={{ marginTop: 10 }} onClick={() => act(() => post("/people/staff", { ...f, bank: f.bank.account_no ? f.bank : null }), "Hired", setDone)}>Hire</button></>}
  </Modal>;
}

function StaffCard({ id, onClose }: { id: any; onClose: () => void }) {
  const { me } = useAuth();
  const d = useApi<any>(`/people/staff/${id}`);
  const act = useAct();
  const [form, setForm] = useState(""), [f, setF] = useState<any>({});
  const e = d.data;
  return <Modal title={e ? `${e.full_name} — ${e.staff_no}` : "Staff"} sub={e ? `${e.position_title ?? "no position"} · ${e.department ?? ""} · grade ${e.grade ?? "—"} · since ${e.hire_date}${e.exit_date ? ` · leaves ${e.exit_date}` : ""}` : ""} onClose={onClose}>
    {!e ? <Loading /> : <>
      <div style={{ display: "flex", gap: 8, marginBottom: 8, flexWrap: "wrap" }}><Badge s={e.status} />{e.iprs?.ok === true && <span className="badge ok">IPRS confirmed</span>}{e.iprs?.ok == null && <span className="badge warn">IPRS not checked</span>}
        <div style={{ flex: 1 }} />
        {can(me, "hr", "add") && <><button className="secondary small" onClick={() => { setForm("rec"); setF({ kind: "APPRAISAL" }); }}>Add to the file</button>
          <button className="secondary small" onClick={() => { setForm("bank"); setF({ kind: "BANK", bank: {} }); }}>Change bank details</button>
          <button className="secondary small" onClick={() => { setForm("pay"); setF({ code: "HOUSE" }); }}>Standing allowance / deduction</button>
          <button className="secondary small" onClick={() => { setForm("adj"); setF({ type: "ANNUAL" }); }}>Adjust leave</button>
          {!e.username && <button className="secondary small" onClick={() => act(() => post(`/people/staff/${e.id}/login`, {}), (r) => `Login ${r.username} (${r.profile}); password sent by SMS`, d.reload)}>Give login</button>}
          {e.status !== "EXITED" && !e.exit_date && <button className="secondary small" onClick={() => { setForm("exit"); setF({}); }}>Exit</button>}</>}</div>
      {form && <div className="card" style={{ marginBottom: 10 }}><div className="grid g3" style={{ gap: 8 }}>
        {form === "rec" && <><label>Kind<select value={f.kind} onChange={(x) => setF({ ...f, kind: x.target.value })}>{["APPRAISAL", "TRAINING", "DISCIPLINE", "CONTRACT", "NOTE"].map((k) => <option key={k} value={k}>{k.toLowerCase()}</option>)}</select></label>
          <In f={f} set={setF} k="title" label="Title" /><In f={f} set={setF} k="score" label="Score (appraisal)" type="number" /><In f={f} set={setF} k="starts_on" label="From" type="date" /><In f={f} set={setF} k="ends_on" label="To / contract end" type="date" /></>}
        {form === "bank" && <><label>Bank<input value={f.bank.bank ?? ""} onChange={(x) => setF({ ...f, bank: { ...f.bank, bank: x.target.value } })} /></label><label>Branch<input value={f.bank.branch ?? ""} onChange={(x) => setF({ ...f, bank: { ...f.bank, branch: x.target.value } })} /></label>
          <label>Account number<input value={f.bank.account_no ?? ""} onChange={(x) => setF({ ...f, bank: { ...f.bank, account_no: x.target.value } })} /></label><div className="small-note" style={{ gridColumn: "span 3" }}>Another HR officer approves; the staff member gets an SMS on the phone on record.</div></>}
        {form === "pay" && <><label>Element<input value={f.code} onChange={(x) => setF({ ...f, code: x.target.value.toUpperCase() })} placeholder="HOUSE, COMMUTER, SACCO, HELB…" /></label><In f={f} set={setF} k="amount" label="Amount a month" type="number" /><In f={f} set={setF} k="from_period" label="From month" type="month" /></>}
        {form === "adj" && <><label>Leave<select value={f.type} onChange={(x) => setF({ ...f, type: x.target.value })}>{e.leave.map((l: any) => <option key={l.type} value={l.type}>{l.name}</option>)}</select></label><In f={f} set={setF} k="days" label="Days (+ / −)" type="number" /><In f={f} set={setF} k="reason" label="Reason" /></>}
        {form === "exit" && <><In f={f} set={setF} k="exit_date" label="Last day" type="date" /><In f={f} set={setF} k="reason" label="Reason" span={2} /><div className="small-note" style={{ gridColumn: "span 3" }}>The login stops at midnight after the last day. Clearance: stores, ICT, finance, HR; leave not taken is paid in the exit month.</div></>}
      </div><div style={{ display: "flex", gap: 8, marginTop: 8 }}>
        <button onClick={() => act(() => form === "rec" ? post(`/people/staff/${e.id}/records`, f) : form === "bank" ? post(`/people/staff/${e.id}/changes`, f) : form === "pay" ? post(`/people/payroll/recurring/${e.id}`, { ...f, from_period: f.from_period ? `${f.from_period}-01` : undefined })
          : form === "adj" ? post(`/people/staff/${e.id}/leave/adjust`, f) : post(`/people/staff/${e.id}/exit`, f), form === "bank" ? "Sent for approval" : "Saved", () => { setForm(""); d.reload(); })}>Save</button>
        <button className="ghost" onClick={() => setForm("")}>Close</button></div></div>}
      <div className="grid g3" style={{ gap: 10, marginBottom: 10 }}>
        <div className="card"><h3 style={{ marginTop: 0 }}>Record</h3><div className="small-note">ID {e.id_no} · KRA PIN {e.kra_pin ?? "—"} · NSSF {e.nssf_no ?? "—"} · SHA {e.sha_no ?? "—"}</div>
          <div>{e.phone ?? ""} {e.email ? `· ${e.email}` : ""}</div><div className="small-note">Bank: {e.bank_masked ? `${e.bank_masked.bank} ${e.bank_masked.account_no}` : "—"}</div>
          <div className="small-note">Basic KES {n0(e.basic_pay)} · login {e.username ?? "—"} · {e.documents ? "documents on file" : "no documents yet"}</div></div>
        <div className="card"><h3 style={{ marginTop: 0 }}>Leave</h3><table><tbody>{e.leave.map((l: any) => <tr key={l.type}><td className="l">{l.name}</td><td>{n2(l.available)}</td><td className="small-note">of {n2(l.earned)}</td></tr>)}</tbody></table></div>
        <div className="card"><h3 style={{ marginTop: 0 }}>Standing pay items</h3><table><tbody>{e.recurring.filter((r: any) => !r.to_period).map((r: any) => <tr key={r.id}><td className="l">{r.name}</td><td>{n0(r.amount)}</td><td className="small-note">{r.kind.toLowerCase()}</td></tr>)}</tbody></table></div>
      </div>
      <div className="grid g2" style={{ alignItems: "start" }}>
        <div><h3>File</h3><table><tbody>{e.records.map((r: any) => <tr key={r.id}><td className="l small-note">{r.kind.toLowerCase()}</td><td className="l">{r.title}</td><td className="small-note">{r.starts_on ?? ""}{r.ends_on ? ` – ${r.ends_on}` : ""}</td><td>{r.score ?? ""}</td></tr>)}</tbody></table>
          <h3>Changes asked for</h3><table><tbody>{e.changes.map((c: any) => <tr key={c.id}><td className="l mono small-note">{c.no}</td><td className="l">{c.kind.toLowerCase()}</td><td className="small-note">{dateTime(c.requested_at)}</td><td><Badge s={c.status} /></td></tr>)}</tbody></table></div>
        <div><h3>Payslips</h3><table><tbody>{e.slips.map((s: any) => <tr key={s.id} className="click" onClick={() => openTab(`/people/payroll/slips/${s.id}/pdf`)}><td className="l">{String(s.period).slice(0, 7)}</td><td>{n0(s.gross)}</td><td>PAYE {n0(s.paye)}</td><td><b>{n0(s.net)}</b></td></tr>)}</tbody></table>
          {e.slips.length > 0 && <button className="secondary small" onClick={() => download(`/people/payroll/p9/${e.id}?year=${String(e.slips[0].period).slice(0, 4)}&format=csv`)}>P9 for {String(e.slips[0].period).slice(0, 4)}</button>}</div>
      </div>
    </>}
  </Modal>;
}

// ------------------------------------------------------------------ establishment and recruitment
function Positions() {
  const { me } = useAuth();
  const d = useApi<any[]>("/people/positions");
  const v = useApi<any[]>("/people/vacancies?status=OPEN");
  const [f, setF] = useState<any>(null);
  const [vac, setVac] = useState<any>(null);
  const act = useAct();
  return <>
    <div style={{ display: "flex", gap: 8, marginBottom: 10 }}><div style={{ flex: 1 }} />{can(me, "hr", "add") && <button onClick={() => setF({ approved: 1 })}>New position</button>}</div>
    <div className="grid g2" style={{ alignItems: "start" }}>
      <div className="card" style={{ padding: 0 }}><h3 style={{ margin: 12 }}>Establishment</h3><table><thead><tr><th className="l">Position</th><th className="l">Department</th><th className="l">Grade</th><th>Filled</th><th>Approved</th><th className="l">Login profile</th><th /></tr></thead><tbody>
        {d.data?.map((p) => <tr key={p.id}><td className="l"><b>{p.code}</b> {p.title}</td><td className="l">{p.department}</td><td className="l">{p.grade}</td>
          <td className={p.filled >= p.approved ? "" : "warn"}>{p.filled}</td><td>{p.approved}</td><td className="l small-note">{p.profile ?? "—"}</td>
          <td>{can(me, "hr", "add") && <><button className="ghost small" onClick={() => setF(p)}>Edit</button>{p.filled + p.open_vacancies < p.approved && <button className="ghost small" onClick={() => act(() => post("/people/vacancies", { position: p.code }), "Vacancy opened", () => { d.reload(); v.reload(); })}>Advertise</button>}</>}</td></tr>)}
      </tbody></table></div>
      <div className="card" style={{ padding: 0 }}><h3 style={{ margin: 12 }}>Open vacancies</h3><table><tbody>
        {v.data?.map((x) => <tr key={x.id} className="click" onClick={() => setVac(x)}><td className="l mono small-note">{x.no}</td><td className="l">{x.title}</td><td className="l small-note">{x.department}</td><td>{x.candidates} candidate(s)</td></tr>)}
        {!v.data?.length && <tr><td className="l small-note">No vacancy advertised.</td></tr>}</tbody></table></div>
    </div>
    {f && <Modal title={f.id ? `Position ${f.code}` : "New position"} onClose={() => setF(null)}><div className="grid g3" style={{ gap: 10 }}>
      <label>Code<input value={f.code ?? ""} disabled={!!f.id} onChange={(e) => setF({ ...f, code: e.target.value.toUpperCase() })} /></label><In f={f} set={setF} k="title" label="Title" /><In f={f} set={setF} k="department" label="Department" />
      <In f={f} set={setF} k="grade" label="Grade" /><In f={f} set={setF} k="approved" label="Approved posts" type="number" /><In f={f} set={setF} k="profile" label="System profile on day one" /></div>
      <button style={{ marginTop: 10 }} onClick={() => act(() => post("/people/positions", f), "Saved", () => { setF(null); d.reload(); })}>Save</button></Modal>}
    {vac && <Vacancy v={vac} onClose={() => { setVac(null); v.reload(); d.reload(); }} />}
  </>;
}

function Vacancy({ v, onClose }: { v: any; onClose: () => void }) {
  const c = useApi<any[]>(`/people/vacancies/${v.id}/candidates`);
  const [f, setF] = useState<any>({});
  const act = useAct();
  return <Modal title={`${v.no} — ${v.title}`} sub={`${v.department} · grade ${v.grade ?? "—"}`} onClose={onClose}>
    <table><thead><tr><th className="l">Candidate</th><th className="l">Phone</th><th>Score</th><th className="l">Stage</th><th /></tr></thead><tbody>
      {c.data?.map((x) => <tr key={x.id}><td className="l">{x.full_name}</td><td className="l small-note">{x.phone}</td><td>{x.score ?? ""}</td><td className="l"><Badge s={x.stage} /></td>
        <td>{x.stage !== "HIRED" && <select value="" onChange={(e) => e.target.value && act(() => post(`/people/candidates/${x.id}`, { stage: e.target.value }), "Moved", c.reload)}><option value="">move to…</option>{["SHORTLISTED", "INTERVIEWED", "OFFERED", "REJECTED"].map((s) => <option key={s} value={s}>{s.toLowerCase()}</option>)}</select>}</td></tr>)}
    </tbody></table>
    <div className="grid g3" style={{ gap: 8, marginTop: 10 }}><In f={f} set={setF} k="full_name" label="Candidate" /><In f={f} set={setF} k="phone" label="Phone" />
      <div style={{ display: "flex", alignItems: "end" }}><button onClick={() => act(() => post(`/people/vacancies/${v.id}/candidates`, f), "Added", () => { setF({}); c.reload(); })}>Add candidate</button></div></div>
  </Modal>;
}

// ------------------------------------------------------------------ leave
function Leave() {
  const { me } = useAuth();
  const [month, setMonth] = useState(thisMonth());
  const [dept, setDept] = useState("");
  const cal = useApi<any>(`/people/leave/calendar?month=${month}-01&department=${encodeURIComponent(dept)}`, [month, dept]);
  const req = useApi<any[]>("/people/leave?status=REQUESTED");
  const act = useAct();
  const reload = () => { cal.reload(); req.reload(); };
  const days = cal.data?.days ?? [];
  const people = [...new Map((cal.data?.requests ?? []).map((r: any) => [r.employee_id, r])).values()] as any[];
  return <>
    <div className="card" style={{ padding: 0, marginBottom: 12 }}><h3 style={{ margin: 12 }}>Waiting for approval</h3><table><thead><tr><th className="l">Request</th><th className="l">Staff</th><th className="l">Leave</th><th className="l">Days</th><th>Working days</th><th className="l">Relief</th><th className="l">Warning</th><th /></tr></thead><tbody>
      {req.data?.map((r) => <tr key={r.id}><td className="l mono small-note">{r.no}</td><td className="l">{r.full_name} <span className="small-note">{r.department}</span></td><td className="l">{r.type_name}</td>
        <td className="l small-note">{r.starts_on} – {r.ends_on}</td><td>{n2(r.days)}</td><td className="l">{r.relief_name ?? "—"}</td><td className="l">{r.warning ? <span className="badge warn" title={r.warning}>staffing</span> : ""}</td>
        <td>{can(me, "hr", "approve") && <><button className="small" onClick={() => act(() => post(`/people/leave/${r.id}/approve`, {}), "Approved", reload)}>Approve</button>
          <button className="ghost small" onClick={() => { const n = prompt("Why not?"); if (n) act(() => post(`/people/leave/${r.id}/reject`, { note: n }), "Rejected", reload); }}>Reject</button></>}</td></tr>)}
      {!req.data?.length && <tr><td className="l small-note" colSpan={8}>Nothing waiting.</td></tr>}</tbody></table></div>
    <div style={{ display: "flex", gap: 8, alignItems: "center", marginBottom: 8 }}><span className="small-note">Team calendar</span><input type="month" value={month} onChange={(e) => setMonth(e.target.value)} />
      <input placeholder="Department" value={dept} onChange={(e) => setDept(e.target.value)} /><span className="small-note">Minimum staffing {cal.data?.min_staffing_pct}%; weekends and public holidays shaded.</span></div>
    {!cal.data ? <Loading /> : <div className="card" style={{ padding: 0, overflowX: "auto" }}><table className="calendar"><thead><tr><th className="l">Staff</th>{days.map((d: any) => <th key={d.day} title={d.holiday ?? ""} style={{ background: d.holiday ? "#fde68a" : d.weekend ? "var(--soft, #f1f5f9)" : undefined, minWidth: 22 }}>{Number(String(d.day).slice(8))}</th>)}</tr></thead><tbody>
      {people.map((p: any) => <tr key={p.employee_id}><td className="l" style={{ whiteSpace: "nowrap" }}>{p.full_name} <span className="small-note">{p.department}</span></td>
        {days.map((d: any) => { const r = (cal.data.requests as any[]).find((x) => x.employee_id === p.employee_id && x.starts_on <= d.day && d.day <= x.ends_on);
          return <td key={d.day} title={r ? `${r.no} ${r.type_name} (${r.status.toLowerCase()})` : d.holiday ?? ""} style={{ background: r ? (r.status === "APPROVED" ? "#0e7c86" : "#f59e0b") : d.holiday ? "#fde68a" : d.weekend ? "var(--soft, #f1f5f9)" : undefined, opacity: r && (d.weekend || d.holiday) ? 0.35 : 1 }} />; })}</tr>)}
      <tr><td className="l small-note">Below minimum</td>{days.map((d: any) => <td key={d.day} title={d.warnings.map((w: any) => `${w.department} ${w.at_work_pct}%`).join(", ")}>{d.warnings.length ? <span style={{ color: "#dc2626" }}>●</span> : ""}</td>)}</tr>
      {!people.length && <tr><td className="l small-note">No leave this month.</td></tr>}
    </tbody></table></div>}
  </>;
}

// ------------------------------------------------------------------ changes and exits
function Changes() {
  const { me } = useAuth();
  const c = useApi<any[]>("/people/changes?status=PENDING");
  const x = useApi<any[]>("/people/exits?status=OPEN");
  const act = useAct();
  return <div className="grid g2" style={{ alignItems: "start" }}>
    <div className="card" style={{ padding: 0 }}><h3 style={{ margin: 12 }}>Changes of details waiting for HR</h3><table><tbody>
      {c.data?.map((r) => <tr key={r.id}><td className="l mono small-note">{r.no}</td><td className="l">{r.full_name}<div className="small-note">{r.kind === "BANK" ? `${r.before?.bank ?? "—"} ****${String(r.before?.account_no ?? "").slice(-4)} → ${r.after.bank} ****${String(r.after.account_no).slice(-4)}` : Object.keys(r.after).join(", ")}</div></td>
        <td className="small-note">asked by {r.requested_by}<br />{dateTime(r.requested_at)}</td>
        <td>{can(me, "hr", "approve") && <><button className="small" onClick={() => act(() => post(`/people/changes/${r.no}/approve`, {}), "Approved: the staff member gets an SMS", c.reload)}>Approve</button>
          <button className="ghost small" onClick={() => { const n = prompt("Why not?"); if (n) act(() => post(`/people/changes/${r.no}/reject`, { note: n }), "Rejected", c.reload); }}>Reject</button></>}</td></tr>)}
      {!c.data?.length && <tr><td className="l small-note">Nothing waiting.</td></tr>}</tbody></table></div>
    <div className="card" style={{ padding: 0 }}><h3 style={{ margin: 12 }}>Exits in clearance</h3>
      {x.data?.map((r) => <div key={r.id} style={{ padding: "8px 12px", borderTop: "1px solid var(--line)" }}>
        <div style={{ display: "flex", justifyContent: "space-between" }}><b>{r.full_name}</b><span className="small-note">last day {r.exit_date} · {r.reason}</span></div>
        <div style={{ display: "flex", gap: 6, flexWrap: "wrap", margin: "6px 0" }}>{r.checklist.map((k: any) => k.done ? <span key={k.key} className="badge ok" title={`${k.done.by} ${k.done.at}`}>{k.key.toLowerCase()} ✓</span>
          : <button key={k.key} className="secondary small" title={k.label} onClick={() => act(() => post(`/people/exits/${r.id}/clearance/${k.key}`, {}), "Cleared", x.reload)}>Clear {k.key.toLowerCase()}</button>)}</div>
        <div className="small-note">Leave not taken {n2(r.terminal_dues?.leave_days)} days = KES {n0(r.terminal_dues?.leave_pay)} · staff debts KES {n0(r.terminal_dues?.debts_total)}</div>
        <button className="small" style={{ marginTop: 6 }} disabled={r.checklist.some((k: any) => !k.done)} onClick={() => act(() => post(`/people/exits/${r.id}/complete`, {}), "Exit complete; dues sent to payroll", x.reload)}>Complete the exit</button>
      </div>)}
      {!x.data?.length && <p className="small-note" style={{ margin: 12 }}>No exit open.</p>}</div>
  </div>;
}

// ------------------------------------------------------------------ payroll
function Payroll() {
  const { me } = useAuth();
  const runs = useApi<any[]>("/people/payroll/runs");
  const [month, setMonth] = useState(thisMonth());
  const [open, setOpen] = useState<any>(null);
  const act = useAct();
  return <>
    <div style={{ display: "flex", gap: 8, alignItems: "center", marginBottom: 10 }}>
      {can(me, "payroll", "add") && <><input type="month" value={month} onChange={(e) => setMonth(e.target.value)} />
        <button onClick={() => act(() => post("/people/payroll/runs", { period: `${month}-01` }), (r) => `${r.run_no}: ${r.employees} staff, net KES ${n0(r.net)}`, (r) => { runs.reload(); setOpen(r.id); })}>Prepare (or prepare again)</button></>}
      <div style={{ flex: 1 }} /><span className="small-note">Statutory rates are those in force on each day of the month, whenever it is run.</span></div>
    <div className="card" style={{ padding: 0 }}><table><thead><tr><th className="l">Payroll</th><th className="l">Month</th><th>Staff</th><th>Gross</th><th>Net</th><th className="l">Prepared</th><th className="l">Approved</th><th className="l">Status</th></tr></thead><tbody>
      {runs.data?.map((r) => <tr key={r.id} className="click" onClick={() => setOpen(r.id)}><td className="l mono">{r.run_no}</td><td className="l">{String(r.period).slice(0, 7)}</td><td>{r.employees}</td><td>{n0(r.gross)}</td><td><b>{n0(r.net)}</b></td>
        <td className="l small-note">{r.prepared_by}</td><td className="l small-note">{r.approved_by ?? ""}</td><td className="l"><Badge s={r.status} />{r.released_at ? <span className="badge ok">payslips out</span> : null}</td></tr>)}
    </tbody></table></div>
    {open && <Run id={open} onClose={() => { setOpen(null); runs.reload(); }} />}
  </>;
}

function Run({ id, onClose }: { id: any; onClose: () => void }) {
  const { me } = useAuth();
  const r = useApi<any>(`/people/payroll/runs/${id}`);
  const cash = useApi<any[]>("/cash/accounts");
  const act = useAct();
  const [slip, setSlip] = useState<any>(null);
  const x = r.data;
  const per = x ? String(x.period).slice(0, 10) : "";
  return <Modal title={x ? `${x.run_no} — ${String(x.period).slice(0, 7)}` : "Payroll"} sub={x ? `${x.employees} staff · prepared by ${x.prepared_by}${x.approved_by ? ` · approved by ${x.approved_by}` : ""}` : ""} onClose={onClose}>
    {!x ? <Loading /> : <>
      <div className="grid g4" style={{ gap: 8, marginBottom: 10 }}>
        <Stat label="Gross" value={n0(x.totals.gross)} hint={`net ${n0(x.totals.net)}`} /><Stat label="PAYE" value={n0(x.totals.paye)} hint="to KRA by the 9th" />
        <Stat label="NSSF · SHIF · levy" value={n0(Number(x.totals.nssf) + Number(x.totals.shif) + Number(x.totals.ahl))} hint={`employer adds ${n0(Number(x.totals.nssf_er) + Number(x.totals.ahl_er) + Number(x.totals.nita))}`} />
        <Stat label="Other deductions" value={n0(x.totals.other_deductions)} hint="loans, SACCO, union, HELB" /></div>
      {x.blocking.length > 0 && <div className="callout bad"><b>Put right before approval:</b> {x.blocking.map((b: any) => `${b.name}: ${b.text}`).join("; ")}</div>}
      {x.rates?.length > 1 && <div className="callout info">A rate changes during the month: {x.rates.map((s: any) => `${s.from.slice(0, 10)} – ${s.to.slice(0, 10)}`).join(" and ")}; each part of the month at its own rates.</div>}
      <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginBottom: 8, alignItems: "center" }}><span><Badge s={x.status} /></span><div style={{ flex: 1 }} />
        {x.status === "DRAFT" && can(me, "payroll", "approve") && <button onClick={() => act(() => post(`/people/payroll/runs/${x.id}/approve`, {}), (o) => o.status === "APPROVED" ? "Approved and posted" : o.message, r.reload)}>Approve</button>}
        {x.status !== "DRAFT" && x.status !== "CANCELLED" && <>{["bank", "p10", "sha", "nssf"].map((k) => <button key={k} className="secondary small" onClick={() => act(async () => { const res = await fetch(`/api/people/payroll/files/${k}?period=${per}`, { credentials: "include" }); if (!res.ok) throw new Error((await res.json()).detail?.message ?? res.statusText); download(`/people/payroll/files/${k}?period=${per}`); })}>{{ bank: "Bank file", p10: "P10", sha: "SHA", nssf: "NSSF SF24" }[k]}</button>)}
          {!x.released_at && can(me, "payroll", "add") && <button className="secondary small" onClick={() => act(() => post(`/people/payroll/runs/${x.id}/release`, {}), (o) => `${o.released} payslip(s) sent`, r.reload)}>Send payslips</button>}
          {x.status === "APPROVED" && can(me, "payroll", "add") && <select value="" onChange={(e) => e.target.value && act(() => post(`/people/payroll/runs/${x.id}/pay`, { cash_account_id: e.target.value }), "Recorded as paid", r.reload)}><option value="">Paid from…</option>{cash.data?.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}</select>}</>}
      </div>
      <table><thead><tr><th className="l">Staff</th><th className="l">Department</th><th>Days</th><th>Gross</th><th>NSSF</th><th>SHIF</th><th>Levy</th><th>Taxable</th><th>PAYE</th><th>Other</th><th>Net</th><th className="l">Notes</th></tr></thead><tbody>
        {x.slips.map((s: any) => <tr key={s.id} className="click" onClick={() => setSlip(s)}><td className="l">{s.full_name} <span className="small-note mono">{s.staff_no}</span></td><td className="l small-note">{s.department}</td><td>{n2(s.days)}</td>
          <td>{n0(s.gross)}</td><td>{n0(s.nssf)}</td><td>{n0(s.shif)}</td><td>{n0(s.ahl)}</td><td>{n0(s.taxable)}</td><td>{n0(s.paye)}</td><td>{n0(s.other_deductions)}</td><td><b>{n0(s.net)}</b></td>
          <td className="l">{s.flags.map((f: any) => <span key={f.code} className={`badge ${f.blocks ? "bad" : "warn"}`} title={f.text}>{f.text.length > 28 ? f.code.toLowerCase().replace(/_/g, " ").replace("no sha no", "no SHA number").replace("no kra pin", "no KRA PIN").replace("no nssf no", "no NSSF number") : f.text}</span>)}</td></tr>)}
      </tbody></table>
      {slip && <Modal title={`${slip.full_name} — payslip`} sub={`${x.run_no} · ${slip.days} days`} onClose={() => setSlip(null)}>
        <table><tbody>{slip.lines.map((l: any, i: number) => <tr key={i}><td className="l small-note">{l.kind.toLowerCase()}</td><td className="l">{l.name}{l.note ? ` (${l.note})` : ""}</td><td>{n2(l.amount)}</td></tr>)}
          <tr><td /><td className="l"><b>Net pay</b></td><td><b>{n2(slip.net)}</b></td></tr></tbody></table>
        {slip.flags.map((f: any) => <div key={f.code} className="small-note">• {f.text}</div>)}
        <button className="secondary small" style={{ marginTop: 8 }} onClick={() => openTab(`/people/payroll/slips/${slip.id}/pdf`)}>Payslip PDF</button></Modal>}
    </>}
  </Modal>;
}

function Rates() {
  const { me } = useAuth();
  const d = useApi<any>("/people/payroll/rates");
  const [f, setF] = useState<any>(null);
  const [calc, setCalc] = useState("50000");
  const g = useApi<any>(calc ? `/people/payroll/calculator?gross=${calc}` : null, [calc]);
  const act = useAct();
  const show = (code: string, v: any) => code === "PAYE_BANDS" ? v.bands.map((b: any) => `${b[0] ? n0(b[0]) : "rest"} @ ${(b[1] * 100).toFixed(1)}%`).join(", ") + ` · less ${v.deduct.join(", ")}`
    : code === "NSSF" ? `${v.rate * 100}% to ${n0(v.lel)} (tier I), to ${n0(v.uel)} (tier II)` : code === "SHIF" ? `${v.rate * 100}% (minimum ${n0(v.min)})`
      : code === "AHL" ? `${v.employee * 100}% + ${v.employer * 100}% employer` : code === "NITA" ? `KES ${v.per_employee} a head (employer)` : `KES ${n0(v.amount)} a month`;
  return <>
    <div className="grid g2" style={{ alignItems: "start" }}>
      <div className="card" style={{ padding: 0 }}><h3 style={{ margin: 12 }}>Rates (dated)</h3><table><thead><tr><th className="l">Rate</th><th className="l">From</th><th className="l">Value</th><th className="l">Source</th><th className="l">Approved</th><th /></tr></thead><tbody>
        {d.data?.rates.map((r: any) => <tr key={r.id}><td className="l">{d.data.codes[r.code]}</td><td className="l">{r.effective_from}</td><td className="l small-note">{show(r.code, r.value)}</td>
          <td className="l small-note">{r.source}{r.reference ? ` — ${r.reference}` : ""}</td><td className="l small-note">{r.status === "APPROVED" ? r.approved_by : <Badge s={r.status} />}</td>
          <td>{r.status === "PROPOSED" && can(me, "payroll", "approve") && <button className="small" onClick={() => act(() => post(`/people/payroll/rates/${r.id}/approve`, {}), "Approved", d.reload)}>Approve</button>}</td></tr>)}
      </tbody></table>
        {can(me, "payroll", "add") && <button className="secondary small" style={{ margin: 12 }} onClick={() => setF({ code: "NSSF", value: '{"rate": 0.06, "lel": 9000, "uel": 108000}' })}>Propose a new rate</button>}</div>
      <div className="card"><h3 style={{ marginTop: 0 }}>Calculator (rates in force today)</h3><label>Gross pay a month<input type="number" value={calc} onChange={(e) => setCalc(e.target.value)} /></label>
        {g.data && <table><tbody>{[["NSSF (tier I)", g.data.nssf_t1], ["NSSF (tier II)", g.data.nssf_t2], ["SHIF", g.data.shif], ["Housing levy", g.data.ahl], ["Taxable pay", g.data.taxable], ["Tax", g.data.tax], ["Personal relief", g.data.relief], ["PAYE", g.data.paye],
          ["Net (before other deductions)", Number(calc) - Number(g.data.nssf) - Number(g.data.shif) - Number(g.data.ahl) - Number(g.data.paye)]].map(([l, v]) => <tr key={l as string}><td className="l">{l as string}</td><td>{n2(v)}</td></tr>)}</tbody></table>}</div>
    </div>
    {f && <Modal title="Propose a rate" sub="Another person approves; payroll uses it from its day on. A month already approved is never changed." onClose={() => setF(null)}>
      <div className="grid g3" style={{ gap: 10 }}><label>Rate<select value={f.code} onChange={(e) => setF({ ...f, code: e.target.value })}>{Object.entries(d.data?.codes ?? {}).map(([k, l]) => <option key={k} value={k}>{l as string}</option>)}</select></label>
        <In f={f} set={setF} k="effective_from" label="Takes effect" type="date" /><In f={f} set={setF} k="source" label="Source (Act, gazette notice)" /><In f={f} set={setF} k="reference" label="Reference" />
        <label style={{ gridColumn: "span 2" }}>Value (as data)<input className="mono" value={f.value} onChange={(e) => setF({ ...f, value: e.target.value })} /></label></div>
      <button style={{ marginTop: 10 }} onClick={() => act(() => post("/people/payroll/rates", { ...f, value: JSON.parse(f.value) }), "Proposed", () => { setF(null); d.reload(); })}>Propose</button></Modal>}
  </>;
}

function Parallel() {
  const [month, setMonth] = useState(thisMonth());
  const [text, setText] = useState("");
  const d = useApi<any>(`/people/payroll/parallel?period=${month}-01`, [month]);
  const act = useAct();
  return <>
    <div className="card" style={{ marginBottom: 12 }}><div style={{ display: "flex", gap: 8, alignItems: "center" }}><input type="month" value={month} onChange={(e) => setMonth(e.target.value)} />
      <span className="small-note">Business Central's results for the month (CSV: staff_no, code, amount — or one column per element). This system's payroll for the month must be prepared.</span></div>
      <textarea rows={4} style={{ width: "100%", marginTop: 8 }} className="mono" placeholder={"staff_no,code,amount\nEMP00012,GROSS,68000.00"} value={text} onChange={(e) => setText(e.target.value)} />
      <button onClick={() => act(() => post("/people/payroll/parallel", { period: `${month}-01`, csv: text }), (r) => `${r.rows} figures imported`, d.reload)}>Import and compare</button></div>
    <ErrorBox error={d.error} />
    {d.data && <><div className="grid g3" style={{ gap: 8, marginBottom: 10 }}><Stat label="Staff" value={n0(d.data.employees)} hint={d.data.run_no} /><Stat label="Match to the shilling" value={n0(d.data.matched)} tone="ok" />
      <Stat label="Differences" value={n0(d.data.differences.length)} tone={d.data.zero ? "ok" : "bad"} hint={d.data.zero ? "zero: ready to cut over" : "per employee per element below"} /></div>
      <div className="card" style={{ padding: 0 }}><table><thead><tr><th className="l">Staff</th><th className="l">Element</th><th>This system</th><th>Business Central</th><th>Difference</th></tr></thead><tbody>
        {d.data.differences.map((x: any, i: number) => <tr key={i}><td className="l">{x.name ?? ""} <span className="mono small-note">{x.staff_no}</span></td><td className="l">{x.code === "*" ? x.text : x.code}</td><td>{n2(x.ours)}</td><td>{n2(x.bc)}</td><td className="bad">{n2(x.diff)}</td></tr>)}
        {d.data.zero && <tr><td className="l small-note" colSpan={5}>No differences.</td></tr>}</tbody></table></div></>}
  </>;
}

function Settings() {
  const d = useApi<any>("/people/settings");
  const h = useApi<any[]>("/people/holidays");
  const [f, setF] = useState<any>(null);
  const [hol, setHol] = useState<any>({});
  const act = useAct();
  const s = f ?? d.data;
  if (!s) return <Loading />;
  const labels: Record<string, string> = { salary_account: "Gross pay (expense)", employer_nssf_account: "Employer NSSF (expense)", employer_levies_account: "Employer levy and NITA (expense)", paye_account: "PAYE payable",
    statutory_account: "NSSF / SHIF / levy / NITA payable", third_party_account: "Third-party deductions payable", net_pay_account: "Net salaries payable", net_floor_fraction: "Net pay at least (share of pay)",
    work_days_per_month: "Working days a month (a day's pay)", contract_warning_days: "Warn of contracts ending within (days)", min_staffing_pct: "Minimum staffing (%)", iprs_required: "Refuse to hire without an IPRS check" };
  return <div className="grid g2" style={{ alignItems: "start" }}>
    <div className="card"><div className="grid g2" style={{ gap: 10 }}>{Object.keys(labels).map((k) => typeof s[k] === "boolean"
      ? <label key={k} className="check"><input type="checkbox" checked={!!s[k]} onChange={(e) => setF({ ...s, [k]: e.target.checked })} /> {labels[k]}</label>
      : <label key={k}>{labels[k]}<input value={s[k] ?? ""} onChange={(e) => setF({ ...s, [k]: e.target.value })} /></label>)}</div>
      <button style={{ marginTop: 10 }} disabled={!f} onClick={() => act(() => put("/people/settings", Object.fromEntries(Object.keys(labels).map((k) => [k, f[k]]))), "Saved", () => { setF(null); d.reload(); })}>Save</button></div>
    <div className="card"><h3 style={{ marginTop: 0 }}>Public holidays this year</h3><table><tbody>{h.data?.map((x) => <tr key={x.day}><td className="l">{x.day}</td><td className="l">{x.name}</td></tr>)}</tbody></table>
      <div className="small-note" style={{ margin: "8px 0" }}>Fixed and Easter holidays are known; add Idd ul-Fitr and special days when they are gazetted.</div>
      <div style={{ display: "flex", gap: 8 }}><input type="date" value={hol.day ?? ""} onChange={(e) => setHol({ ...hol, day: e.target.value })} /><input placeholder="Name" value={hol.name ?? ""} onChange={(e) => setHol({ ...hol, name: e.target.value })} />
        <button onClick={() => act(() => post("/people/holidays", hol), "Added", () => { setHol({}); h.reload(); })}>Add</button></div></div>
  </div>;
}
