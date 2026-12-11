import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { get, post, qs } from "../api";
import { ErrorBox, Loading, PageHeader, Stat, useApi } from "../components/ui";
import { dateTime, kes, month, n0, n2 } from "../format";
import { Icon } from "../icons";
import { useNotify } from "../notify";
import { Modal, UserBox } from "./common";

const lower = (s?: string | null) => (s ?? "").replace(/_/g, " ").toLowerCase();
const LEVEL = ["Auto", "L1", "L2", "L3", "Blocked"];

/** Risk score chip: the score, the level that must decide, and (when overdue) the escalation. */
export function Risk({ score, level, due }: { score?: number | null; level?: number | null; due?: string | null }) {
  if (score === null || score === undefined) return <span className="muted">–</span>;
  const lv = Number(level ?? 0);
  const tone = lv >= 4 ? "blocked" : lv === 3 ? "l3" : lv === 2 ? "l2" : lv === 1 ? "l1" : "auto";
  const late = due && new Date(due) < new Date();
  return <span className={`risk ${tone}`} title={`Risk score ${score}/100 · ${LEVEL[Math.min(lv, 4)]}${due ? ` · decide by ${dateTime(due)}` : ""}`}>
    <b>{score}</b><small>{LEVEL[Math.min(lv, 4)]}</small>{late && <i title="past its SLA: visible to the next level">⏱</i>}</span>;
}

export function slaLeft(due?: string | null) {
  if (!due) return "";
  const m = Math.round((new Date(due).getTime() - Date.now()) / 60000);
  const a = Math.abs(m);
  const t = a >= 1440 ? `${Math.floor(a / 1440)} d ${Math.floor((a % 1440) / 60)} h` : a >= 60 ? `${Math.floor(a / 60)} h ${a % 60} min` : `${a} min`;
  return m < 0 ? `${t} overdue` : `${t} left`;
}

// ------------------------------------------------------------------ meter-to-cash dashboard
const KPI: [string, string, string, boolean][] = [
  ["actual_read_rate", "Actual-read rate", "%", true], ["first_visit_success", "First-visit success", "%", true], ["auto_pass_rate", "Auto-pass rate", "%", true],
  ["exception_turnaround_h", "Exception turnaround (median)", "h", false], ["estimated_share", "Estimated bills", "%", false],
  ["rule_precision", "Rule precision", "%", true], ["reader_accuracy", "Reader accuracy", "%", true], ["billing_on_time", "Billing on time", "%", true],
  ["disputes_per_1000", "Reading disputes per 1,000 bills", "", false],
];

export function M2CDashboard() {
  const cycles = useApi<any[]>("/cis/cycles");
  const [period, setPeriod] = useState("");
  useEffect(() => { if (cycles.data?.length && !period) setPeriod(cycles.data[0].period); }, [cycles.data]);
  const d = useApi<any>(period ? `/cis/m2c/dashboard?period=${period}` : null, [period]);
  const x = d.data;
  return (
    <>
      <PageHeader title="Meter to cash" sub="The cycle live, from accounts due to bills posted, against the year-one targets. Every reading passes one screening path; nothing is billed until it passes or a named approver signs it off."
        actions={<><label className="f">Month<select value={period} onChange={(e) => setPeriod(e.target.value)}>{(cycles.data ?? []).map((c) => <option key={c.period} value={c.period}>{month(c.period)} · {c.status.toLowerCase()}</option>)}</select></label><UserBox /></>} />
      <ErrorBox error={d.error} />
      {!x ? <Loading /> : <>
        <div className="m2c-flow">{x.stages.map((s: any, i: number) => <div key={s.stage} className="m2c-step"><span>{s.stage}</span><b>{n0(s.n)}</b>{i < x.stages.length - 1 && <i>›</i>}</div>)}</div>
        <div className="grid g4" style={{ margin: "12px 0" }}>
          <Link to="/cis/approvals"><Stat click label="Waiting for approval" value={n0(x.counts.flagged)} tone={x.counts.overdue ? "bad" : undefined} hint={`${n0(x.counts.overdue)} past their SLA · ${n0(x.counts.blocked)} blocked`} /></Link>
          <Link to="/cis/field-jobs"><Stat click label="Re-reads & verifications open" value={n0(x.jobs.open)} tone={x.jobs.overdue ? "warn" : undefined} hint={`${n0(x.jobs.overdue)} overdue`} /></Link>
          <Stat label="Photo evidence" value={`${x.kpi.photo_coverage ?? "–"}%`} hint="readings with a photo of the register" />
          <Stat label="Bill date" value={x.bill_date} hint={x.cycle?.approved_at ? `posted ${dateTime(x.cycle.approved_at)}` : `cycle ${lower(x.cycle?.status)}`} />
        </div>
        <div className="kpi-grid">{KPI.map(([k, label, unit, up]) => {
          const v = x.kpi[k], t = x.targets[k];
          const ok = v === null || v === undefined ? null : up ? v >= t : v <= t;
          return <div key={k} className={`kpi ${ok === null ? "" : ok ? "ok" : "bad"}`}><span>{label}</span><b>{v ?? "–"}{v !== null && v !== undefined ? unit : ""}</b>
            <small>target {up ? "≥" : "≤"} {t}{unit}</small></div>;
        })}</div>
        <div className="grid g2" style={{ alignItems: "start", marginTop: 12 }}>
          <div className="card"><b>Rules firing this cycle</b>
            <div style={{ height: 260 }}><ResponsiveContainer><BarChart data={x.by_rule.slice(0, 12)} layout="vertical" margin={{ left: 40, right: 16 }}>
              <CartesianGrid horizontal={false} stroke="#eef1f5" /><XAxis type="number" allowDecimals={false} tickLine={false} axisLine={false} fontSize={11} />
              <YAxis type="category" dataKey="rule" width={110} tickFormatter={(v) => lower(v)} tickLine={false} axisLine={false} fontSize={11} />
              <Tooltip formatter={(v: any) => [n0(v), "readings"]} labelFormatter={(v) => lower(String(v))} /><Bar dataKey="n" fill="#0a8fa3" radius={[0, 4, 4, 0]} maxBarSize={18} /></BarChart></ResponsiveContainer></div>
            {x.precision.length > 0 && <table className="mini"><thead><tr><th className="l">Rule</th><th>Reviewed</th><th>Upheld</th><th>Precision</th></tr></thead>
              <tbody>{x.precision.map((p: any) => <tr key={p.rule}><td className="l">{lower(p.rule)}</td><td>{p.reviewed}</td><td>{p.upheld}</td><td className={p.precision < 60 ? "t-warn" : ""}>{p.precision}%</td></tr>)}</tbody></table>}
            <div className="small-note">Precision: flags upheld by a re-read or verification ÷ flags checked. A rule below 60 % flags too much — tune it in Admin → Billing settings.</div>
          </div>
          <div className="card" style={{ padding: 0 }}><div className="drill-bar"><b>Reader league table</b></div><table>
            <thead><tr><th className="l">Reader</th><th>Readings</th><th>Could not read</th><th>Per hour</th><th>Avg risk</th><th>Accuracy</th></tr></thead>
            <tbody>{x.readers.map((r: any) => <tr key={r.reader}><td className="l">{r.reader}</td><td>{n0(r.readings)}</td><td>{n0(r.failed)}</td><td>{r.per_hour}</td><td>{r.avg_score ?? "–"}</td>
              <td className={r.accuracy !== null && r.accuracy < 99 ? "t-warn" : ""}>{r.accuracy ?? "–"}%</td></tr>)}{!x.readers.length && <tr><td colSpan={6} className="muted">No field readings yet.</td></tr>}</tbody></table>
            {x.md_alerts.length > 0 && <div className="callout warn" style={{ margin: 10 }}><b>Managing director alert:</b> {x.md_alerts.length} level-3 reading(s) past their 48 h SLA.</div>}
          </div>
        </div>
      </>}
    </>
  );
}

// ------------------------------------------------------------------ MyApprovals
const TYPE: Record<string, string> = { READING: "Readings", BILL_RUN: "Bill runs", INVOICE_CANCEL: "Invoice cancellations", ADJUSTMENT: "Credit / debit notes", SETTING: "Policy changes" };

export function MyApprovals() {
  const notify = useNotify();
  const nav = useNavigate();
  const d = useApi<any>("/cis/my-approvals");
  const [type, setType] = useState("READING");
  const [sel, setSel] = useState<Set<number>>(new Set());
  const [busy, setBusy] = useState(false);
  const items = (d.data?.items ?? []).filter((i: any) => i.type === type);
  const ceiling = d.data?.bulk_ceiling ?? 35;
  const bulk = async (action: string) => {
    setBusy(true);
    try { const r = await post("/cis/readings/decide", { ids: [...sel], action, note: "MyApprovals bulk" }); notify({ tone: r.skipped.length ? "warning" : "success", title: `${r.decided} decided`, text: r.skipped.length ? `${r.skipped.length} skipped: ${r.skipped[0].reason}` : `batch ${r.batch}` }); setSel(new Set()); d.reload(); }
    catch (e: any) { notify({ tone: "error", title: "Not saved", text: e.message }); }
    setBusy(false);
  };
  const open = (it: any) => {
    if (it.type === "READING") nav(`/cis/readings?open=${it.ref}&period=${it.detail.period}`);
    else if (it.type === "BILL_RUN") nav(`/cis/billing?period=${it.ref}`);
    else if (it.type === "INVOICE_CANCEL") nav(`/cis/invoices?q=${it.ref}`);
    else if (it.type === "ADJUSTMENT") nav(`/cis/adjustments?open=${it.ref}`);
    else nav("/cis/settings?tab=pending");
  };
  return (
    <>
      <PageHeader title="My approvals" sub={<>Only what your level may decide, oldest SLA first. Your reading-approval level: <b>{d.data ? (d.data.level ? `L${d.data.level}` : "none") : "…"}</b>. Items past their SLA climb to the next level.</>} actions={<UserBox />} />
      <ErrorBox error={d.error} />
      {!d.data ? <Loading /> : <>
        <div className="pipeline">{Object.entries(TYPE).map(([k, l]) => <button key={k} className={type === k ? "on" : ""} onClick={() => { setType(k); setSel(new Set()); }}>{l}<b>{n0(d.data.counts[k] ?? 0)}</b></button>)}
          <button className={type === "JOBS" ? "on" : ""} onClick={() => setType("JOBS")}>My field jobs<b>{n0(d.data.jobs.length)}</b></button></div>
        {type === "READING" && <div className="toolbar"><span className="small-note">Bulk approval only for risk score ≤ {ceiling}; it is logged as one batch.</span><span className="spacer" />
          {sel.size > 0 && <><span className="muted">{sel.size} selected</span><button disabled={busy} onClick={() => bulk("ACCEPT")}>Approve as read</button>
            <button className="secondary" disabled={busy} onClick={() => bulk("ESTIMATE")}>Bill on estimate</button><button className="secondary" disabled={busy} onClick={() => bulk("REREAD")}>Send for re-read</button></>}</div>}
        {type === "JOBS" ? <JobsTable rows={d.data.jobs} reload={d.reload} /> :
          <div className="card" style={{ padding: 0 }}><div className="tbl-wrap"><table>
            <thead><tr>{type === "READING" && <th />}<th className="l">Item</th>{type === "READING" && <><th>Risk</th><th>m³ / average</th><th>Impact KES</th><th className="l">Why</th><th className="l">Reader</th></>}<th className="l">Decide by</th><th /></tr></thead>
            <tbody>{!items.length ? <tr><td colSpan={9} className="muted">Nothing waiting for you here.</td></tr> : items.map((it: any) => (
              <tr key={it.type + it.ref} className={it.escalated ? "row-warn" : ""}>
                {type === "READING" && <td><input type="checkbox" disabled={(it.score ?? 0) > ceiling} checked={sel.has(it.ref)} onChange={(e) => { const n = new Set(sel); e.target.checked ? n.add(it.ref) : n.delete(it.ref); setSel(n); }} /></td>}
                <td className="l"><b>{it.title}</b>{it.type === "READING" && <div className="small-note">{it.detail.zone} / {it.detail.route} · {it.detail.category} · {lower(it.detail.source)}</div>}
                  {it.type === "ADJUSTMENT" && <div className="small-note">{kes(it.detail.total)} · approval {it.detail.levels_done + 1} of {it.detail.levels_needed} · {it.detail.particulars}</div>}
                  {it.type === "INVOICE_CANCEL" && <div className="small-note">{kes(it.detail.amount)} · {it.detail.cancel_reason} · by {it.detail.cancel_requested_by}</div>}
                  {it.type === "BILL_RUN" && <div className="small-note">drafted by {it.detail.drafted_by} · controls {it.detail.controls_signed_by ? `signed by ${it.detail.controls_signed_by}` : "not signed"}</div>}
                  {it.type === "SETTING" && <div className="small-note">proposed by {it.detail.proposed_by} · {it.detail.note}</div>}</td>
                {type === "READING" && <><td><Risk score={it.score} level={it.level} due={it.due} /></td><td>{n0(it.detail.consumption)} / {n0(it.detail.expected)}</td><td>{n0(it.impact)}</td>
                  <td className="l small-note">{(it.detail.rule_hits ?? []).slice(0, 3).map((h: any) => lower(h.rule)).join(" · ")}</td><td className="l small-note">{it.detail.reader}</td></>}
                <td className={`l small-note ${it.due && new Date(it.due) < new Date() ? "t-bad" : ""}`}>{it.due ? slaLeft(it.due) : "–"}{it.escalated && <div>escalated</div>}</td>
                <td><button className="small" onClick={() => open(it)}>Open</button></td></tr>))}</tbody></table></div></div>}
      </>}
    </>
  );
}

// ------------------------------------------------------------------ re-reads and verifications
export function FieldJobs() {
  const [status, setStatus] = useState("OPEN");
  const [kind, setKind] = useState("");
  const [q, setQ] = useState("");
  const d = useApi<any>(`/cis/field-jobs?${qs({ status, kind, q })}`, [status, kind, q]);
  const [neu, setNeu] = useState<any>(null);
  const notify = useNotify();
  const c = d.data?.counts ?? {};
  return (
    <>
      <PageHeader title="Re-reads & verifications" sub="A re-read checks the number (always a different reader, within the billing window); a ground verification checks the meter and the premises. Both results go back through screening before anything is billed."
        actions={<><UserBox /><button onClick={() => setNeu({ kind: "REREAD", source: "SUPERVISOR" })}><Icon name="plus" size={15} /> New job</button></>} />
      <div className="grid g4" style={{ marginBottom: 12 }}>
        <Stat label="Re-reads open" value={n0(c.reread ?? 0)} onClick={() => { setKind("REREAD"); setStatus("OPEN"); }} />
        <Stat label="Verifications open" value={n0(c.verify ?? 0)} onClick={() => { setKind("VERIFY"); setStatus("OPEN"); }} />
        <Stat label="Unassigned" value={n0(c.unassigned ?? 0)} tone={c.unassigned ? "warn" : undefined} />
        <Stat label="Overdue" value={n0(c.overdue ?? 0)} tone={c.overdue ? "bad" : "ok"} hint="re-read 3 days · verification 5 days" />
      </div>
      <div className="toolbar">
        <div className="seg">{[["OPEN", "Open"], ["DONE", "Done"], ["CANCELLED", "Cancelled"], ["", "All"]].map(([k, l]) => <button key={k} className={status === k ? "on" : ""} onClick={() => setStatus(k)}>{l}</button>)}</div>
        <div className="seg">{[["", "Both"], ["REREAD", "Re-reads"], ["VERIFY", "Verifications"]].map(([k, l]) => <button key={k} className={kind === k ? "on" : ""} onClick={() => setKind(k)}>{l}</button>)}</div>
        <label className="f">Search<input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Account, name or ticket" /></label>
      </div>
      <ErrorBox error={d.error} />
      {!d.data ? <Loading /> : <JobsTable rows={d.data.rows} reload={d.reload} outcomes={d.data.outcomes} checklist={d.data.checklist} />}
      {neu && <Modal title="New re-read or verification" onClose={() => setNeu(null)}>
        <div className="grid g2">
          <label className="f">Kind<select value={neu.kind} onChange={(e) => setNeu({ ...neu, kind: e.target.value })}><option value="REREAD">Re-read</option><option value="VERIFY">Ground verification</option></select></label>
          <label className="f">Account<input value={neu.acc_no ?? ""} onChange={(e) => setNeu({ ...neu, acc_no: e.target.value })} /></label>
          <label className="f">Asked by<select value={neu.source} onChange={(e) => setNeu({ ...neu, source: e.target.value })}><option value="SUPERVISOR">Supervisor</option><option value="CUSTOMER">Customer (special reading, chargeable)</option></select></label>
          <label className="f">Assign to<input value={neu.assigned_to ?? ""} onChange={(e) => setNeu({ ...neu, assigned_to: e.target.value })} placeholder="username (optional)" /></label>
          {neu.source === "CUSTOMER" && <label className="f">Fee: tariff charge code<input value={neu.charge_code ?? ""} onChange={(e) => setNeu({ ...neu, charge_code: e.target.value.toUpperCase() })} placeholder="from Admin → Tariff charges" /></label>}
        </div>
        <label className="f">Reason<input value={neu.reason ?? ""} onChange={(e) => setNeu({ ...neu, reason: e.target.value })} /></label>
        <div className="modal-actions"><button className="ghost" onClick={() => setNeu(null)}>Cancel</button>
          <button disabled={!neu.acc_no} onClick={async () => { try { const r = await post("/cis/field-jobs", neu); notify({ tone: "success", title: `Job ${r.id} created`, text: r.invoice ? `Fee invoiced: ${r.invoice}` : undefined }); setNeu(null); d.reload(); } catch (e: any) { notify({ tone: "error", title: "Not created", text: e.message }); } }}>Create</button></div>
      </Modal>}
    </>
  );
}

function JobsTable({ rows, reload, outcomes, checklist }: { rows: any[]; reload: () => void; outcomes?: Record<string, string>; checklist?: string[] }) {
  const notify = useNotify();
  const [done, setDone] = useState<any>(null);
  const [opts, setOpts] = useState<any>({ outcomes, checklist });
  const [pick, setPick] = useState<{ job: any; user: string } | null>(null);
  const staff = useApi<any[]>("/cis/staff?module=field&action=view");   // active, unexpired field staff only
  const assign = async () => {
    if (!pick) return;
    try { await post(`/cis/field-jobs/${pick.job.id}/assign`, { assigned_to: pick.user || null }); notify({ tone: "success", title: pick.user ? `Assigned to ${pick.user}` : "Unassigned" }); setPick(null); reload(); }
    catch (e: any) { notify({ tone: "error", title: "Not assigned", text: e.message }); }
  };
  useEffect(() => { if (!outcomes) get("/cis/field-jobs?status=DONE").then((d) => setOpts({ outcomes: d.outcomes, checklist: d.checklist })).catch(() => {}); }, [outcomes]);
  return (
    <>
      <div className="card" style={{ padding: 0 }}><div className="tbl-wrap"><table>
        <thead><tr><th className="l">Job</th><th className="l">Account</th><th className="l">Why</th><th className="l">Original</th><th className="l">Assigned</th><th className="l">Due</th><th className="l">Outcome</th><th /></tr></thead>
        <tbody>{!rows.length ? <tr><td colSpan={8} className="muted">No jobs.</td></tr> : rows.map((j) => (
          <tr key={j.id} className={j.overdue ? "row-bad" : ""}><td className="l"><b>{j.kind === "REREAD" ? "Re-read" : "Verification"}</b> #{j.id}<div className="small-note">{lower(j.source)}{j.ticket_ref ? ` · ${j.ticket_ref}` : ""}</div></td>
            <td className="l"><Link to={`/cis/accounts/${j.acc_no}`} className="mono">{j.acc_no}</Link><div className="small-note">{j.name} · {j.zone}/{j.route}</div></td>
            <td className="l small-note">{j.reason}</td>
            <td className="l small-note">{j.orig_rdg ?? "–"}{j.orig_m3 !== null && j.orig_m3 !== undefined ? ` (${n0(j.orig_m3)} m³ vs ${n2(j.expected)})` : ""}<div>{j.original_reader ?? ""}</div></td>
            <td className="l">{j.assigned_to ?? <span className="t-warn">unassigned</span>}</td>
            <td className={`l small-note ${j.overdue ? "t-bad" : ""}`}>{j.status === "OPEN" ? slaLeft(j.due_at) : dateTime(j.done_at)}</td>
            <td className="l">{j.outcome ? <span className="badge">{lower(j.outcome)}</span> : "–"}{j.notes && <div className="small-note">{j.notes}</div>}</td>
            <td style={{ whiteSpace: "nowrap" }}>{j.status === "OPEN" && <>
              <button className="ghost small" onClick={() => setPick({ job: j, user: j.assigned_to ?? "" })}>Assign</button>
              <button className="small" onClick={() => setDone({ job: j, outcome: j.kind === "VERIFY" ? "" : undefined, checklist: {} })}>Record result</button></>}</td></tr>))}</tbody></table></div></div>
      {pick && <Modal title={`Assign ${pick.job.kind === "REREAD" ? "re-read" : "verification"} #${pick.job.id} · ${pick.job.acc_no}`} onClose={() => setPick(null)}>
        <ErrorBox error={staff.error} />
        {!staff.data ? <Loading /> : <>
          <label className="f">Assign to<select value={pick.user} onChange={(e) => setPick({ ...pick, user: e.target.value })} autoFocus>
            <option value="">– unassigned –</option>
            {staff.data.map((u) => { const orig = pick.job.kind === "REREAD" && (pick.job.original_reader ?? "").toLowerCase() === u.username.toLowerCase();
              return <option key={u.username} value={u.username} disabled={orig}>{u.full_name} ({u.username} · {u.profile}){u.zones?.length ? ` · ${u.zones.join(", ")}` : ""}{orig ? " — took the original reading" : ""}</option>; })}
            {pick.job.assigned_to && !staff.data.some((u) => u.username.toLowerCase() === pick.job.assigned_to.toLowerCase()) && <option value={pick.job.assigned_to} disabled>{pick.job.assigned_to} (no longer active)</option>}
          </select></label>
          <p className="small-note">Only active field staff are listed.{pick.job.kind === "REREAD" ? " A re-read must be done by someone other than the original reader." : ""}{pick.job.zone ? ` Account is in zone ${pick.job.zone}, route ${pick.job.route}.` : ""}</p>
        </>}
        <div className="modal-actions"><button className="ghost" onClick={() => setPick(null)}>Cancel</button>
          <button disabled={!staff.data || pick.user === (pick.job.assigned_to ?? "")} onClick={assign}>Assign</button></div>
      </Modal>}
      {done && <Modal title={`${done.job.kind === "REREAD" ? "Re-read" : "Verification"} result · ${done.job.acc_no}`} onClose={() => setDone(null)}>
        <p className="small-note">{done.job.kind === "REREAD" ? "Enter the reading blind (the original is not shown to the reader in the field)." : "Checklist and outcome; enter a reading if you read the meter."}</p>
        <div className="grid g2">
          <label className="f">Reading<input type="number" value={done.cur_rdg ?? ""} onChange={(e) => setDone({ ...done, cur_rdg: e.target.value })} /></label>
          {done.job.kind === "VERIFY" && <label className="f">Outcome<select value={done.outcome} onChange={(e) => setDone({ ...done, outcome: e.target.value })}><option value="">Choose…</option>
            {Object.entries(opts.outcomes ?? {}).map(([k, v]: any) => <option key={k} value={k}>{v}</option>)}</select></label>}
        </div>
        {done.job.kind === "VERIFY" && <div className="grid g3">{(opts.checklist ?? []).map((k: string) => <label key={k} className="f">{lower(k)}<input value={done.checklist[k] ?? ""} onChange={(e) => setDone({ ...done, checklist: { ...done.checklist, [k]: e.target.value } })} /></label>)}</div>}
        <label className="f">Notes<input value={done.notes ?? ""} onChange={(e) => setDone({ ...done, notes: e.target.value })} /></label>
        <div className="modal-actions"><button className="ghost" onClick={() => setDone(null)}>Cancel</button>
          <button onClick={async () => { try { const r = await post(`/cis/field-jobs/${done.job.id}/complete`, { cur_rdg: done.cur_rdg === "" ? undefined : done.cur_rdg, outcome: done.outcome || undefined, checklist: done.checklist, notes: done.notes });
            notify({ tone: "success", title: `Outcome: ${lower(r.outcome)}`, text: r.reading_id ? "The new reading was screened again." : undefined }); setDone(null); reload(); } catch (e: any) { notify({ tone: "error", title: "Not saved", text: e.message }); } }}>Save</button></div>
      </Modal>}
    </>
  );
}

// ------------------------------------------------------------------ invoice register (series, gap check)
export function InvoiceRegister() {
  const [series, setSeries] = useState("");
  const [q, setQ] = useState("");
  const d = useApi<any>(`/cis/invoice-register?${qs({ series, q })}`, [series, q]);
  return (
    <>
      <PageHeader title="Invoice register" sub="Every document by series — BILL, SW, INV, CN and DN — numbered only when posted, never reused, with the gap check (it should always be empty)." actions={<UserBox />} />
      <ErrorBox error={d.error} />
      {!d.data ? <Loading /> : <>
        <div className="card" style={{ padding: 0 }}><table><thead><tr><th className="l">Series</th><th className="l">Use</th><th className="l">Next number</th><th>Issued in this system</th><th className="l">Gap check</th></tr></thead>
          <tbody>{d.data.series.map((s: any) => <tr key={s.series} className={`clickable ${series === s.series ? "selected" : ""}`} onClick={() => setSeries(series === s.series ? "" : s.series)}>
            <td className="l"><b>{s.series}</b></td><td className="l small-note">{s.label}</td><td className="l mono">{s.prefix}{String(s.next).padStart(s.width, "0")}</td><td>{n0(s.issued_here)}</td>
            <td className="l">{s.gaps.length ? <span className="badge bad">{s.gaps.length} missing: {s.gaps.slice(0, 3).join(", ")}</span> : <span className="badge ok">no gaps</span>}</td></tr>)}</tbody></table></div>
        <div className="toolbar"><label className="f">Search<input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Number or account" /></label></div>
        <div className="card" style={{ padding: 0 }}><div className="tbl-wrap"><table><thead><tr><th className="l">Number</th><th className="l">Account</th><th className="l">Period</th><th className="l">Date</th><th>Amount</th><th className="l">Status</th><th className="l">By</th></tr></thead>
          <tbody>{d.data.rows.map((r: any) => <tr key={r.no}><td className="l mono">{r.no}</td><td className="l mono">{r.acc_no ?? "–"}</td><td className="l">{r.period ? month(r.period) : "–"}</td><td className="l">{r.dt ?? "–"}</td>
            <td>{n0(r.amount)}</td><td className="l small-note">{lower(r.status)}</td><td className="l small-note">{r.created_by}</td></tr>)}</tbody></table></div></div>
      </>}
    </>
  );
}

// ------------------------------------------------------------------ estimated billing
const POLICY: Record<string, string> = { AVERAGE: "Average of the last actual readings", CATEGORY_DEFAULT: "Category default (no history)", NEW_PRORATED: "New connection, pro-rated",
  TRUE_UP: "Actual after estimates: estimated volume taken off", TRUE_UP_CREDIT: "Actual after estimates: over-billed, credit note raised", "PER_HOUSE / METERED SOURCE": "Sewer only: per house or metered source" };

export function EstimatedBilling({ period }: { period: string }) {
  const [policy, setPolicy] = useState("");
  const [q, setQ] = useState("");
  const d = useApi<any>(period ? `/cis/billing/${period}/estimated?${qs({ policy, q })}` : null, [period, policy, q]);
  return !d.data ? <Loading /> : (
    <>
      <p className="small-note">Every bill not based on an actual reading follows a named policy, is printed with an "E" and the policy, and is corrected automatically by the next actual reading. Check for absurd results (a demolished house still billed) before approving.</p>
      <div className="chips" style={{ marginBottom: 10 }}><button className={`chip ${!policy ? "on" : ""}`} onClick={() => setPolicy("")}>All</button>
        {d.data.by_policy.map((p: any) => <button key={p.policy} className={`chip ${policy === p.policy ? "on" : ""}`} onClick={() => setPolicy(policy === p.policy ? "" : p.policy)} title={POLICY[p.policy] ?? p.policy}>
          {lower(p.policy)} <b>{n0(p.n)}</b> · {n0(p.m3)} m³ · {kes(p.kes)}</button>)}</div>
      <div className="toolbar"><label className="f">Search<input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Account or name" /></label></div>
      <div className="card" style={{ padding: 0 }}><div className="tbl-wrap"><table><thead><tr><th className="l">Account</th><th className="l">Category</th><th className="l">Policy</th><th className="l">Why</th><th>m³</th><th>True-up m³</th><th>Total KES</th></tr></thead>
        <tbody>{d.data.rows.slice(0, 500).map((r: any) => <tr key={r.acc_no}><td className="l"><Link className="mono" to={`/cis/accounts/${r.acc_no}`}>{r.acc_no}</Link><div className="small-note">{r.name}</div></td>
          <td className="l small-note">{r.category}</td><td className="l small-note" title={POLICY[r.policy] ?? ""}>{lower(r.policy ?? r.basis)}</td><td className="l small-note">{lower(r.reason ?? r.basis)}</td>
          <td>{n2(r.m3)}</td><td>{r.trueup_m3 ? n2(r.trueup_m3) : ""}</td><td><b>{n0(r.total)}</b></td></tr>)}</tbody></table></div></div>
    </>
  );
}
