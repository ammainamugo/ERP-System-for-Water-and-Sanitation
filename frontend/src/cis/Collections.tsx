/* v4.2 Collections & Disconnection Management: one case per account, one order life cycle, one policy.
   Workbench (with the customer 360), orders board, arrangements, performance dashboard and policy. */
import { useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { Bar, BarChart, CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { get, post, put, qs } from "../api";
import { useAuth } from "../auth";
import { ErrorBox, Loading, PageHeader, Stat, Tabs, useApi } from "../components/ui";
import { compact, dateTime, kes, n0 } from "../format";
import { Icon } from "../icons";
import { useNotify } from "../notify";
import { Modal, UserBox } from "./common";

const low = (s?: string | null) => (s ?? "").replace(/_/g, " ").toLowerCase();
const STAGES: [string, string][] = [["PREVENT", "Prevent"], ["EARLY", "Early · 1–10 d"], ["ENGAGE", "Engage · 11–30 d"], ["ENFORCE", "Enforce · 31–60 d"],
  ["RECOVER", "Recover · 61–180 d"], ["RESOLVE", "Resolve · 180+ d"]];
const BAND_TONE: Record<string, string> = { LOW: "ok", MEDIUM: "warn", HIGH: "bad" };
const HOLD_TONE: Record<string, string> = { DISPUTE: "bad", OUTAGE: "info", PROTECTED: "warn", ARRANGEMENT: "ok", PTP: "ok", MANUAL: "", MORATORIUM: "info" };
const today = () => new Date().toISOString().slice(0, 10);

function useAct() {
  const notify = useNotify();
  return async (fn: () => Promise<any>, ok: (r: any) => string, after?: (r: any) => void) => {
    try { const r = await fn(); notify({ tone: "success", title: ok(r) }); after?.(r); return r; }
    catch (e: any) { notify({ tone: "error", title: "Not done", text: e.message }); return null; }
  };
}

export const Band = ({ score, band }: { score?: number; band?: string }) =>
  band ? <span className={`badge ${BAND_TONE[band] ?? ""}`} title={`Risk score ${score}/100`}><b>{score}</b>&nbsp;{low(band)}</span> : null;

export const Holds = ({ holds }: { holds?: any[] }) => !holds?.length ? null :
  <span className="flag-list">{holds.map((h, i) => <span key={i} className={`badge ${HOLD_TONE[h.kind] ?? ""}`} title={h.label}>{low(h.kind)}</span>)}</span>;

function AgeingBar({ ageing, buckets }: { ageing: Record<string, number>; buckets: string[] }) {
  const total = buckets.reduce((s, b) => s + Number(ageing?.[b] ?? 0), 0) || 1;
  return <div className="age-bar" role="img" aria-label="Ageing of the balance">{buckets.map((b, i) => {
    const v = Number(ageing?.[b] ?? 0);
    return v > 0 ? <span key={b} className={`ab${i}`} style={{ width: `${Math.max(2, 100 * v / total)}%` }} title={`${b}: ${kes(v)}`}>{100 * v / total > 12 ? b : ""}</span> : null;
  })}</div>;
}

// ================================================================== workbench
export function CollectionsWorkbench() {
  const { me, can } = useAuth();
  const act = useAct();
  const [sp, setSp] = useSearchParams();
  const [stage, setStage] = useState(sp.get("stage") ?? "");
  const [f, setF] = useState<any>({ band: "", tier: "", action: "", zone: "", q: "", hold: "", mine: "" });
  const opts = useApi<any>("/cis/accounts/options");
  const d = useApi<any>(`/cis/collections/cases?${qs({ stage, ...f, mine: f.mine ? me?.username : "", limit: 300 })}`, [stage, JSON.stringify(f)]);
  const [sel, setSel] = useState<Set<string>>(new Set());
  const [open, setOpen] = useState<string | null>(sp.get("acc"));
  const [assign, setAssign] = useState(false);
  const x = d.data;
  const rows = x?.rows ?? [];
  const staff = useApi<any[]>("/cis/staff?module=debt&action=add");
  const byStage = useMemo(() => Object.fromEntries((x?.stages ?? []).map((s: any) => [s.stage, s])), [x]);
  const eng = x?.engine;
  const toggle = (a: string) => { const n = new Set(sel); n.has(a) ? n.delete(a) : n.add(a); setSel(n); };
  const openAcc = (a: string | null) => { setOpen(a); const n = new URLSearchParams(sp); a ? n.set("acc", a) : n.delete("acc"); setSp(n, { replace: true }); };
  return (
    <>
      <PageHeader title="Collections workbench"
        sub="Every account in arrears as one case: aged first-in-first-out, scored with reasons you can read, given a strategy from risk × value, and a next action bounded by holds, eligibility and contact hours."
        actions={<><button className="secondary" onClick={() => act(() => post("/cis/collections/run", { auto: true }), (r) => `${n0(r.accounts)} cases re-scored · ${r.auto?.sent ?? 0} reminders sent`, () => d.reload())}><Icon name="send" /> Run strategy now</button><UserBox /></>} />
      {eng && <div className="engine-strip">
        <span className={`dot ${eng.lag > 50 ? "warn" : "ok"}`} /> Engine: last run {eng.last_run ? dateTime(eng.last_run.finished_at ?? eng.last_run.started_at) : "never"}
        {eng.last_run?.stats?.seconds ? ` (${eng.last_run.stats.seconds} s)` : ""} · events waiting {n0(eng.lag)} · contact hours {eng.contact_open ? "open" : "closed — automated messages wait"}
        {!eng.sms_configured && <span className="badge warn" style={{ marginLeft: 8 }}>SMS not connected: messages wait in the outbox</span>}
      </div>}
      <div className="stage-rail">
        <button className={stage === "" ? "on" : ""} onClick={() => setStage("")}><span>All cases</span><b>{n0(x?.stages?.reduce((s: number, r: any) => s + r.n, 0))}</b>
          <small>{compact(x?.stages?.reduce((s: number, r: any) => s + Number(r.overdue), 0))} overdue</small></button>
        {STAGES.map(([k, l]) => <button key={k} className={`${stage === k ? "on" : ""} st-${k}`} onClick={() => setStage(k)}><span>{l}</span><b>{n0(byStage[k]?.n ?? 0)}</b>
          <small>{compact(byStage[k]?.overdue ?? 0)} overdue</small></button>)}
      </div>
      <div className="toolbar" style={{ flexWrap: "wrap" }}>
        <input placeholder="Account, name or phone" value={f.q} onChange={(e) => setF({ ...f, q: e.target.value })} style={{ width: 200 }} />
        <select value={f.band} onChange={(e) => setF({ ...f, band: e.target.value })}><option value="">Any risk</option>{["LOW", "MEDIUM", "HIGH"].map((b) => <option key={b} value={b}>{low(b)} risk</option>)}</select>
        <select value={f.tier} onChange={(e) => setF({ ...f, tier: e.target.value })}><option value="">Any value</option>{["HIGH", "MEDIUM", "LOW"].map((b) => <option key={b} value={b}>{low(b)} value</option>)}</select>
        <select style={{ maxWidth: 230 }} value={f.action} onChange={(e) => setF({ ...f, action: e.target.value })}><option value="">Any next action</option>
          {(x?.actions ?? []).map((a: any) => <option key={a.next_action} value={a.next_action}>{x.labels.actions[a.next_action] ?? a.next_action} ({n0(a.n)})</option>)}</select>
        <select value={f.hold} onChange={(e) => setF({ ...f, hold: e.target.value })}><option value="">Holds: any</option><option value="ANY">On any hold</option>
          {(x?.holds ?? []).map((h: any) => <option key={h.kind} value={h.kind}>{low(h.kind)} ({n0(h.n)})</option>)}</select>
        <select value={f.zone} onChange={(e) => setF({ ...f, zone: e.target.value })}><option value="">All zones</option>{(opts.data?.zones ?? []).map((z: string) => <option key={z}>{z}</option>)}</select>
        <label className="chk"><input type="checkbox" checked={!!f.mine} onChange={(e) => setF({ ...f, mine: e.target.checked ? "1" : "" })} /> My portfolio</label>
        <span style={{ flex: 1 }} />
        {sel.size > 0 && <>
          <span className="small-note">{sel.size} selected</span>
          {can("debt", "add") && <button className="secondary" onClick={() => act(() => post("/cis/debt/prompt", { acc_nos: [...sel], template: "overdue", channel: "SMS" }), (r) => `${r.sms} message(s) queued${r.skipped ? `, ${r.skipped} without a mobile` : ""}`, () => { setSel(new Set()); d.reload(); })}>Reminder SMS</button>}
          {can("disconnections", "add") && <button className="secondary" onClick={() => window.confirm(`Serve final notices on ${sel.size} account(s)? Each is checked against the notice rules first.`) &&
            act(() => post("/cis/collections/orders/notices", { acc_nos: [...sel] }), (r) => `${r.notices} notice(s), due ${r.due}${r.skipped.length ? ` · ${r.skipped.length} skipped` : ""}`, () => { setSel(new Set()); d.reload(); })}>Final notice</button>}
          {can("debt", "edit") && <button className="secondary" onClick={() => setAssign(true)}>Assign</button>}
        </>}
      </div>
      <ErrorBox error={d.error} />
      {!x ? <Loading /> : <div className="table-wrap"><table className="tbl coll-tbl">
        <thead><tr><th style={{ width: 28 }}><input type="checkbox" checked={sel.size > 0 && sel.size === rows.length} onChange={(e) => setSel(e.target.checked ? new Set(rows.map((r: any) => r.acc_no)) : new Set())} /></th>
          <th>Account</th><th className="num">Balance</th><th className="num">Overdue</th><th className="num">Days</th><th>Stage</th><th>Risk · value</th><th>Next action</th><th>Holds</th><th>Owner</th></tr></thead>
        <tbody>{rows.map((r: any) => <tr key={r.acc_no} className={sel.has(r.acc_no) ? "sel" : ""} onClick={() => openAcc(r.acc_no)} style={{ cursor: "pointer" }}>
          <td onClick={(e) => { e.stopPropagation(); toggle(r.acc_no); }}><input type="checkbox" readOnly checked={sel.has(r.acc_no)} /></td>
          <td><b>{r.acc_no}</b><div className="small-note ell">{r.name}</div><div className="small-note">{r.zone}{!r.mobile ? " · no mobile" : ""}</div></td>
          <td className="num">{n0(r.balance)}</td><td className="num"><b>{n0(r.overdue)}</b></td><td className="num">{r.dpd >= 400 ? "365+" : n0(r.dpd)}</td>
          <td><span className={`stage-pill st-${r.stage}`}>{low(r.stage)}</span></td><td><Band score={r.score} band={r.band} /><div className="small-note">{low(r.tier)} value · {low(r.strategy)}{r.control_group ? <span className="badge" title="Held out of automated messages to measure their effect"> control</span> : null}</div></td>
          <td><span className={`next-act ${r.queued ? "queued" : ""}`} title={r.queued ? "Waiting: over today's capacity" : ""}>{x.labels.actions[r.next_action] ?? r.next_action}</span>
            {r.next_action_at && r.next_action_at > today() ? <div className="small-note">from {r.next_action_at}</div> : null}</td>
          <td><Holds holds={r.holds} /></td><td className="small-note">{r.owner ?? "–"}</td></tr>)}</tbody></table>
        <div className="small-note" style={{ padding: 8 }}>{n0(rows.length)} of {n0(x.total)} cases shown, highest priority (overdue × risk × stage) first · {kes(x.overdue)} overdue in this view</div></div>}
      {open && <Customer360 acc={open} onClose={() => { openAcc(null); d.reload(); }} />}
      {assign && <Modal title={`Assign ${sel.size} case(s)`} onClose={() => setAssign(false)}>
        <AssignForm staff={staff.data ?? []} onSave={(owner) => act(() => post("/cis/collections/assign", { acc_nos: [...sel], owner }), () => "Assigned", () => { setAssign(false); setSel(new Set()); d.reload(); })} />
      </Modal>}
    </>
  );
}

function AssignForm({ staff, onSave }: { staff: any[]; onSave: (o: string) => void }) {
  const [o, setO] = useState("");
  return <><label className="f">Officer<select value={o} onChange={(e) => setO(e.target.value)}><option value="">— unassigned (zone portfolio) —</option>
    {staff.map((s) => <option key={s.username} value={s.username}>{s.full_name} · {s.profile}</option>)}</select></label>
    <button onClick={() => onSave(o)}>Save</button></>;
}

// ================================================================== customer 360
export function Customer360({ acc, onClose }: { acc: string; onClose: () => void }) {
  const { can } = useAuth();
  const act = useAct();
  const d = useApi<any>(`/cis/collections/cases/${acc}`, [acc]);
  const [tab, setTab] = useState("contact");
  const x = d.data;
  const k = x?.case;
  return (
    <Modal wide title={<>{acc} · {x?.account?.name ?? ""} {k && <span className={`stage-pill st-${k.stage}`} style={{ marginLeft: 8 }}>{low(k.stage)}</span>}</>} onClose={onClose}>
      <ErrorBox error={d.error} />
      {!x ? <Loading /> : <div className="c360">
        <div className="c360-top">
          <Stat label="Balance" value={kes(x.balance.balance)} hint={`last paid ${k?.last_paid ?? x.balance.last_paid ?? "never"}`} />
          <Stat label="Overdue" value={kes(k?.overdue)} hint={k ? `${k.dpd >= 400 ? "over a year" : `${k.dpd} days`} past due` : ""} tone={k?.dpd > 60 ? "bad" : k?.dpd > 30 ? "warn" : undefined} />
          <Stat label="Risk" value={k ? <Band score={k.score} band={k.band} /> : "–"} hint={k ? `${low(k.tier)} value · ${low(k.strategy)}` : ""} />
          <Stat label="Next action" value={<span style={{ fontSize: 15 }}>{x.codes.actions[k?.next_action] ?? "–"}</span>} hint={k?.next_action_at ? `from ${k.next_action_at}` : ""} />
        </div>
        {k && <AgeingBar ageing={k.ageing} buckets={x.codes.buckets} />}
        <div className="c360-grid">
          <div>
            <h3>Why this score</h3>
            <table className="tbl compact coll-tbl"><tbody>{(k?.factors ?? []).map((f: any) => <tr key={f.factor} className={f.points ? "" : "muted"}>
              <td>{f.label}</td><td>{String(f.value === true ? "yes" : f.value === false ? "no" : f.value)}</td><td className="num"><b>+{f.points}</b></td></tr>)}</tbody></table>
            <h3>Holds</h3>
            {!(k?.holds ?? []).length ? <p className="muted">None.</p> : <ul className="hold-list">{k.holds.map((h: any, i: number) =>
              <li key={i}><span className={`badge ${HOLD_TONE[h.kind] ?? ""}`}>{low(h.kind)}</span> {h.label}{h.until ? ` (until ${h.until})` : ""}
                {h.kind === "MANUAL" && can("debt", "edit") && <button className="ghost small" onClick={() => act(() => post(`/cis/collections/holds/${h.ref}/release`), () => "Released", d.reload)}>release</button>}</li>)}</ul>}
            <h3>Disconnection rules now <small className="muted">({low(x.eligibility.stage)})</small></h3>
            <ul className="elig">{x.eligibility.checks.map((c: any) => <li key={c.code} className={c.ok ? "ok" : c.blocking ? "bad" : "warn"}>
              {c.ok ? "✓" : "✕"} {c.label}{c.detail ? <small> — {c.detail}</small> : null}</li>)}</ul>
            <h3>Contact data</h3>
            <div className="small-note">{x.account.mobile ?? "no mobile"} · {x.account.email ?? "no email"} · {x.account.plot_no ?? ""} {x.account.landmark ?? ""}</div>
            {x.data_quality.length > 0 && <div className="flag-list" style={{ marginTop: 4 }}>{x.data_quality.map((q: string) => <span key={q} className="badge warn">{q}</span>)}</div>}
          </div>
          <div>
            <Tabs value={tab} onChange={setTab} tabs={[["contact", "Log contact"], ["plan", "Arrangement"], ["hold", "Hold / protect"], ["time", "Timeline"]]} />
            {tab === "contact" && <ContactForm acc={acc} codes={x.codes} onDone={d.reload} />}
            {tab === "plan" && <ArrangementWizard acc={acc} quote0={x.quote} codes={x.codes} onDone={d.reload} />}
            {tab === "hold" && <HoldForms acc={acc} codes={x.codes} onDone={d.reload} />}
            {tab === "time" && <Timeline rows={x.timeline} />}
            {(x.orders ?? []).length > 0 && <><h3>Orders</h3><table className="tbl compact coll-tbl"><tbody>{x.orders.map((o: any) => <tr key={o.id}>
              <td>{o.order_no}</td><td>{low(o.status)}{o.on_hold ? <span className="badge bad"> {o.on_hold}</span> : null}</td><td className="small-note">{o.outcome_code ? low(o.outcome_code) : ""} {o.disconnected_at ? `cut ${dateTime(o.disconnected_at)}` : o.notice_due ? `notice to ${o.notice_due}` : ""}</td></tr>)}</tbody></table></>}
          </div>
        </div>
      </div>}
    </Modal>
  );
}

function ContactForm({ acc, codes, onDone }: { acc: string; codes: any; onDone: () => void }) {
  const act = useAct();
  const [f, setF] = useState<any>({ kind: "CALL", disposition: "", reason_code: "", note: "", ptp_amount: "", ptp_date: "" });
  const ptp = f.disposition === "RPC_PTP";
  return <div className="form-grid">
    <label className="f">How<select value={f.kind} onChange={(e) => setF({ ...f, kind: e.target.value })}>{["CALL", "VISIT", "WHATSAPP", "EMAIL", "LETTER", "NOTE"].map((k) => <option key={k} value={k}>{low(k)}</option>)}</select></label>
    <label className="f">Outcome<select value={f.disposition} onChange={(e) => setF({ ...f, disposition: e.target.value })}><option value="">Choose…</option>
      {Object.entries(codes.dispositions).map(([k, v]) => <option key={k} value={k}>{v as string}</option>)}</select></label>
    <label className="f">Reason for not paying<select value={f.reason_code} onChange={(e) => setF({ ...f, reason_code: e.target.value })}><option value="">—</option>
      {Object.entries(codes.reasons).map(([k, v]) => <option key={k} value={k}>{v as string}</option>)}</select></label>
    {ptp && <><label className="f">Promised amount<input inputMode="decimal" value={f.ptp_amount} onChange={(e) => setF({ ...f, ptp_amount: e.target.value })} /></label>
      <label className="f">By (≤ 14 days)<input type="date" value={f.ptp_date} onChange={(e) => setF({ ...f, ptp_date: e.target.value })} /></label></>}
    <label className="f span2">Note<input value={f.note} onChange={(e) => setF({ ...f, note: e.target.value })} /></label>
    <div className="span2"><button disabled={(f.kind === "CALL" || f.kind === "VISIT") && !f.disposition}
      onClick={() => act(() => post("/cis/collections/contacts", { acc_no: acc, ...f }), (r) => r.warning ?? r.hint ?? "Recorded", () => { setF({ ...f, disposition: "", note: "", ptp_amount: "", ptp_date: "" }); onDone(); })}>Save</button></div>
  </div>;
}

function ArrangementWizard({ acc, quote0, codes, onDone }: { acc: string; quote0: any; codes: any; onDone: () => void }) {
  const act = useAct();
  const [p, setP] = useState<any>({ segment: quote0?.segment ?? "", months: quote0?.months ?? "", down_payment: "", reason_code: "", acceptance: "OTP" });
  const [q, setQ] = useState<any>(quote0);
  const [err, setErr] = useState(quote0?.error ?? "");
  const [made, setMade] = useState<any>(null);
  const [code, setCode] = useState("");
  useEffect(() => {
    const t = setTimeout(() => get(`/cis/collections/arrangements/quote?${qs({ acc_no: acc, segment: p.segment, months: p.months, down: p.down_payment })}`)
      .then((r) => { setQ(r); setErr(""); }).catch((e) => setErr(e.message)), 300);
    return () => clearTimeout(t);
  }, [p.segment, p.months, p.down_payment]);
  if (made) return <div className="callout ok">
    <b>{made.plan_no}</b> · {made.status === "ACTIVE" ? "active" : made.accepted ? `accepted — waiting for ${made.approval_label.toLowerCase()}` : "waiting for the customer's code"}
    {!made.accepted && <div className="toolbar" style={{ marginTop: 8 }}><input placeholder="Code the customer reads out" value={code} onChange={(e) => setCode(e.target.value)} />
      <button onClick={() => act(() => post(`/cis/collections/arrangements/${made.id}/accept`, { code }), (r) => `Accepted · ${low(r.status)}`, (r) => { setMade({ ...made, accepted: true, status: r.status }); onDone(); })}>Confirm</button>
      <button className="secondary" onClick={() => act(() => post(`/cis/collections/arrangements/${made.id}/resend`), (r) => r.dev_code ? `New code sent (test code ${r.dev_code})` : "New code sent")}>Resend</button></div>}
    {made.dev_code && !made.accepted && <div className="small-note">SMS is not connected: test code {made.dev_code}</div>}
  </div>;
  return <div>
    <div className="form-grid">
      <label className="f">Customer segment<select value={p.segment} onChange={(e) => setP({ ...p, segment: e.target.value, months: "" })}>
        {Object.entries(codes.segments).map(([k, v]) => <option key={k} value={k}>{v as string}</option>)}</select></label>
      <label className="f">Months<input type="number" min={1} max={q?.policy?.max_months ?? 12} value={p.months} onChange={(e) => setP({ ...p, months: e.target.value })} placeholder={String(q?.policy?.max_months ?? "")} /></label>
      <label className="f">Down payment<input inputMode="decimal" value={p.down_payment} onChange={(e) => setP({ ...p, down_payment: e.target.value })} placeholder={q ? n0(q.min_down) : ""} /></label>
      <label className="f">Reason<select value={p.reason_code} onChange={(e) => setP({ ...p, reason_code: e.target.value })}><option value="">—</option>
        {Object.entries(codes.reasons).map(([k, v]) => <option key={k} value={k}>{v as string}</option>)}</select></label>
    </div>
    {err && <div className="err">{err}</div>}
    {q && !q.error && <>
      <div className="plan-sum"><div><small>Balance</small><b>{kes(q.balance)}</b></div><div><small>Down ({q.policy.min_down_pct}% min)</small><b>{kes(q.down_payment)}</b></div>
        <div><small>Instalment × {q.months}</small><b>{kes(q.instalment)}</b></div><div><small>Monthly with the bill</small><b>{kes(q.monthly_commitment)}</b></div>
        <div><small>Approval</small><b>{q.approval_label}</b></div></div>
      <table className="tbl compact coll-tbl"><tbody>{q.schedule.map((s: any) => <tr key={s.n}><td>{s.label}</td><td>{s.due}</td><td className="num">{n0(s.amount)}</td></tr>)}</tbody></table>
      {q.blockers.length > 0 && <div className="callout warn">{q.blockers.join("; ")}. A commercial manager may override with a reason.</div>}
      <div className="toolbar" style={{ marginTop: 8 }}>
        <label className="f">Customer accepts by<select value={p.acceptance} onChange={(e) => setP({ ...p, acceptance: e.target.value })}><option value="OTP">Code sent to their phone</option><option value="SIGNED">Signed form (upload in documents)</option></select></label>
        {q.blockers.length > 0 && <input placeholder="Override reason" value={p.override_reason ?? ""} onChange={(e) => setP({ ...p, override_reason: e.target.value })} />}
        <button onClick={() => act(() => post("/cis/collections/arrangements", { acc_no: acc, ...p, signed_form: p.acceptance === "SIGNED" ? "ON_FILE" : undefined }),
          (r) => `${r.plan_no} · ${low(r.status)}`, (r) => { setMade(r); onDone(); })}>Offer arrangement</button></div>
    </>}
  </div>;
}

function HoldForms({ acc, codes, onDone }: { acc: string; codes: any; onDone: () => void }) {
  const act = useAct();
  const [h, setH] = useState<any>({ reason: "", until: "", scope: "ENFORCEMENT" });
  const [v, setV] = useState<any>({ kind: "MEDICAL", note: "" });
  return <div className="form-grid">
    <h4 className="span2">Hold enforcement</h4>
    <label className="f span2">Reason<input value={h.reason} onChange={(e) => setH({ ...h, reason: e.target.value })} placeholder="e.g. bereavement, awaiting county payment" /></label>
    <label className="f">Until (≤ 90 days)<input type="date" value={h.until} onChange={(e) => setH({ ...h, until: e.target.value })} /></label>
    <label className="f">Scope<select value={h.scope} onChange={(e) => setH({ ...h, scope: e.target.value })}><option value="ENFORCEMENT">Enforcement only</option><option value="ALL">All contact</option></select></label>
    <div className="span2"><button className="secondary" disabled={!h.reason.trim()} onClick={() => act(() => post("/cis/collections/holds", { acc_no: acc, ...h }), () => "Hold recorded", onDone)}>Add hold</button></div>
    <h4 className="span2">Vulnerability register</h4>
    <label className="f">Kind<select value={v.kind} onChange={(e) => setV({ ...v, kind: e.target.value })}>{Object.entries(codes.vulnerability).map(([k, l]) => <option key={k} value={k}>{l as string}</option>)}</select></label>
    <label className="f">Note / evidence<input value={v.note} onChange={(e) => setV({ ...v, note: e.target.value })} /></label>
    <div className="span2"><button className="secondary" onClick={() => act(() => post("/cis/collections/vulnerable", { acc_no: acc, ...v }), () => "Recorded: disconnection now needs a manager", onDone)}>Register</button></div>
  </div>;
}

function Timeline({ rows }: { rows: any[] }) {
  return <ul className="timeline">{rows.map((r, i) => <li key={i} className={`tl-${r.t}`}><span className="tl-t">{low(r.t)}</span>
    <span className="tl-when">{dateTime(r.at)}</span><span className="tl-what"><b>{r.ref}</b> {r.detail}{r.who ? <small> · {r.who}</small> : null}</span>
    {r.amount !== null && r.amount !== undefined && <span className="num">{n0(r.amount)}</span>}</li>)}</ul>;
}

// ================================================================== orders board
const COLS: [string, string, string][] = [["NOTICE", "Notice running", "Final notice served; the notice period has not ended"], ["READY", "Ready to order", "Notice period over: a second person orders after the re-check"],
  ["ORDERED", "In the field", "Approved and assigned; the phone re-checks before the cut"], ["DISCONNECTED", "Disconnected", "Supply off; tamper watch on"],
  ["RECONNECT", "Reconnect · 24 h", "Cleared: restore within the SLA"], ["DONE", "Closed (14 days)", "Reconnected, cancelled or meter removed"]];

export function OrdersBoard() {
  const { can } = useAuth();
  const act = useAct();
  const [q, setQ] = useState("");
  const d = useApi<any>(`/cis/collections/orders?${qs({ q })}`, [q]);
  const [sel, setSel] = useState<Set<number>>(new Set());
  const [ord, setOrd] = useState<any>({ assigned_to: "", planned_on: "" });
  const [cancel, setCancel] = useState<any>(null);
  const [serve, setServe] = useState<any>(null);
  const [move, setMove] = useState<any>(null);
  const [acc, setAcc] = useState<string | null>(null);
  const x = d.data;
  const toggle = (id: number) => { const n = new Set(sel); n.has(id) ? n.delete(id) : n.add(id); setSel(n); };
  return (
    <>
      <PageHeader title="Disconnection & reconnection orders" sub="One life cycle from notice to reconnection. Every order is re-checked when it is ordered and again at the meter; the check is kept with the order."
        actions={<><input placeholder="Search" value={q} onChange={(e) => setQ(e.target.value)} /><a className="btn secondary" href="/api/cis/disconnections/sheet" target="_blank" rel="noreferrer"><Icon name="printer" /> Sheet</a><UserBox /></>} />
      <ErrorBox error={d.error} />
      {x?.alerts?.length > 0 && <div className="alert-strip">{x.alerts.slice(0, 6).map((a: any) => <div key={a.id} className={`al al-${a.kind.startsWith("RC") ? "sla" : "x"}`}>
        <Icon name="alert" /> {a.message} <small>{dateTime(a.at)}</small><button className="ghost small" onClick={() => act(() => post(`/cis/collections/alerts/${a.id}/seen`), () => "Noted", d.reload)}>dismiss</button></div>)}</div>}
      {sel.size > 0 && can("disconnections", "approve") && <div className="toolbar callout">
        <b>{sel.size} ready</b>
        <label className="f">Officer<select value={ord.assigned_to} onChange={(e) => setOrd({ ...ord, assigned_to: e.target.value })}><option value="">Choose…</option>
          {(x?.officers ?? []).map((o: any) => <option key={o.username} value={o.username}>{o.username} · {o.profile}</option>)}</select></label>
        <label className="f">Planned for<input type="date" value={ord.planned_on} onChange={(e) => setOrd({ ...ord, planned_on: e.target.value })} /></label>
        <button disabled={!ord.assigned_to} onClick={() => act(() => post("/cis/collections/orders/approve", { ids: [...sel], ...ord }),
          (r) => `${r.ordered} ordered${r.skipped.length ? ` · ${r.skipped.length} not: ${r.skipped.map((s: any) => `${s.order_no ?? s.id} — ${s.why}`).join("; ")}` : ""}`, () => { setSel(new Set()); d.reload(); })}>Order disconnection</button>
      </div>}
      {!x ? <Loading /> : <div className="kanban">{COLS.map(([k, l, hint]) => <div key={k} className={`kcol kc-${k}`}>
        <div className="khead" title={hint}><b>{l}</b><span>{n0(x.counts[k])}</span></div>
        <div className="kbody">{(x.columns[k] ?? []).slice(0, 80).map((o: any) => <div key={o.id} className={`kcard ${o.on_hold ? "held" : ""} ${sel.has(o.id) ? "sel" : ""}`}>
          <div className="kc-top">{k === "READY" && <input type="checkbox" checked={sel.has(o.id)} onChange={() => toggle(o.id)} />}
            <a onClick={() => setAcc(o.acc_no)}><b>{o.acc_no}</b></a><span className="small-note">{o.order_no}</span></div>
          <div className="small-note">{o.name} · {o.zone}</div>
          <div className="kc-mid"><span>{kes(o.overdue_now ?? o.balance)}</span>
            {o.reason === "SELF_RECONNECTION" && <span className="badge bad">self-reconnected</span>}
            {o.protected_kind && <span className="badge warn" title="Protected customer">{low(o.protected_kind)}</span>}
            {o.on_hold && <span className="badge bad" title={o.on_hold}>on hold</span>}
            {o.notice_proof ? <span className="badge ok" title="Proof of service">{low(o.notice_proof)}</span> : k === "NOTICE" || k === "READY" ? <span className="badge warn">no proof yet</span> : null}
            {o.wrongful && <span className="badge bad">wrongful</span>}</div>
          <div className="small-note">
            {k === "NOTICE" && `notice ends ${o.notice_due}`}
            {k === "READY" && `notice ended ${o.notice_due}`}
            {k === "ORDERED" && `${o.assigned_to ?? "unassigned"}${o.planned_on ? ` · ${o.planned_on}` : ""}${o.attempts ? ` · ${o.attempts} attempt(s)` : ""}${o.outcome_code ? ` · last: ${low(o.outcome_code)}` : ""}`}
            {k === "DISCONNECTED" && `${o.days_off ?? 0} day(s) off · seal ${o.seal_no ?? "–"} · ${low(o.method)}`}
            {k === "RECONNECT" && <span className={o.sla_hours_left < 0 ? "bad-text" : o.sla_hours_left < 4 ? "warn-text" : ""}>{o.sla_hours_left < 0 ? `${Math.abs(o.sla_hours_left)} h over SLA` : `${o.sla_hours_left} h left`} · {o.assigned_to ?? "–"} · fee {o.reconnection_invoice_no ?? "none"}</span>}
            {k === "DONE" && `${low(o.status)}${o.cancel_code ? ` · ${low(o.cancel_code)}` : ""}`}
          </div>
          <div className="kc-act">
            {(k === "NOTICE" || k === "READY") && !o.notice_proof && can("disconnections", "add") && <button className="ghost small" onClick={() => setServe(o)}>proof of service</button>}
            {(k === "ORDERED" || k === "RECONNECT") && can("disconnections", "approve") && <button className="ghost small" onClick={() => setMove(o)}>re-assign</button>}
            {(k === "NOTICE" || k === "READY" || k === "ORDERED") && can("disconnections", "approve") && <button className="ghost small" onClick={() => setCancel(o)}>cancel</button>}
            {k === "DISCONNECTED" && can("disconnections", "add") && <button className="ghost small" onClick={() => act(() => post(`/cis/collections/orders/${o.id}/reconnect`), (r) => `Reconnection ordered${r.invoice ? `, fee ${r.invoice}` : ""}`, d.reload)}>reconnect</button>}
            {(k === "DISCONNECTED" || k === "RECONNECT" || k === "DONE") && o.disconnected_at && !o.wrongful && can("disconnections", "approve") &&
              <button className="ghost small" onClick={() => { const note = window.prompt("Why was this disconnection wrongful?"); if (note) act(() => post(`/cis/collections/orders/${o.id}/wrongful`, { note }), () => "Marked wrongful — reconnection without fee", d.reload); }}>wrongful</button>}
          </div>
        </div>)}</div>
      </div>)}</div>}
      {cancel && <Modal title={`Cancel ${cancel.order_no}`} onClose={() => setCancel(null)}><CancelForm codes={x.codes.cancel} onSave={(b) => act(() => post(`/cis/collections/orders/${cancel.id}/cancel`, b), () => "Cancelled", () => { setCancel(null); d.reload(); })} /></Modal>}
      {serve && <Modal title={`Proof of service · ${serve.order_no}`} onClose={() => setServe(null)}><ServeForm onSave={(b) => act(() => post(`/cis/collections/orders/${serve.id}/serve`, b), () => "Recorded", () => { setServe(null); d.reload(); })} /></Modal>}
      {move && <Modal title={`Re-assign ${move.order_no}`} onClose={() => setMove(null)}><ReassignForm order={move} officers={x?.officers ?? []}
        onSave={(b) => act(() => post(`/cis/collections/orders/${move.id}/reassign`, b), (r) => `Now with ${r.to}`, () => { setMove(null); d.reload(); })} /></Modal>}
      {acc && <Customer360 acc={acc} onClose={() => { setAcc(null); d.reload(); }} />}
    </>
  );
}

/** Move an order in the field to another officer without cancelling it: the order, its checks and its notice stay; the change is logged. */
function ReassignForm({ order, officers, onSave }: { order: any; officers: any[]; onSave: (b: any) => void }) {
  const [b, setB] = useState<any>({ assigned_to: "", planned_on: order.planned_on ?? "", reason: "" });
  const h = useApi<any[]>(`/cis/collections/orders/${order.id}/assignments`, [order.id]);
  return <>
    <p className="small-note">Now with <b>{order.assigned_to ?? "nobody"}</b>{order.planned_on ? ` for ${order.planned_on}` : ""}. The order keeps its notice, checks and attempts; only the officer (and date) change.</p>
    <label className="f">New officer<select value={b.assigned_to} onChange={(e) => setB({ ...b, assigned_to: e.target.value })}><option value="">Choose…</option>
      {officers.filter((o) => o.username !== order.assigned_to).map((o) => <option key={o.username} value={o.username}>{o.username} · {o.profile}</option>)}</select></label>
    <label className="f">Planned for<input type="date" value={b.planned_on} onChange={(e) => setB({ ...b, planned_on: e.target.value })} /></label>
    <label className="f">Why<select value={["Officer on leave", "Workload", "Conflict of interest", "Officer resisted at site", "Closer to the premises"].includes(b.reason) ? b.reason : ""} onChange={(e) => setB({ ...b, reason: e.target.value })}>
      <option value="">Choose or type below…</option>{["Officer on leave", "Workload", "Conflict of interest", "Officer resisted at site", "Closer to the premises"].map((r) => <option key={r}>{r}</option>)}</select></label>
    <label className="f">Note<input value={b.reason} onChange={(e) => setB({ ...b, reason: e.target.value })} /></label>
    <button disabled={!b.assigned_to || !b.reason.trim()} onClick={() => onSave(b)}>Re-assign</button>
    {(h.data?.length ?? 0) > 0 && <><h4 style={{ marginTop: 16 }}>Earlier assignments</h4><table className="coll-tbl"><tbody>{h.data!.map((a: any) => <tr key={a.id}><td>{dateTime(a.at)}</td><td>{a.from_user ?? "—"} → <b>{a.to_user}</b></td><td>{a.reason}</td><td>{a.by_user}</td></tr>)}</tbody></table></>}
  </>;
}

function CancelForm({ codes, onSave }: { codes: Record<string, string>; onSave: (b: any) => void }) {
  const [b, setB] = useState<any>({ code: "", note: "" });
  return <><label className="f">Why<select value={b.code} onChange={(e) => setB({ ...b, code: e.target.value })}><option value="">Choose…</option>{Object.entries(codes).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
    <label className="f">Note<input value={b.note} onChange={(e) => setB({ ...b, note: e.target.value })} /></label><button disabled={!b.code} onClick={() => onSave(b)}>Cancel order</button></>;
}

function ServeForm({ onSave }: { onSave: (b: any) => void }) {
  const [b, setB] = useState<any>({ proof: "HAND_DELIVERED", note: "", photo: null });
  const pick = (f?: File) => { if (!f) return; const r = new FileReader(); r.onload = () => setB({ ...b, photo: r.result }); r.readAsDataURL(f); };
  return <><label className="f">How it was served<select value={b.proof} onChange={(e) => setB({ ...b, proof: e.target.value })}>
    <option value="HAND_DELIVERED">Hand delivered (photo)</option><option value="POSTED">Registered post</option><option value="EMAIL">Email</option><option value="SMS_DELIVERED">SMS delivery report</option></select></label>
    {b.proof === "HAND_DELIVERED" && <label className="f">Photo<input type="file" accept="image/*" capture="environment" onChange={(e) => pick(e.target.files?.[0])} /></label>}
    <label className="f">Note<input value={b.note} onChange={(e) => setB({ ...b, note: e.target.value })} placeholder="who received it" /></label>
    <button disabled={b.proof === "HAND_DELIVERED" && !b.photo} onClick={() => onSave(b)}>Save</button></>;
}

// ================================================================== arrangements
export function Arrangements() {
  const act = useAct();
  const [status, setStatus] = useState("INBOX");
  const d = useApi<any>(`/cis/collections/arrangements?${qs({ status })}`, [status]);
  const [open, setOpen] = useState<number | null>(null);
  const [acc, setAcc] = useState<string | null>(null);
  const cnt = Object.fromEntries((d.data?.counts ?? []).map((c: any) => [c.status, c]));
  return (
    <>
      <PageHeader title="Payment arrangements" sub="Down payment and term by customer segment, accepted by the customer (one-time code, signed form or the portal), approved at the level the amount needs, and watched instalment by instalment: one missed instalment earns a warning, the second ends it."
        actions={<UserBox />} />
      <div className="grid g4" style={{ marginBottom: 10 }}>
        <Stat label="Waiting (acceptance / approval)" value={n0(cnt.PENDING?.n ?? 0)} hint={kes(cnt.PENDING?.arrears ?? 0)} onClick={() => setStatus("INBOX")} />
        <Stat label="Active" value={n0(cnt.ACTIVE?.n ?? 0)} hint={kes(cnt.ACTIVE?.arrears ?? 0)} onClick={() => setStatus("ACTIVE")} />
        <Stat label="Completed" value={n0(cnt.COMPLETED?.n ?? 0)} tone="ok" onClick={() => setStatus("COMPLETED")} />
        <Stat label="Defaulted" value={n0(cnt.DEFAULTED?.n ?? 0)} tone={cnt.DEFAULTED?.n ? "bad" : undefined} onClick={() => setStatus("DEFAULTED")} />
      </div>
      <Tabs value={status} onChange={setStatus} tabs={[["INBOX", "Inbox"], ["ACTIVE", "Active"], ["AT_RISK", "At risk"], ["DEFAULTED", "Defaulted"], ["COMPLETED", "Completed"], ["", "All"]]} />
      <ErrorBox error={d.error} />
      {!d.data ? <Loading /> : <table className="tbl coll-tbl">
        <thead><tr><th>Arrangement</th><th>Account</th><th>Segment</th><th className="num">Arrears</th><th className="num">Down</th><th className="num">Instalment</th><th className="num">Paid</th>
          <th>Accepted</th><th>Approval</th><th>Status</th><th>Next due</th><th /></tr></thead>
        <tbody>{d.data.rows.map((r: any) => <tr key={r.id}>
          <td><a onClick={() => setOpen(r.id)}><b>{r.plan_no}</b></a><div className="small-note">{r.channel === "PORTAL" ? "customer portal" : r.created_by} · {dateTime(r.created_at)}</div></td>
          <td><a onClick={() => setAcc(r.acc_no)}>{r.acc_no}</a><div className="small-note">{r.name}</div></td><td>{low(r.segment)}</td>
          <td className="num">{n0(r.arrears)}</td><td className="num">{n0(r.down_payment)}</td><td className="num">{n0(r.installment)} × {r.installments}</td><td className="num">{n0(r.paid)}</td>
          <td>{r.accepted_at ? <span className="badge ok">{low(r.accepted_via)}</span> : <span className="badge warn">waiting</span>}</td>
          <td className="small-note">{d.data.levels[r.approval_level] ?? r.approval_level}{r.approved_by ? ` · ${r.approved_by}` : ""}</td>
          <td><span className={`badge ${r.status === "ACTIVE" ? (r.misses ? "warn" : "ok") : r.status === "DEFAULTED" ? "bad" : r.status === "COMPLETED" ? "ok" : ""}`}>{low(r.status)}{r.misses ? ` · ${r.misses} missed` : ""}</span></td>
          <td>{r.next_due ?? "–"}</td>
          <td>{r.status === "PENDING" && <><button className="small" onClick={() => act(() => post(`/cis/collections/arrangements/${r.id}/approve`, {}), (x) => low(x.status), d.reload)}>Approve</button>
            <button className="ghost small" onClick={() => { const note = window.prompt("Why reject?"); if (note) act(() => post(`/cis/collections/arrangements/${r.id}/reject`, { note }), () => "Rejected", d.reload); }}>Reject</button></>}</td>
        </tr>)}</tbody></table>}
      {open && <ArrangementView id={open} onClose={() => { setOpen(null); d.reload(); }} />}
      {acc && <Customer360 acc={acc} onClose={() => { setAcc(null); d.reload(); }} />}
    </>
  );
}

function ArrangementView({ id, onClose }: { id: number; onClose: () => void }) {
  const d = useApi<any>(`/cis/collections/arrangements/${id}`, [id]);
  const p = d.data?.plan;
  return <Modal title={p ? `${p.plan_no} · ${p.acc_no} ${p.name ?? ""}` : "Arrangement"} onClose={onClose}>
    {!p ? <Loading /> : <>
      <div className="plan-sum"><div><small>Arrears</small><b>{kes(p.arrears)}</b></div><div><small>Segment</small><b>{low(p.segment)}</b></div><div><small>Status</small><b>{low(p.status)}</b></div>
        <div><small>Accepted</small><b>{p.accepted_at ? `${low(p.accepted_via)} · ${dateTime(p.accepted_at)}` : "not yet"}</b></div><div><small>Approved</small><b>{p.approved_by ?? "–"}</b></div></div>
      <table className="tbl compact coll-tbl"><thead><tr><th>#</th><th>Due</th><th className="num">Amount</th><th className="num">Paid</th><th>Status</th></tr></thead>
        <tbody>{d.data.installments.map((i: any) => <tr key={i.n}><td>{i.n === 0 ? "Down" : i.n}</td><td>{i.due_date}</td><td className="num">{n0(i.amount)}</td><td className="num">{n0(i.paid)}</td>
          <td><span className={`badge ${i.status === "PAID" ? "ok" : i.status === "LATE" ? "bad" : ""}`}>{low(i.status)}</span></td></tr>)}</tbody></table>
      {p.waiver_adj_no && <div className="callout ok">Earned waiver raised: {p.waiver_adj_no}</div>}
      {p.note && <div className="small-note">{p.note}</div>}
    </>}
  </Modal>;
}

// ================================================================== dashboard
const KPIS: [string, string, (v: any) => string, string][] = [
  ["efficiency_3m", "Collection efficiency (3 months)", (v) => v == null ? "–" : `${v}%`, "cash collected ÷ amount billed, last three months incl. this month"],
  ["efficiency_12m", "Collection efficiency (12 months)", (v) => v == null ? "–" : `${v}%`, "same, over twelve months"],
  ["rpc_rate", "Right-party contact", (v) => v == null ? "–" : `${v}%`, "calls and visits that reached the customer (30 days)"],
  ["ptp_rate", "Promise rate", (v) => v == null ? "–" : `${v}%`, "promises ÷ right-party contacts"],
  ["ptp_kept", "Promises kept", (v) => v == null ? "–" : `${v}%`, "kept ÷ (kept + broken), 6 months"],
  ["arrangement_success", "Arrangements completed", (v) => v == null ? "–" : `${v}%`, "completed ÷ (completed + defaulted)"],
  ["disconnection_conversion", "Paid after disconnection", (v) => v == null ? "–" : `${v}%`, "disconnected accounts that paid within 30 days (90 days)"],
  ["reconnect_24h", "Reconnected within 24 h", (v) => v == null ? "–" : `${v}%`, "regulatory service level"],
  ["wrongful", "Wrongful disconnections", (v) => n0(v), "90 days — target zero"],
  ["self_reconnections", "Self-reconnections caught", (v) => n0(v), "tamper checks confirmed, 12 months"],
  ["evidence", "Evidence complete", (v) => v == null ? "–" : `${v}%`, "seal, photos before and after, GPS in the geofence"],
  ["contact_coverage", "Debtors with a mobile", (v) => v == null ? "–" : `${v}%`, "without one, only visits and letters work"],
  ["digital_share", "Digital payments", (v) => v == null ? "–" : `${v}%`, "M-Pesa / bank share of cash, 30 days"],
  ["arrangements_active", "Active arrangements", (v) => n0(v), "on track and in arrears"],
];
const AGE_COLORS = ["#9FC5E8", "#F6D28B", "#F2B36B", "#E98E4E", "#D9653B", "#B83A2B", "#7A1F1A"];

export function CollectionsDashboard() {
  const { can } = useAuth();
  const act = useAct();
  const d = useApi<any>("/cis/collections/dashboard");
  const pv = useApi<any>("/cis/collections/provision");
  const wo = useApi<any[]>("/cis/collections/write-offs");
  const [tab, setTab] = useState("perf");
  const x = d.data;
  return (
    <>
      <PageHeader title="Collections performance" sub="Efficiency, ageing and its movement, contact and promise quality, disconnection outcomes, the 30-day cash forecast, provisions and write-offs."
        actions={<><Link className="btn secondary" to="/cis/collections">Workbench</Link><UserBox /></>} />
      <Tabs value={tab} onChange={setTab} tabs={[["perf", "Performance"], ["ageing", "Ageing & roll rates"], ["people", "Officers & data quality"], ["prov", "Provision (IFRS 9)"], ["wo", "Write-offs"]]} />
      <ErrorBox error={d.error} />
      {!x ? <Loading /> : <>
        {tab === "perf" && <>
          <div className="grid g4" style={{ margin: "10px 0" }}>
            <Stat label="Receivables" value={compact(x.kpis.receivables)} hint={`${n0(x.kpis.cases)} accounts`} />
            <Stat label="Overdue" value={compact(x.kpis.overdue)} hint={`${Math.round(100 * x.kpis.overdue / (x.kpis.receivables || 1))}% of receivables`} tone="warn" />
            <Stat label="Cash forecast · 30 days" value={compact(x.kpis.forecast_30d)} />
            <Stat label="Debtor days" value={n0(x.kpis.debtor_days)} hint="receivables ÷ (12-month billing ÷ 365)" />
          </div>
          <div className="kpi-grid">{KPIS.map(([k, l, fmt, hint]) => <div key={k} className="kpi"><div className="kpi-l">{l}</div><div className="kpi-v">{fmt(x.kpis[k])}</div><div className="kpi-h">{hint}</div></div>)}</div>
          <div className="grid g2" style={{ marginTop: 12 }}>
            <div className="card"><h3>Billed and collected by month</h3><div style={{ height: 240 }}><ResponsiveContainer><BarChart data={x.efficiency} margin={{ left: 0, right: 8 }} barGap={2}>
              <CartesianGrid stroke="#eef1f5" vertical={false} /><XAxis dataKey="month" tick={{ fontSize: 11 }} tickFormatter={(m) => m.slice(0, 3)} /><YAxis tick={{ fontSize: 11 }} tickFormatter={compact} />
              <Tooltip formatter={(v: any) => kes(v)} /><Legend /><Bar dataKey="billed" name="Billed" fill="#9FB3C8" radius={[4, 4, 0, 0]} /><Bar dataKey="collected" name="Collected" fill="#1E73BE" radius={[4, 4, 0, 0]} />
            </BarChart></ResponsiveContainer></div></div>
            <div className="card"><h3>Collection efficiency, %</h3><div style={{ height: 240 }}><ResponsiveContainer><LineChart data={x.efficiency} margin={{ left: 0, right: 8 }}>
              <CartesianGrid stroke="#eef1f5" vertical={false} /><XAxis dataKey="month" tick={{ fontSize: 11 }} tickFormatter={(m) => m.slice(0, 3)} /><YAxis tick={{ fontSize: 11 }} domain={[0, "auto"]} />
              <Tooltip formatter={(v: any) => v == null ? "bills not out" : `${v}%`} /><Line dataKey="efficiency" name="Efficiency" stroke="#12805c" strokeWidth={2} dot={{ r: 4 }} connectNulls={false} />
            </LineChart></ResponsiveContainer></div><div className="small-note">A month with no ratio had its bills issued after the month ended.</div></div>
          </div>
          <div className="grid g2" style={{ marginTop: 12 }}>
            <div className="card"><h3>Enforcement funnel (90 days)</h3><table className="tbl compact coll-tbl"><tbody>{x.funnel.map((f: any) => <tr key={f.step}><td>{f.step}</td><td className="num"><b>{n0(f.n)}</b></td></tr>)}</tbody></table></div>
            <div className="card"><h3>30-day cash forecast</h3><table className="tbl compact coll-tbl"><tbody>{x.forecast.map((f: any) => <tr key={f.source}><td>{f.source}</td><td className="num">{kes(f.amount)}</td></tr>)}
              <tr><td><b>Total</b></td><td className="num"><b>{kes(x.kpis.forecast_30d)}</b></td></tr></tbody></table>
              <h3 style={{ marginTop: 12 }}>Do the reminders work?</h3>
              <div className="small-note">Low-risk accounts held out of automated messages (control group) against those messaged, cured within 30 days:
                {x.control.treated_cure == null ? " not enough history yet." : ` messaged ${x.control.treated_cure}% (${n0(x.control.treated)}) vs control ${x.control.control_cure}% (${n0(x.control.control)}) — lift ${x.control.lift} points.`}</div></div>
          </div>
        </>}
        {tab === "ageing" && <>
          <div className="card" style={{ marginTop: 10 }}><h3>Ageing of receivables (first-in-first-out)</h3><div style={{ height: 230 }}><ResponsiveContainer><BarChart data={x.ageing} margin={{ left: 0, right: 8 }}>
            <CartesianGrid stroke="#eef1f5" vertical={false} /><XAxis dataKey="bucket" tick={{ fontSize: 11 }} /><YAxis tick={{ fontSize: 11 }} tickFormatter={compact} /><Tooltip formatter={(v: any) => kes(v)} />
            <Bar dataKey="amount" name="Amount" radius={[4, 4, 0, 0]} fill="#1E73BE" />
          </BarChart></ResponsiveContainer></div></div>
          <div className="card" style={{ marginTop: 12 }}><h3>Where last period's balances went {x.roll.from ? <small className="muted">({x.roll.from} → {x.roll.to})</small> : null}</h3>
            {!x.roll.matrix.length ? <p className="muted">Needs two month-end snapshots.</p> : <div className="table-wrap"><table className="tbl compact roll coll-tbl">
              <thead><tr><th>From \ to</th><th className="num">Accounts</th>{["CURRENT", "1-30", "31-60", "61-90", "91-180", "181-365", "365+", "CLEARED"].map((b) => <th key={b} className="num">{low(b)}</th>)}</tr></thead>
              <tbody>{x.roll.matrix.map((r: any) => <tr key={r.from}><td><b>{low(r.from)}</b></td><td className="num">{n0(r.n)}</td>
                {["CURRENT", "1-30", "31-60", "61-90", "91-180", "181-365", "365+", "CLEARED"].map((b) => <td key={b} className="num heat" style={{ background: `rgba(30,115,190,${Math.min(0.85, (r[b] ?? 0) / 100)})`, color: (r[b] ?? 0) > 50 ? "#fff" : undefined }}>{r[b] ? `${r[b]}%` : ""}</td>)}</tr>)}</tbody></table></div>}
            <div className="small-note">Each row adds to 100 %. To the right of the diagonal is roll-forward (getting worse); the "current" and "cleared" columns are cures.</div></div>
          {x.roll.trend.length > 0 && <div className="card" style={{ marginTop: 12 }}><h3>Roll-forward rate by bucket, %</h3><div style={{ height: 230 }}><ResponsiveContainer><LineChart data={x.roll.trend} margin={{ left: 0, right: 8 }}>
            <CartesianGrid stroke="#eef1f5" vertical={false} /><XAxis dataKey="month" tick={{ fontSize: 10 }} /><YAxis tick={{ fontSize: 11 }} /><Tooltip /><Legend />
            {["1-30", "31-60", "61-90", "91-180"].map((b, i) => <Line key={b} dataKey={`roll_${b}`} name={b} stroke={AGE_COLORS[i + 1]} strokeWidth={2} dot={{ r: 3 }} />)}
          </LineChart></ResponsiveContainer></div></div>}
        </>}
        {tab === "people" && <div className="grid g2" style={{ marginTop: 10 }}>
          <div className="card"><h3>Officers (30 days)</h3><table className="tbl compact coll-tbl"><thead><tr><th>Officer</th><th className="num">Actions</th><th className="num">Contacts</th><th className="num">RPC</th><th className="num">Promises</th><th className="num">Notices</th><th className="num">Paid ≤ 7 d after RPC</th></tr></thead>
            <tbody>{x.officers.map((o: any) => <tr key={o.officer}><td>{o.officer}</td><td className="num">{n0(o.actions)}</td><td className="num">{n0(o.contacts)}</td><td className="num">{n0(o.rpc)}</td><td className="num">{n0(o.ptp)}</td><td className="num">{n0(o.notices)}</td><td className="num">{n0(o.collected_after)}</td></tr>)}</tbody></table>
            <h3 style={{ marginTop: 12 }}>Portfolios and targets (this month)</h3>
            {!x.targets.length ? <p className="muted">No portfolios set: assign zones to officers in the collections policy.</p> :
              <table className="tbl compact coll-tbl"><thead><tr><th>Officer</th><th>Zones</th><th className="num">Cases</th><th className="num">Target</th><th className="num">Collected</th></tr></thead>
                <tbody>{x.targets.map((t: any) => <tr key={t.officer}><td>{t.officer}</td><td>{(t.zones ?? []).join(", ")}</td><td className="num">{n0(t.cases)}</td><td className="num">{n0(t.target)}</td><td className="num">{n0(t.collected)} ({t.target ? Math.round(100 * t.collected / t.target) : "–"}%)</td></tr>)}</tbody></table>}
            <h3 style={{ marginTop: 12 }}>Reasons customers give (90 days)</h3>
            <table className="tbl compact coll-tbl"><tbody>{x.reasons.map((r: any) => <tr key={r.reason_code}><td>{low(r.reason_code)}</td><td className="num">{n0(r.n)}</td></tr>)}</tbody></table></div>
          <div className="card"><h3>Data quality of debtor records</h3><table className="tbl compact coll-tbl"><tbody>
            <tr><td>Cases</td><td className="num">{n0(x.data_quality.cases)}</td></tr><tr><td>No mobile number</td><td className="num bad-text">{n0(x.data_quality.no_phone)}</td></tr>
            <tr><td>No email</td><td className="num">{n0(x.data_quality.no_email)}</td></tr><tr><td>No GPS position</td><td className="num">{n0(x.data_quality.no_gps)}</td></tr>
            <tr><td>No meter number</td><td className="num">{n0(x.data_quality.no_meter)}</td></tr><tr><td>Mobile numbers shared by more than 5 accounts</td><td className="num">{n0(x.data_quality.shared_phones)}</td></tr></tbody></table>
            <div className="small-note">Accounts with no mobile and a small debt get the "collect a mobile number" action: meter readers see it on their route and capture the number on the next round.</div></div>
        </div>}
        {tab === "prov" && (!pv.data ? <Loading /> : <div className="card" style={{ marginTop: 10 }}>
          <div className="toolbar"><h3 style={{ margin: 0, flex: 1 }}>Expected credit loss — simplified approach (provision matrix)</h3>
            <span>Gross {kes(pv.data.gross)} · provision <b>{kes(pv.data.provision)}</b> · coverage {pv.data.coverage}%</span>
            {can("debt", "add") && <button className="secondary" onClick={() => act(() => post("/cis/collections/provision"), (r) => `Run ${r.id} saved for approval`, pv.reload)}>Save run for approval</button>}</div>
          <div className="table-wrap"><table className="tbl compact coll-tbl"><thead><tr><th>Segment</th>{pv.data.buckets.map((b: string) => <th key={b} className="num">{low(b)}</th>)}<th className="num">Gross</th><th className="num">Provision</th></tr></thead>
            <tbody>{pv.data.lines.map((l: any) => <tr key={l.segment}><td><b>{low(l.segment)}</b></td>{l.buckets.map((b: any) => <td key={b.bucket} className="num"><div>{compact(b.gross)}</div><small className="muted">{b.rate}% → {compact(b.provision)}</small></td>)}
              <td className="num">{compact(l.gross)}</td><td className="num"><b>{compact(l.provision)}</b></td></tr>)}</tbody></table></div>
          <h3 style={{ marginTop: 12 }}>Runs</h3><table className="tbl compact coll-tbl"><tbody>{pv.data.runs.map((r: any) => <tr key={r.id}><td>#{r.id} · {r.as_at}</td><td className="num">{kes(r.provision)}</td>
            <td>{low(r.status)} · {r.created_by}{r.approved_by ? ` → ${r.approved_by}` : ""}</td>
            <td>{r.status === "DRAFT" && can("collections_l2", "approve") && <button className="small" onClick={() => act(() => post(`/cis/collections/provision/${r.id}/approve`), () => "Approved", pv.reload)}>Approve</button>}</td></tr>)}</tbody></table>
          <div className="small-note">Rates by segment and ageing bucket come from the collections policy (maker-checker). The approved run is what Finance books.</div>
        </div>)}
        {tab === "wo" && (!wo.data ? <Loading /> : <div className="card" style={{ marginTop: 10 }}>
          <h3>Write-off candidates</h3><div className="small-note">Over a year past due, account closed, dormant or disconnected, no payment for a year. A write-off is raised as a credit note and goes through the adjustment approvals.</div>
          <table className="tbl compact coll-tbl"><thead><tr><th>Account</th><th>Status</th><th className="num">Balance</th><th>Last paid</th><th className="num">Recovery actions</th><th /></tr></thead>
            <tbody>{wo.data.slice(0, 200).map((r: any) => <tr key={r.acc_no}><td><b>{r.acc_no}</b><div className="small-note">{r.name} · {r.zone}</div></td><td>{r.status}</td><td className="num">{n0(r.balance)}</td><td>{r.last_paid ?? "never"}</td>
              <td className="num">{n0(r.attempts)}{!r.meets_attempts && <span className="badge warn" title="Fewer than policy requires: a note is needed"> few</span>}</td>
              <td>{r.adj_no ? <Link to="/cis/adjustments">{r.adj_no}</Link> : can("debt", "add") && <button className="ghost small" onClick={() => { const note = window.prompt("Reason for writing off (estate, insolvency, untraceable…)"); if (note) act(() => post("/cis/collections/write-offs", { acc_no: r.acc_no, note }), (x) => `${x.adj_no} raised for approval`, wo.reload); }}>propose</button>}</td></tr>)}</tbody></table>
        </div>)}
      </>}
    </>
  );
}

// ================================================================== policy (maker-checker)
export function CollectionsPolicy() {
  const act = useAct();
  const d = useApi<any>("/cis/collections/policy");
  const [v, setV] = useState<any>(null);
  const [note, setNote] = useState("");
  useEffect(() => { if (d.data) setV(JSON.parse(JSON.stringify(d.data.settings))); }, [d.data]);
  if (!d.data || !v) return <><PageHeader title="Collections policy" sub="Reminder, disconnection and arrangement rules used by the collections workbench." /><Loading /></>;
  const set = (path: string[], val: any) => { const n = JSON.parse(JSON.stringify(v)); let o = n; path.slice(0, -1).forEach((k) => (o = o[k])); o[path[path.length - 1]] = val; setV(n); };
  const num = (path: string[], label: string, hint?: string) => {
    let cur: any = v; path.forEach((k) => (cur = cur?.[k]));
    return <label className="f">{label}<input type="number" value={cur ?? ""} onChange={(e) => set(path, e.target.value === "" ? null : Number(e.target.value))} />{hint && <small className="muted">{hint}</small>}</label>;
  };
  const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
  const days = (path: string[]) => { let cur: any = v; path.forEach((k) => (cur = cur?.[k])); return <div className="day-pick">{DAYS.map((dd, i) =>
    <label key={dd} className="chk"><input type="checkbox" checked={cur.includes(i)} onChange={(e) => set(path, e.target.checked ? [...cur, i].sort() : cur.filter((x: number) => x !== i))} />{dd}</label>)}</div>; };
  return (
    <>
      <PageHeader title="Collections policy" sub="Stages, disconnection rules, contact hours, scorecard, strategies, arrangements, approvals and provision rates. A change takes effect only when a second person approves it."
        actions={<UserBox />} />
      {d.data.pending.length > 0 && <div className="callout warn">{d.data.pending.map((p: any) => <div key={p.id} className="toolbar">
        <span>Change #{p.id} proposed by <b>{p.proposed_by}</b> {dateTime(p.proposed_at)}{p.note ? ` — ${p.note}` : ""}</span>
        <button className="small" onClick={() => act(() => post(`/cis/billing-settings/${p.id}/approve`, {}), () => "Approved: in force", d.reload)}>Approve</button>
        <button className="ghost small" onClick={() => act(() => post(`/cis/billing-settings/${p.id}/reject`, {}), () => "Rejected", d.reload)}>Reject</button></div>)}</div>}
      <div className="policy-grid">
        <section className="card"><h3>Life-cycle stages (first day past due)</h3><div className="form-grid">
          {["EARLY", "ENGAGE", "ENFORCE", "RECOVER", "RESOLVE"].map((k) => num(["stages", k], low(k)))}
          {num(["due_days"], "Bill due after (days)")}{num(["min_case"], "Smallest balance chased (KES)")}</div></section>
        <section className="card"><h3>Disconnection rules</h3><div className="form-grid">
          {num(["eligibility", "min_arrears"], "Minimum overdue (KES)")}{num(["eligibility", "min_avg_bills"], "…or average bills")}
          {num(["eligibility", "min_dpd"], "Minimum days past due")}{num(["eligibility", "notice_days"], "Notice period (days, ≥ 7)")}
          {num(["eligibility", "from_hour"], "From hour")}{num(["eligibility", "to_hour"], "To hour")}{num(["eligibility", "recent_payment_hours"], "Recent payment blocks (hours)")}
          {num(["geofence_m"], "Geofence (m)")}<label className="chk"><input type="checkbox" checked={!!v.eligibility.notice_proof} onChange={(e) => set(["eligibility", "notice_proof"], e.target.checked)} /> Proof of notice required</label>
          <div className="span2"><small className="muted">Days disconnections may be carried out</small>{days(["eligibility", "days"])}</div>
          <label className="f span2">Public holidays (YYYY-MM-DD, comma separated)<input value={v.holidays.join(", ")} onChange={(e) => set(["holidays"], e.target.value.split(",").map((s) => s.trim()).filter(Boolean))} /></label>
          <label className="f span2">Protected categories (keywords)<input value={v.protected_keywords.join(", ")} onChange={(e) => set(["protected_keywords"], e.target.value.split(",").map((s) => s.trim().toUpperCase()).filter(Boolean))} /></label></div></section>
        <section className="card"><h3>Contact and automation</h3><div className="form-grid">
          {num(["contact", "from_hour"], "Contact from hour")}{num(["contact", "to_hour"], "Contact to hour")}
          <div className="span2">{days(["contact", "days"])}</div>
          {num(["cadence_days"], "Days between automated messages")}{num(["control_pct"], "Control group (% of low risk)")}{num(["daily_sms_cap"], "Daily SMS cap")}
          {num(["capacity", "CALL"], "Calls per officer per day")}{num(["capacity", "VISIT"], "Visits per officer per day")}</div></section>
        <section className="card"><h3>Risk bands and value tiers</h3><div className="form-grid">
          {num(["bands", "MEDIUM"], "Medium risk from score")}{num(["bands", "HIGH"], "High risk from score")}
          {num(["tiers", "HIGH"], "High value: top % of balances")}{num(["tiers", "MEDIUM"], "Medium value: next %")}</div>
          <h4>Strategy matrix</h4><table className="tbl compact coll-tbl"><thead><tr><th>Risk \ value</th>{["LOW", "MEDIUM", "HIGH"].map((t) => <th key={t}>{low(t)}</th>)}</tr></thead>
            <tbody>{["LOW", "MEDIUM", "HIGH"].map((b) => <tr key={b}><td><b>{low(b)}</b></td>{["LOW", "MEDIUM", "HIGH"].map((t) => <td key={t}>
              <select value={v.matrix[b][t]} onChange={(e) => set(["matrix", b, t], e.target.value)}>{Object.entries(v.strategies).map(([k, s]: any) => <option key={k} value={k}>{s.label}</option>)}</select></td>)}</tr>)}</tbody></table>
        </section>
        <section className="card span2"><h3>Strategy ladders — the action each strategy takes at each stage</h3><table className="tbl compact coll-tbl"><thead><tr><th>Strategy</th>{["EARLY", "ENGAGE", "ENFORCE", "RECOVER", "RESOLVE"].map((s) => <th key={s}>{low(s)}</th>)}</tr></thead>
            <tbody>{Object.entries(v.strategies).map(([k, s]: any) => <tr key={k}><td>{s.label}</td>{["EARLY", "ENGAGE", "ENFORCE", "RECOVER", "RESOLVE"].map((st) => <td key={st}>
              <select value={s[st]} onChange={(e) => set(["strategies", k, st], e.target.value)}>{["SMS_REMINDER", "SMS_OVERDUE", "SMS_STK", "CALL", "VISIT", "FINAL_NOTICE", "RECOVERY_CALL", "LEGAL", "WRITE_OFF_REVIEW", "NONE"].map((a) =>
                <option key={a} value={a}>{d.data.codes.actions[a] ?? a}</option>)}</select></td>)}</tr>)}</tbody></table></section>
        <section className="card"><h3>Arrangements</h3><table className="tbl compact coll-tbl"><thead><tr><th>Segment</th><th>Min. down %</th><th>Max. months</th></tr></thead>
          <tbody>{Object.entries(v.arrangements).map(([k, p]: any) => <tr key={k}><td>{p.label}</td>
            <td><input type="number" value={p.min_down_pct} onChange={(e) => set(["arrangements", k, "min_down_pct"], Number(e.target.value))} /></td>
            <td><input type="number" value={p.max_months} onChange={(e) => set(["arrangements", k, "max_months"], Number(e.target.value))} /></td></tr>)}</tbody></table>
          <div className="form-grid">{num(["ptp_max_days"], "Promise to pay: max days")}{num(["grace_days"], "Grace days per instalment")}{num(["max_misses"], "Misses that end it")}
            {num(["max_plans_12m"], "Arrangements per 12 months")}{num(["earned_waiver_pct"], "Earned waiver (% of penalties)")}</div>
          <h4>Approval by amount</h4><table className="tbl compact coll-tbl"><tbody>{v.approval.map((a: any, i: number) => <tr key={i}><td>{a[0] == null ? "above" : <>up to <input type="number" value={a[0]} onChange={(e) => { const n = [...v.approval]; n[i] = [Number(e.target.value), a[1]]; set(["approval"], n); }} /></>}</td><td>{low(a[1])}</td></tr>)}</tbody></table></section>
        <section className="card"><h3>Reconnection and recovery</h3><div className="form-grid">
          {num(["reconnect_sla_hours"], "Reconnection SLA (hours)")}{num(["removal_after_days"], "Meter removal after (days off)")}{num(["max_attempts"], "Field attempts before escalation")}
          {num(["write_off", "min_dpd"], "Write-off: min days past due")}{num(["write_off", "no_payment_days"], "Write-off: days without payment")}{num(["write_off", "min_attempts"], "Write-off: min recovery actions")}</div></section>
        <section className="card"><h3>Provision rates (% by ageing bucket)</h3><table className="tbl compact coll-tbl"><thead><tr><th>Segment</th>{["current", "1-30", "31-60", "61-90", "91-180", "181-365", "365+"].map((b) => <th key={b}>{b}</th>)}</tr></thead>
          <tbody>{Object.entries(v.provision).map(([k, r]: any) => <tr key={k}><td>{low(k)}</td>{r.map((x: number, i: number) => <td key={i}><input type="number" step="0.5" style={{ width: 58 }} value={x}
            onChange={(e) => { const n = [...r]; n[i] = Number(e.target.value); set(["provision", k], n); }} /></td>)}</tr>)}</tbody></table></section>
        <section className="card"><h3>Officer portfolios</h3><PortfolioEditor value={v.portfolios ?? {}} onChange={(p) => set(["portfolios"], p)} /></section>
      </div>
      <div className="toolbar" style={{ position: "sticky", bottom: 0, background: "var(--bg, #fff)", padding: "10px 0" }}>
        <input style={{ flex: 1 }} placeholder="What changes and why" value={note} onChange={(e) => setNote(e.target.value)} />
        <button onClick={() => act(() => post("/cis/billing-settings/propose", { key: "collections", value: v, note }), (r) => r.message, () => { setNote(""); d.reload(); })}>Propose change</button>
      </div>
      <h3>History</h3><table className="tbl compact coll-tbl"><tbody>{d.data.history.map((h: any) => <tr key={h.id}><td>#{h.id}</td><td>{low(h.status)}</td><td>{h.proposed_by} → {h.decided_by ?? "–"}</td><td>{dateTime(h.proposed_at)}</td><td className="small-note">{h.note}</td></tr>)}</tbody></table>
    </>
  );
}

function PortfolioEditor({ value, onChange }: { value: Record<string, any>; onChange: (v: any) => void }) {
  const staff = useApi<any[]>("/cis/staff?module=debt&action=add");
  const opts = useApi<any>("/cis/accounts/options");
  const [u, setU] = useState("");
  return <>
    <table className="tbl compact coll-tbl"><thead><tr><th>Officer</th><th>Zones</th><th>Monthly target (KES)</th><th /></tr></thead>
      <tbody>{Object.entries(value).map(([k, p]: any) => <tr key={k}><td>{k}</td>
        <td><select multiple size={3} value={p.zones ?? []} onChange={(e) => onChange({ ...value, [k]: { ...p, zones: [...e.target.selectedOptions].map((o) => o.value) } })}>
          {(opts.data?.zones ?? []).map((z: string) => <option key={z}>{z}</option>)}</select></td>
        <td><input type="number" value={p.target ?? 0} onChange={(e) => onChange({ ...value, [k]: { ...p, target: Number(e.target.value) } })} /></td>
        <td><button className="ghost small" onClick={() => { const n = { ...value }; delete n[k]; onChange(n); }}>remove</button></td></tr>)}</tbody></table>
    <div className="toolbar"><select value={u} onChange={(e) => setU(e.target.value)}><option value="">Add officer…</option>{(staff.data ?? []).filter((s) => !value[s.username]).map((s) => <option key={s.username} value={s.username}>{s.full_name}</option>)}</select>
      <button className="secondary small" disabled={!u} onClick={() => { onChange({ ...value, [u]: { zones: [], target: 0 } }); setU(""); }}>Add</button></div>
  </>;
}
