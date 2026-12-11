import { Fragment, useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { get, post, put, qs } from "../api";
import { useAuth } from "../auth";
import { ErrorBox, Loading, PageHeader, useApi } from "../components/ui";
import { n0 } from "../format";
import { Icon } from "../icons";
import { useNotify } from "../notify";
import { Modal, UserBox } from "../cis/common";
import { Att, DocPicker } from "../cis/pickers";
import { ago, fmtMins, has, lower, Prio, SlaChip, STATUS_LABEL, TicketStatus, useCrmOptions, when } from "./common";

const VIEWS: [string, string][] = [["mine", "My tickets"], ["team", "My team"], ["unassigned", "Unassigned"], ["at_risk", "At risk"], ["breached", "Overdue"],
  ["awaiting", "Waiting"], ["escalated", "Escalated"], ["open", "All open"], ["resolved", "Resolved"], ["closed", "Closed"]];

export default function Tickets() {
  const [sp, setSp] = useSearchParams();
  const o = useCrmOptions();
  const [view, setView] = useState(sp.get("view") ?? "open");
  const [q, setQ] = useState(sp.get("q") ?? "");
  const [dept, setDept] = useState(sp.get("dept") ?? "");
  const [priority, setPriority] = useState("");
  const [category, setCategory] = useState("");
  const [channel, setChannel] = useState("");
  const d = useApi<any>(`/crm/tickets?${qs({ view, q, dept, priority, category, channel })}`, [view, q, dept, priority, category, channel]);
  const ref = sp.get("ref");
  const neu = sp.get("new") !== null;
  const setParam = (k: string, v: string | null) => { const n = new URLSearchParams(sp); if (v === null) n.delete(k); else n.set(k, v); setSp(n, { replace: true }); };
  const c = d.data?.counts ?? {};
  useEffect(() => { const t = setInterval(() => d.reload(), 60000); return () => clearInterval(t); }, [d.reload]);
  return (
    <>
      <PageHeader title="Tickets" sub="Complaints, enquiries and service requests from every channel — walk-in, call, field, portal, app, USSD, WhatsApp, SMS, email and letters — each with its service-charter clock, routing to the right team, tasks and a full trail."
        actions={<UserBox />} />
      <div className="pipeline">{VIEWS.map(([k, l]) => <button key={k} className={view === k ? "on" : ""} onClick={() => setView(k)}>
        {l}{c[k] !== undefined && <b className={k === "breached" && c[k] ? "t-bad" : k === "at_risk" && c[k] ? "t-warn" : ""}>{n0(c[k])}</b>}</button>)}
        <button className={view === "all" ? "on" : ""} onClick={() => setView("all")}>Everything</button></div>
      <div className="toolbar">
        <label className="f">Search<input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Ticket, account, name, phone or words" style={{ minWidth: 280 }} /></label>
        <label className="f">Team<select value={dept} onChange={(e) => setDept(e.target.value)}><option value="">All</option>{(o?.departments ?? []).map((x: any) => <option key={x.code} value={x.code}>{x.name}</option>)}</select></label>
        <label className="f">Type<select value={category} onChange={(e) => setCategory(e.target.value)}><option value="">All</option>{(o?.categories ?? []).map((p: any) =>
          <optgroup key={p.code} label={p.name}><option value={p.code}>All {p.name.toLowerCase()}</option>{p.subs.map((s: any) => <option key={s.code} value={s.code}>{s.name}</option>)}</optgroup>)}</select></label>
        <label className="f">Priority<select value={priority} onChange={(e) => setPriority(e.target.value)}><option value="">All</option>{["P1", "P2", "P3", "P4"].map((p) => <option key={p}>{p}</option>)}</select></label>
        <label className="f">Channel<select value={channel} onChange={(e) => setChannel(e.target.value)}><option value="">All</option>{Object.entries(o?.lists?.channels ?? {}).map(([k, v]: any) => <option key={k} value={k}>{v}</option>)}</select></label>
        <span className="spacer" />
        {has(o, "crm_tickets", "add") && <button onClick={() => setParam("new", "")}><Icon name="plus" size={15} /> Raise ticket</button>}
      </div>
      <ErrorBox error={d.error} />
      <div className="card" style={{ padding: 0 }}><div className="tbl-wrap"><table className="crm-table">
        <thead><tr><th className="l">Ticket</th><th className="l">Received</th><th className="l">Customer</th><th className="l">What</th><th className="l">Priority</th>
          <th className="l">Status</th><th className="l">Team · officer</th><th className="l">Time left</th></tr></thead>
        <tbody>{!d.data ? <tr><td colSpan={8}><Loading /></td></tr> : !d.data.rows.length ? <tr><td colSpan={8} className="muted">Nothing here.</td></tr> : d.data.rows.map((t: any) => (
          <tr key={t.ref} className={`clickable ${t.breached && !["RESOLVED", "CLOSED", "CANCELLED"].includes(t.status) ? "row-bad" : ""}`} onClick={() => setParam("ref", t.ref)}>
            <td className="l mono"><b>{t.ref}</b><div className="tags">{t.escalation_level > 0 && <span className="badge bad" title="Escalation level">L{t.escalation_level}</span>}
              {t.outage_id && <span className="badge info">outage</span>}{t.reopened_count > 0 && <span className="badge warn">reopened</span>}</div></td>
            <td className="l small-note">{when(t.created_at)}<div>{lower(o?.lists?.channels?.[t.channel] ?? t.channel)}</div></td>
            <td className="l"><b>{t.contact_name ?? t.contact_phone ?? "–"}</b><div className="small-note mono">{t.acc_no ?? t.contact_phone ?? ""}{t.zone ? ` · ${t.zone}` : ""}</div></td>
            <td className="l"><div>{t.sub_name}</div><div className="small-note ellipsis" style={{ maxWidth: 320 }} title={t.short_message}>{t.short_message}</div></td>
            <td className="l"><Prio p={t.priority} /></td>
            <td className="l"><TicketStatus s={t.status} />{t.pending_reason && <div className="small-note">{lower(t.pending_reason)}</div>}</td>
            <td className="l small-note">{t.dept ?? "–"}<div><b>{t.assigned_to ?? <span className="t-warn">unassigned</span>}</b></div></td>
            <td className="l"><SlaChip t={t} /></td>
          </tr>))}</tbody></table></div></div>
      {neu && o && !o.error && <NewTicket o={o} acc={sp.get("acc") ?? ""} onClose={() => setParam("new", null)} onDone={(r) => { d.reload(); const n = new URLSearchParams(sp); n.delete("new"); if (r) n.set("ref", r); setSp(n, { replace: true }); }} />}
      {ref && o && !o.error && <TicketView refNo={ref} o={o} onClose={() => setParam("ref", null)} onChange={d.reload} />}
    </>
  );
}

// ------------------------------------------------------------------ raise a ticket
export function NewTicket({ o, acc: acc0, onClose, onDone }: { o: any; acc?: string; onClose: () => void; onDone: (ref?: string) => void }) {
  const notify = useNotify();
  const [q, setQ] = useState(acc0 ?? "");
  const [hits, setHits] = useState<any[] | null>(null);
  const [acc, setAcc] = useState<string>(acc0 ?? "");
  const [panel, setPanel] = useState<any>(null);
  const [noAcc, setNoAcc] = useState(false);
  const [parent, setParent] = useState("");
  const [f, setF] = useState<any>({ channel: "WALK_IN", subcategory: "", priority: "", short_message: "", detailed_message: "", contact_name: "", contact_phone: "",
    landmark: "", fields: {}, language: "en", resolve_now: false, resolution_public: "" });
  const [files, setFiles] = useState<Att[]>([]);
  const [err, setErr] = useState("");
  const [dup, setDup] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const up = (k: string, v: any) => setF((x: any) => ({ ...x, [k]: v }));
  useEffect(() => {
    if (q.trim().length < 2 || q === acc) { setHits(null); return; }
    const t = setTimeout(() => get<any[]>(`/crm/accounts/search?q=${encodeURIComponent(q)}`).then(setHits).catch(() => setHits([])), 300);
    return () => clearTimeout(t);
  }, [q, acc]);
  useEffect(() => { if (acc) get(`/crm/accounts/${acc}/panel`).then(setPanel).catch((e) => setErr(e.message)); else setPanel(null); }, [acc]);
  const cats = o.categories as any[];
  const p = cats.find((c) => c.code === parent);
  const sub = p?.subs.find((s: any) => s.code === f.subcategory);
  const pick = (a: any) => { setAcc(a.acc_no); setQ(a.acc_no); setHits(null); };
  const submit = async (force = false) => {
    setErr(""); setBusy(true);
    try {
      const r = await post("/crm/tickets", { ...f, acc_no: noAcc ? null : acc || null, priority: f.priority || undefined, attachments: files.map((x) => ({ doc_type: x.kind, data: x.data, name: x.name })), force });
      notify({ tone: r.restricted ? "info" : "success", title: `${r.ref} recorded`, text: r.restricted ? r.message : r.assigned_to ? `Assigned to ${r.assigned_to} (${r.dept})` : r.dept ? `In the ${r.dept} queue` : undefined });
      if (r.docs_missing?.length) notify({ tone: "warning", title: "Documents still needed", text: r.docs_missing.map(lower).join(", ") });
      onDone(r.restricted ? undefined : r.ref);
    } catch (e: any) {
      if (e.status === 409 && e.detail?.duplicate) setDup(e.detail.duplicate);
      setErr(e.message);
    }
    setBusy(false);
  };
  const a = panel?.account;
  return (
    <Modal title="Raise a ticket" onClose={onClose} wide>
      <div className="grid g2" style={{ alignItems: "start" }}>
        <div>
          <div className="crm-sec">Customer</div>
          {!noAcc && <label className="f">Account, meter, phone, ID or name<input autoFocus value={q} onChange={(e) => { setQ(e.target.value); if (acc && e.target.value !== acc) setAcc(""); }} placeholder="e.g. 10109959 or 0712…" /></label>}
          {hits && <div className="pick-list">{!hits.length ? <div className="muted small-note">No account found.</div> : hits.map((h) =>
            <button type="button" key={h.acc_no} className="pick" onClick={() => pick(h)}><b className="mono">{h.acc_no}</b> {h.name}<span className="small-note"> · {h.mobile ?? ""} · {h.zone ?? ""} · {h.status_label}</span></button>)}</div>}
          <label className="check"><input type="checkbox" checked={noAcc} onChange={(e) => { setNoAcc(e.target.checked); if (e.target.checked) { setAcc(""); setQ(""); } }} /> No account (a passer-by, a prospective customer, a public report)</label>
          {(noAcc || (a && !a.mobile)) && <div className="grid g2">
            <label className="f">Name<input value={f.contact_name} onChange={(e) => up("contact_name", e.target.value)} /></label>
            <label className="f">Phone<input value={f.contact_phone} onChange={(e) => up("contact_phone", e.target.value)} placeholder="07…" /></label></div>}
          <div className="crm-sec">What is it about?</div>
          <div className="crm-cats">{cats.map((c) => <button type="button" key={c.code} className={`cat ${parent === c.code ? "on" : ""}`} onClick={() => { setParent(c.code); up("subcategory", ""); }}>{c.name}</button>)}</div>
          {p && <label className="f">Issue<select value={f.subcategory} onChange={(e) => { up("subcategory", e.target.value); up("fields", {}); }}><option value="">Choose…</option>
            {p.subs.map((s: any) => <option key={s.code} value={s.code}>{s.name}</option>)}</select></label>}
          {sub && <div className="small-note" style={{ margin: "4px 0 8px" }}>Goes to <b>{o.departments.find((x: any) => x.code === sub.default_dept)?.name ?? sub.default_dept}</b> ·
            default {sub.default_priority} · {sub.sla_code === "CHANNEL" ? "12 h when reported by phone or in person, 3 days in writing" : `target ${fmtMins(o.policies.find((x: any) => x.code === sub.sla_code)?.resolution_mins)}`}
            {sub.restricted && <> · <b className="t-bad">restricted (staff conduct)</b></>}</div>}
          {(sub?.fields ?? []).map((fl: any) => <label key={fl.key} className="f">{fl.label}{fl.required ? " *" : ""}
            {fl.type === "select" ? <select value={f.fields[fl.key] ?? ""} onChange={(e) => up("fields", { ...f.fields, [fl.key]: e.target.value })}><option value="" />{(fl.options ?? []).map((x: string) => <option key={x}>{x}</option>)}</select>
              : <input type={fl.type === "number" ? "number" : fl.type === "date" ? "date" : "text"} value={f.fields[fl.key] ?? ""} onChange={(e) => up("fields", { ...f.fields, [fl.key]: e.target.value })} />}</label>)}
          <label className="f">In one sentence *<input value={f.short_message} onChange={(e) => up("short_message", e.target.value)} maxLength={300} placeholder="What the customer says, in their words" /></label>
          <label className="f">More detail<textarea rows={3} value={f.detailed_message} onChange={(e) => up("detailed_message", e.target.value)} /></label>
          <div className="grid g3">
            <label className="f">Channel<select value={f.channel} onChange={(e) => up("channel", e.target.value)}>{Object.entries(o.lists.channels).map(([k, v]: any) => <option key={k} value={k}>{v}</option>)}</select></label>
            <label className="f">Priority<select value={f.priority} onChange={(e) => up("priority", e.target.value)}><option value="">Default{sub ? ` (${sub.default_priority})` : ""}</option>{Object.entries(o.lists.priorities).map(([k, v]: any) => <option key={k} value={k}>{v}</option>)}</select></label>
            <label className="f">Messages in<select value={f.language} onChange={(e) => up("language", e.target.value)}><option value="en">English</option><option value="sw">Kiswahili</option></select></label>
          </div>
          <label className="f">Where exactly (landmark)<input value={f.landmark} onChange={(e) => up("landmark", e.target.value)} placeholder={a?.landmark ?? "e.g. opposite the market gate"} /></label>
          <div className="crm-sec">Files (up to {o.general.attachment_slots} from the customer)</div>
          <DocPicker kinds={o.lists.doc_types} value={files} onChange={setFiles} required={sub?.required_docs ?? []} />
          <label className="check" style={{ marginTop: 10 }}><input type="checkbox" checked={f.resolve_now} onChange={(e) => up("resolve_now", e.target.checked)} /> Resolved on this contact (first-contact resolution)</label>
          {f.resolve_now && <label className="f">What the customer was told<textarea rows={2} value={f.resolution_public} onChange={(e) => up("resolution_public", e.target.value)} /></label>}
        </div>
        <div>
          <div className="crm-sec">Account (from Billing, read-only)</div>
          {!a ? <div className="muted small-note">{noAcc ? "No account." : "Choose the account to see its balance, readings, bills and payments."}</div> : <AccountPanel p={panel} />}
        </div>
      </div>
      {err && <div className="err" style={{ marginTop: 10 }}>{err}{dup && <> · <Link to={`/crm/tickets?ref=${dup}`} onClick={onClose}>open {dup}</Link></>}</div>}
      <div className="modal-actions">
        {dup && <button className="ghost" disabled={busy} onClick={() => submit(true)}>It is a new problem: record anyway</button>}
        <button className="ghost" onClick={onClose}>Cancel</button>
        <button disabled={busy || !f.subcategory || !f.short_message.trim() || (!acc && !noAcc)} onClick={() => submit(false)}>{busy ? "Saving…" : "Record ticket"}</button>
      </div>
    </Modal>
  );
}

export function AccountPanel({ p }: { p: any }) {
  const a = p.account;
  return (
    <div className="acc-panel">
      <div className="acc-head"><div><b>{a.name}</b><div className="small-note mono">{a.acc_no}{a.legacy_acc ? ` · old ${a.legacy_acc}` : ""} · {a.mobile ?? "no phone"}</div></div>
        <span className={`badge ${a.status_group === "ACTIVE" ? "ok" : a.status_group === "DISCONNECTED" ? "bad" : "warn"}`}>{a.status_label ?? a.status}</span></div>
      <dl className="kv small">
        <dt>Balance</dt><dd className={p.balance > 0 ? "t-bad" : ""}>KES {n0(p.balance)}</dd>
        <dt>Service</dt><dd>{lower(a.service)} · {lower(a.category)}</dd>
        <dt>Zone · route</dt><dd>{a.zone ?? "–"} · {a.route ?? "–"}</dd>
        <dt>Meter</dt><dd className="mono">{a.meter_no ?? "–"}{a.meter_size ? ` (${a.meter_size}")` : ""}</dd>
        <dt>Last reading</dt><dd>{p.last_reading ? `${n0(p.last_reading.reading)} on ${String(p.last_reading.rdg_date ?? p.last_reading.period).slice(0, 10)} · ${n0(p.last_reading.consumption)} m³ · ${lower(p.last_reading.method)}` : "–"}</dd>
        {p.last_status_change && <><dt>Last status change</dt><dd>{lower(p.last_status_change.old)} → {lower(p.last_status_change.new)} · {String(p.last_status_change.at).slice(0, 10)}{p.last_status_change.reason ? ` · ${p.last_status_change.reason}` : ""}</dd></>}
        {p.plan && <><dt>Payment plan</dt><dd>{p.plan.plan_no}: {p.plan.installments} × KES {n0(p.plan.installment)}</dd></>}
        {p.collection?.case && p.collection.case.status === "OPEN" && <><dt>Collections</dt><dd>{lower(p.collection.case.stage)} · KES {n0(p.collection.case.overdue)} overdue · {p.collection.case.dpd} days
          {p.collection.case.holds?.length ? ` · on hold (${p.collection.case.holds.map((h: any) => lower(h.kind)).join(", ")})` : ""}</dd></>}
        {p.collection?.order && ["NOTICE", "ORDERED", "DISCONNECTED", "RECONNECT"].includes(p.collection.order.status) && <><dt>Disconnection</dt><dd>
          {p.collection.order.order_no}: {lower(p.collection.order.status)}
          {p.collection.order.status === "NOTICE" ? ` · notice ends ${p.collection.order.notice_due}` : ""}
          {p.collection.order.status === "RECONNECT" && p.collection.order.reconnect_due ? ` · restore by ${String(p.collection.order.reconnect_due).slice(0, 16).replace("T", " ")}` : ""}
          {p.collection.order.on_hold ? ` · held: ${p.collection.order.on_hold}` : ""}</dd></>}
      </dl>
      {p.bills?.length > 0 && <table className="mini"><thead><tr><th className="l">Bill</th><th>m³</th><th>KES</th></tr></thead>
        <tbody>{p.bills.map((b: any) => <tr key={b.period + (b.invoice_no ?? "")}><td className="l">{String(b.period).slice(0, 7)}</td><td>{b.consumption ?? "–"}</td><td>{n0(b.amount)}</td></tr>)}</tbody></table>}
      {p.payments?.length > 0 && <table className="mini"><thead><tr><th className="l">Paid</th><th className="l">Ref</th><th>KES</th></tr></thead>
        <tbody>{p.payments.map((x: any) => <tr key={x.receipt_no}><td className="l">{String(x.paid_at).slice(0, 10)}</td><td className="l mono">{x.reference ?? x.receipt_no}</td><td>{n0(x.amount)}</td></tr>)}</tbody></table>}
      {p.tickets?.length > 0 && <><div className="crm-sec">Tickets on this account</div>
        <ul className="trail">{p.tickets.slice(0, 6).map((t: any) => <li key={t.ref}><Link to={`/crm/tickets?ref=${t.ref}`}>{t.ref}</Link> · {t.sub_name} · <TicketStatus s={t.status} /> <span className="small-note">{ago(t.created_at)}</span></li>)}</ul></>}
      <div className="small-note" style={{ marginTop: 6 }}><Link to={`/cis/accounts/${a.acc_no}`}>Open the account in Billing →</Link></div>
    </div>
  );
}

// ------------------------------------------------------------------ one ticket
export function TicketView({ refNo, o, onClose, onChange }: { refNo: string; o: any; onClose: () => void; onChange?: () => void }) {
  const { me } = useAuth();
  const notify = useNotify();
  const d = useApi<any>(`/crm/tickets/${refNo}`, [refNo]);
  const [act, setAct] = useState<string | null>(null);
  const [note, setNote] = useState("");
  const [pub, setPub] = useState(false);
  const [busy, setBusy] = useState(false);
  const run = async (fn: () => Promise<any>, ok?: string) => {
    setBusy(true);
    try { const r = await fn(); if (r?.ref) d.setData(r); else d.reload(); if (ok) notify({ tone: "success", title: ok }); setAct(null); onChange?.(); }
    catch (e: any) { notify({ tone: "error", title: "Not done", text: e.message }); }
    setBusy(false);
  };
  const t = d.data;
  const timeline = useMemo(() => !t ? [] : [
    ...t.history.map((h: any) => ({ at: h.at, kind: "status", who: h.by_user, text: h.from_status === h.to_status ? h.reason : `${STATUS_LABEL[h.to_status] ?? h.to_status}${h.reason ? ` — ${h.reason}` : ""}` })),
    ...t.comments.map((c: any) => ({ at: c.at, kind: c.visibility === "PUBLIC" ? (c.author_type === "CUSTOMER" ? "customer" : "public") : "note", who: c.author, text: c.body })),
  ].sort((a, b) => String(a.at).localeCompare(String(b.at))), [t]);
  if (!t) return <Modal title={refNo} onClose={onClose} wide>{d.error ? <ErrorBox error={d.error} /> : <Loading />}</Modal>;
  const open = !["RESOLVED", "CLOSED", "CANCELLED"].includes(t.status);
  const work = t.can_work;
  const sup = has(o, "crm_supervise", "edit");
  const tpl: any[] = t.stage_template ?? [];
  return (
    <Modal wide onClose={onClose} title={<span>{t.ref} <TicketStatus s={t.status} /> <Prio p={t.priority} /> <SlaChip t={t} />{t.restricted && <span className="badge bad" style={{ marginLeft: 6 }}>restricted</span>}</span>}>
      <div className="ticket-grid">
        <div>
          <div className="ticket-sum">
            <div className="small-note">{t.cat_name} › <b>{t.sub_name}</b> · {o.lists.channels[t.channel] ?? t.channel} · {when(t.created_at)} by {t.created_by}</div>
            <div className="ticket-title">{t.short_message}</div>
            {t.detailed_message && <p className="pre">{t.detailed_message}</p>}
            {Object.keys(t.fields ?? {}).length > 0 && <dl className="kv small">{Object.entries(t.fields).map(([k, v]: any) => <Fragment key={k}><dt>{lower(k)}</dt><dd>{String(v)}</dd></Fragment>)}</dl>}
          </div>
          {tpl.length > 0 && <div className="stage-bar">{tpl.map((s: any, i: number) => {
            const idx = tpl.findIndex((x: any) => x.key === t.stage);
            const log = t.stages.filter((x: any) => x.stage === s.key).slice(-1)[0];
            return <button key={s.key} disabled={!open || !work || busy || i <= idx} className={`${i < idx ? "done" : i === idx ? "on" : ""} ${log?.breached ? "late" : ""}`}
              title={`${s.name}: limit ${fmtMins(s.limit)}${log ? ` · entered ${when(log.entered_at)}` : ""}`} onClick={() => run(() => post(`/crm/tickets/${t.ref}/stage`, { stage: s.key }), `Stage: ${s.name}`)}>
              <span>{i + 1}</span>{s.name}</button>;
          })}</div>}
          {t.outage && <div className="callout" style={{ margin: "10px 0" }}>Part of outage <b>{t.outage.ref}</b>: {t.outage.cause ?? ""}{t.outage.eta ? ` · restoration expected ${when(t.outage.eta)}` : ""} · {lower(t.outage.status)}</div>}
          {t.resolution_public && <div className="callout ok" style={{ margin: "10px 0" }}><b>{lower(t.resolution_code)}:</b> {t.resolution_public}{t.csat_score && <> · customer rated <b>{t.csat_score}/5</b>{t.csat_comment ? ` “${t.csat_comment}”` : ""}</>}</div>}

          {open && work && <div className="ticket-actions">
            {t.status === "NEW" && <button disabled={busy} onClick={() => setAct("validate")}>Validate</button>}
            {(t.status === "ASSIGNED") && <button disabled={busy} onClick={() => run(() => post(`/crm/tickets/${t.ref}/status`, { to: "IN_PROGRESS" }), "Work started")}>Start work</button>}
            {!t.assigned_to && <button disabled={busy} onClick={() => run(() => post(`/crm/tickets/${t.ref}/assign`, { assigned_to: me?.username }), "Assigned to you")}>Take it</button>}
            <button className="ghost" disabled={busy} onClick={() => setAct("assign")}>{t.assigned_to ? "Reassign" : "Assign"}</button>
            {["ASSIGNED", "IN_PROGRESS"].includes(t.status) && <button className="ghost" disabled={busy} onClick={() => setAct("wait")}>Wait for…</button>}
            {t.status.startsWith("AWAITING") && <button disabled={busy} onClick={() => run(() => post(`/crm/tickets/${t.ref}/status`, { to: "IN_PROGRESS" }), "Clock running again")}>Resume</button>}
            <button className="ghost" disabled={busy} onClick={() => setAct("task")}>Add task</button>
            {t.acc_no && has(o, "adjustments", "add") && <button className="ghost" disabled={busy} onClick={() => setAct("adjust")}>Bill adjustment</button>}
            {t.service_kind && t.acc_no && <Link className="btn ghost" to={`/cis/requests?new=${t.service_kind === "OWNERSHIP" ? "DETAILS_UPDATE" : t.service_kind}&acc=${t.acc_no}&ticket=${t.ref}`}>Raise {lower(t.service_kind)} in Billing</Link>}
            {sup && has(o, "crm_supervise", "approve") && <button className="ghost" disabled={busy} onClick={() => setAct("extend")}>Extend time</button>}
            <button className="ghost" disabled={busy} onClick={() => setAct("merge")}>Merge / link</button>
            <span className="spacer" />
            {(sup || t.status === "NEW" || t.status === "VALIDATED") && <button className="ghost danger" disabled={busy} onClick={() => setAct("cancel")}>Cancel</button>}
            {t.next.includes("RESOLVED") && <button className="ok" disabled={busy} onClick={() => setAct("resolve")}><Icon name="check" size={15} /> Resolve</button>}
          </div>}
          {!open && t.status !== "CANCELLED" && <div className="ticket-actions">
            {t.can_reopen && <button className="ghost" disabled={busy} onClick={() => setAct("reopen")}>Reopen</button>}
            {t.status === "RESOLVED" && work && <button className="ghost" disabled={busy} onClick={() => run(() => post(`/crm/tickets/${t.ref}/status`, { to: "CLOSED" }), "Closed")}>Close now</button>}
          </div>}

          <ActionForm act={act} t={t} o={o} busy={busy} run={run} close={() => setAct(null)} />

          {t.tasks.length > 0 && <><div className="crm-sec">Tasks</div>{t.tasks.map((k: any) => <TaskRow key={k.id} k={k} o={o} canWork={work && open} onDone={d.reload} />)}</>}

          <div className="crm-sec">Timeline</div>
          <ul className="timeline">{timeline.map((x, i) => <li key={i} className={x.kind}><span className="small-note">{when(x.at)} · {x.who ?? "system"}{x.kind === "public" ? " · to the customer" : x.kind === "customer" ? " · from the customer" : ""}</span><div>{x.text}</div></li>)}</ul>
          {t.status !== "CANCELLED" && <div className="comment-box">
            <textarea rows={2} value={note} onChange={(e) => setNote(e.target.value)} placeholder={pub ? "Message to the customer (sent by SMS and shown on the portal)" : "Internal note (staff only)"} />
            <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
              <div className="seg"><button className={!pub ? "on" : ""} onClick={() => setPub(false)}>Internal note</button><button className={pub ? "on" : ""} onClick={() => setPub(true)}>To the customer</button></div>
              <span className="spacer" /><button disabled={busy || !note.trim()} onClick={() => run(() => post(`/crm/tickets/${t.ref}/comments`, { body: note, visibility: pub ? "PUBLIC" : "INTERNAL" }).then(() => setNote("")), pub ? "Sent to the customer" : "Note added")}>Add</button></div></div>}
        </div>
        <aside>
          <dl className="kv small">
            <dt>Team</dt><dd>{o.departments.find((x: any) => x.code === t.dept)?.name ?? t.dept ?? "–"}</dd>
            <dt>Officer</dt><dd>{t.assigned_to ?? <span className="t-warn">unassigned</span>}</dd>
            <dt>Target</dt><dd>{t.sla_code} · {fmtMins(t.resolution_mins)} {t.clock === "BUSINESS" ? "office hours" : t.clock === "H24" ? "round the clock" : "calendar"}</dd>
            <dt>Due</dt><dd>{when(t.resolution_due)}{t.extended_count > 0 && <span className="small-note"> (extended {t.extended_count}×)</span>}</dd>
            <dt>First reply due</dt><dd>{when(t.first_response_due)}{t.first_response_at && <span className="small-note"> · replied {when(t.first_response_at)}</span>}</dd>
            {Number(t.paused_mins) > 0 && <><dt>Paused</dt><dd>{fmtMins(Math.round(t.paused_mins))}</dd></>}
            <dt>Escalation</dt><dd>{t.escalation_level ? `level ${t.escalation_level}` : "none"}</dd>
            <dt>Contact</dt><dd>{t.contact_name ?? "–"}<div className="mono small-note">{t.contact_phone ?? ""} · {t.language === "sw" ? "Kiswahili" : "English"}</div></dd>
            {t.landmark && <><dt>Where</dt><dd>{t.landmark}</dd></>}
            {t.billing_refs?.length > 0 && <><dt>In Billing</dt><dd>{t.billing_refs.map((r: string) => <div key={r} className="mono">{r.startsWith("ADJ") ? <Link to={`/cis/adjustments?acc=${t.acc_no}`}>{r}</Link> : <Link to={`/cis/requests?q=${r}`}>{r}</Link>}
              {t.adjustments.find((x: any) => x.adj_no === r) && <span className="small-note"> · {lower(t.adjustments.find((x: any) => x.adj_no === r).status)}{t.adjustments.find((x: any) => x.adj_no === r).doc_no ? ` ${t.adjustments.find((x: any) => x.adj_no === r).doc_no}` : ""}</span>}</div>)}</dd></>}
            {t.links.length > 0 && <><dt>Linked</dt><dd>{t.links.map((l: any) => <div key={l.ref}><Link to={`/crm/tickets?ref=${l.ref}`}>{l.ref}</Link> <TicketStatus s={l.status} /></div>)}</dd></>}
          </dl>
          <div className="crm-sec">Files</div>
          <ul className="trail">{t.attachments.map((x: any) => <li key={x.id}><a href={`/api/crm/documents/${x.document_id}`} target="_blank" rel="noreferrer">{lower(x.doc_type)}</a> · {x.filename}</li>)}{!t.attachments.length && <li className="muted">none</li>}</ul>
          {t.status !== "CANCELLED" && <AddFiles o={o} onAdd={(files) => run(() => post(`/crm/tickets/${t.ref}/attachments`, { files }), "File added")} />}
          {t.reading_evidence && <><div className="crm-sec">Reading in question</div>
            <div className="acc-panel">{t.reading_evidence.photo ? <a href={`/api/cis/photos/${t.reading_evidence.photo}`} target="_blank" rel="noreferrer"><img src={`/api/cis/photos/${t.reading_evidence.photo}`} alt="meter" style={{ width: "100%", borderRadius: 6 }} /></a> : <div className="small-note">No photo with this reading.</div>}
              <div className="small-note">{String(t.reading_evidence.period).slice(0, 7)} · reading {t.reading_evidence.reading ?? "–"} · {n0(t.reading_evidence.consumption)} m³ · {lower(t.reading_evidence.status)} · risk {t.reading_evidence.risk_score ?? "–"} · {t.reading_evidence.reader ?? ""}</div></div></>}
          {(t.field_jobs ?? []).length > 0 && <><div className="crm-sec">Re-read requested from Billing</div>
            <ul className="trail">{t.field_jobs.map((j: any) => <li key={j.id}>{j.kind === "REREAD" ? "Re-read" : "Verification"} #{j.id} · {lower(j.status)}{j.outcome ? ` · ${lower(j.outcome)}` : ""}<div className="small-note">due {when(j.due_at)}</div></li>)}</ul></>}
          {t.panel && <><div className="crm-sec">Account</div><AccountPanel p={{ ...t.panel, tickets: [] }} /></>}
          {t.escalations.length > 0 && <><div className="crm-sec">Escalations</div><ul className="trail">{t.escalations.map((e: any) => <li key={e.id}>L{e.level} · {lower(e.trigger.split(":")[0])} · {when(e.at)}<div className="small-note">to {e.notified_to}</div></li>)}</ul></>}
          <details><summary className="small-note">Messages sent ({t.notifications.filter((n: any) => n.channel === "SMS").length})</summary>
            <ul className="trail">{t.notifications.filter((n: any) => n.channel === "SMS").map((n: any) => <li key={n.id}><span className="small-note">{lower(n.event)} · {lower(n.status)} · {when(n.sent_at ?? n.send_after)}</span><div>{n.body}</div></li>)}</ul></details>
        </aside>
      </div>
    </Modal>
  );
}

function AddFiles({ o, onAdd }: { o: any; onAdd: (f: any[]) => void }) {
  const [files, setFiles] = useState<Att[]>([]);
  return <div><DocPicker kinds={o.lists.doc_types} value={files} onChange={setFiles} />
    {files.length > 0 && <button style={{ marginTop: 6 }} onClick={() => { onAdd(files.map((x) => ({ doc_type: x.kind, data: x.data, name: x.name }))); setFiles([]); }}>Upload {files.length}</button>}</div>;
}

function ActionForm({ act, t, o, busy, run, close }: { act: string | null; t: any; o: any; busy: boolean; run: (fn: () => Promise<any>, ok?: string) => void; close: () => void }) {
  const [v, setV] = useState<any>({});
  useEffect(() => setV(act === "resolve" ? { resolution_code: t.billing_refs?.some((r: string) => r.startsWith("ADJ")) ? "ADJUSTED" : "FIXED" } : act === "wait" ? { to: "AWAITING_CUSTOMER" }
    : act === "adjust" ? { kind: "CREDIT", bill_type: "WATER", mode: "VOLUME", period: new Date().toISOString().slice(0, 7) } : act === "assign" ? { assigned_to: "", dept: t.dept } : {}), [act, t.ref]);
  if (!act) return null;
  const set = (k: string, x: any) => setV((y: any) => ({ ...y, [k]: x }));
  const users = (o.users as any[]).filter((u) => !v.dept || u.depts?.includes(v.dept) || act !== "assign");
  const P = `/crm/tickets/${t.ref}`;
  const box = (title: string, body: React.ReactNode, go: () => void, label: string, ok = true) => (
    <div className="action-form"><b>{title}</b>{body}<div className="modal-actions"><button className="ghost" onClick={close}>Cancel</button><button disabled={busy || !ok} onClick={go}>{label}</button></div></div>);
  switch (act) {
    case "validate": return box("Validate", <div className="grid g3">
      <label className="f">Issue<select value={v.subcategory ?? t.sub_code} onChange={(e) => set("subcategory", e.target.value)}>{o.categories.map((p: any) => <optgroup key={p.code} label={p.name}>{p.subs.map((s: any) => <option key={s.code} value={s.code}>{s.name}</option>)}</optgroup>)}</select></label>
      <label className="f">Priority<select value={v.priority ?? t.priority} onChange={(e) => set("priority", e.target.value)}>{Object.entries(o.lists.priorities).map(([k, l]: any) => <option key={k} value={k}>{l}</option>)}</select></label>
      <label className="check"><input type="checkbox" checked={!!v.complex} onChange={(e) => set("complex", e.target.checked)} /> Complex (7 working days)</label></div>,
      () => run(() => post(`${P}/validate`, { ...v, subcategory: v.subcategory && v.subcategory !== t.sub_code ? v.subcategory : undefined }), "Validated and routed"), "Validate");
    case "assign": return box(t.assigned_to ? "Reassign" : "Assign", <div className="grid g3">
      <label className="f">Team<select value={v.dept ?? ""} onChange={(e) => set("dept", e.target.value)}>{o.departments.map((x: any) => <option key={x.code} value={x.code}>{x.name}</option>)}</select></label>
      <label className="f">Officer<select value={v.assigned_to} onChange={(e) => set("assigned_to", e.target.value)}><option value="">Leave in the team queue</option>{users.map((u: any) => <option key={u.username} value={u.username}>{u.full_name} ({u.username}){u.supervisor ? " · supervisor" : ""}</option>)}</select></label>
      {t.assigned_to && <label className="f">Reason *<input value={v.reason ?? ""} onChange={(e) => set("reason", e.target.value)} /></label>}</div>,
      () => run(() => post(`${P}/assign`, v), "Assigned"), "Assign", !t.assigned_to || !!v.reason?.trim());
    case "wait": return box("Pause the clock while waiting", <div className="grid g3">
      <div className="seg">{[["AWAITING_CUSTOMER", "For the customer"], ["AWAITING_THIRD_PARTY", "For a third party"]].map(([k, l]) => <button key={k} className={v.to === k ? "on" : ""} onClick={() => setV({ to: k })}>{l}</button>)}</div>
      <label className="f">For what<select value={v.pending_reason ?? ""} onChange={(e) => set("pending_reason", e.target.value)}><option value="">Choose…</option>{Object.entries(o.lists.pending_reasons[v.to] ?? {}).map(([k, l]: any) => <option key={k} value={k}>{l}</option>)}</select></label>
      {v.to === "AWAITING_CUSTOMER" && <label className="f">Ask the customer for (SMS)<input value={v.what ?? ""} onChange={(e) => set("what", e.target.value)} placeholder="e.g. a photo of the meter" /></label>}</div>,
      () => run(() => post(`${P}/status`, v), "Clock paused"), "Pause", !!v.pending_reason);
    case "resolve": return box("Resolve", <div className="grid g2">
      <label className="f">Resolution<select value={v.resolution_code} onChange={(e) => set("resolution_code", e.target.value)}>{Object.entries(o.lists.resolution_codes).map(([k, l]: any) => <option key={k} value={k}>{l}</option>)}</select></label>
      <label className="f">What the customer will read (SMS) *<textarea rows={2} value={v.resolution_public ?? ""} onChange={(e) => set("resolution_public", e.target.value)} /></label></div>,
      () => run(() => post(`${P}/resolve`, v), "Resolved: the customer is told and asked to rate"), "Resolve", !!v.resolution_public?.trim());
    case "cancel": return box("Cancel the ticket", <div className="grid g2">
      <label className="f">Why<select value={v.cancel_reason ?? ""} onChange={(e) => set("cancel_reason", e.target.value)}><option value="">Choose…</option>{Object.entries(o.lists.cancel_reasons).map(([k, l]: any) => <option key={k} value={k}>{l}</option>)}</select></label>
      <label className="f">Note<input value={v.reason ?? ""} onChange={(e) => set("reason", e.target.value)} /></label></div>,
      () => run(() => post(`${P}/status`, { ...v, to: "CANCELLED" }), "Cancelled"), "Cancel ticket", !!v.cancel_reason);
    case "reopen": return box("Reopen", <label className="f">Why *<input value={v.reason ?? ""} onChange={(e) => set("reason", e.target.value)} /></label>,
      () => run(() => post(`${P}/reopen`, v), "Reopened"), "Reopen", !!v.reason?.trim());
    case "extend": return box("Extend the resolution time (supervisor)", <div className="grid g2">
      <label className="f">Extra hours<input type="number" min={1} value={v.hours ?? ""} onChange={(e) => set("hours", e.target.value)} /></label>
      <label className="f">Reason the customer will read *<input value={v.reason_public ?? ""} onChange={(e) => set("reason_public", e.target.value)} placeholder="e.g. the pipe needs a road crossing permit" /></label></div>,
      () => run(() => post(`${P}/extend`, v), "Extended: the customer is told the new date"), "Extend", !!v.hours && !!v.reason_public?.trim());
    case "merge": return box("Merge into another ticket, or link to one", <div className="grid g2">
      <label className="f">Other ticket<input value={v.other ?? ""} onChange={(e) => set("other", e.target.value.toUpperCase())} placeholder="TK2026-…" /></label>
      <div className="seg" style={{ alignSelf: "end" }}><button className={v.mode !== "link" ? "on" : ""} onClick={() => set("mode", "merge")}>Merge (this one is a duplicate)</button><button className={v.mode === "link" ? "on" : ""} onClick={() => set("mode", "link")}>Link only</button></div></div>,
      () => run(() => v.mode === "link" ? post(`${P}/link`, { other: v.other }) : post(`${P}/merge`, { into: v.other }), v.mode === "link" ? "Linked" : "Merged"), v.mode === "link" ? "Link" : "Merge", !!v.other);
    case "task": return box("Add a task", <div className="grid g3">
      <label className="f">Task<select value={v.kind ?? ""} onChange={(e) => set("kind", e.target.value)}><option value="">Choose…</option>{Object.entries(o.lists.task_kinds).map(([k, l]: any) => <option key={k} value={k}>{l}</option>)}</select></label>
      <label className="f">Officer<select value={v.assigned_to ?? ""} onChange={(e) => set("assigned_to", e.target.value)}><option value="">Unassigned</option>{(o.users as any[]).map((u) => <option key={u.username} value={u.username}>{u.full_name} ({u.username})</option>)}</select></label>
      <label className="check"><input type="checkbox" checked={v.mandatory !== false} onChange={(e) => set("mandatory", e.target.checked)} /> Must be done before resolving</label></div>,
      () => run(() => post(`${P}/tasks`, v), "Task added"), "Add task", !!v.kind);
    case "adjust": {
      const cats = o.adjustment?.categories ?? {};
      const line: any = { bill_type: v.bill_type, period: `${v.period}-01`, mode: v.mode };
      if (v.mode === "VOLUME") Object.assign(line, { billed_m3: Number(v.billed_m3), correct_m3: Number(v.correct_m3) }); else line.rate = Number(v.amount);
      return box("Ask Billing for a credit / debit note", <>
        <div className="small-note">Billing checks it (limits per billed month, re-pricing with the tariff of the month, levy and sewer following water) and approves it at its own levels. The decision comes back on this ticket.</div>
        <div className="grid g3">
          <div className="seg" style={{ alignSelf: "end" }}>{["CREDIT", "DEBIT"].map((k) => <button key={k} className={v.kind === k ? "on" : ""} onClick={() => set("kind", k)}>{lower(k)} note</button>)}</div>
          <label className="f">Reason<select value={v.category ?? ""} onChange={(e) => set("category", e.target.value)}><option value="">Suggested for {t.sub_name.toLowerCase()}</option>{Object.entries(cats).map(([k, l]: any) => <option key={k} value={k}>{l}</option>)}</select></label>
          <label className="f">Bill<select value={v.bill_type} onChange={(e) => set("bill_type", e.target.value)}>{["WATER", "SEWER", "METER_RENT", "LEVY"].map((k) => <option key={k} value={k}>{lower(k)}</option>)}</select></label>
          <label className="f">Month<input type="month" value={v.period} onChange={(e) => set("period", e.target.value)} /></label>
          {["WATER", "SEWER"].includes(v.bill_type) && <div className="seg" style={{ alignSelf: "end" }}>{[["VOLUME", "By volume"], ["AMOUNT", "By amount"]].map(([k, l]) => <button key={k} className={v.mode === k ? "on" : ""} onClick={() => set("mode", k)}>{l}</button>)}</div>}
          {v.mode === "VOLUME" && ["WATER", "SEWER"].includes(v.bill_type) ? <>
            <label className="f">Billed m³<input type="number" value={v.billed_m3 ?? ""} onChange={(e) => set("billed_m3", e.target.value)} /></label>
            <label className="f">Correct m³<input type="number" value={v.correct_m3 ?? ""} onChange={(e) => set("correct_m3", e.target.value)} /></label></>
            : <label className="f">Amount (KES)<input type="number" value={v.amount ?? ""} onChange={(e) => set("amount", e.target.value)} /></label>}
        </div>
        <label className="f">Particulars (print on the note)<input value={v.particulars ?? ""} onChange={(e) => set("particulars", e.target.value)} placeholder={`${t.sub_name}: ${t.short_message}`} /></label></>,
        () => run(() => post(`${P}/adjustment`, { kind: v.kind, category: v.category || undefined, particulars: v.particulars || undefined, lines: [{ ...line, mode: ["WATER", "SEWER"].includes(v.bill_type) ? v.mode : "AMOUNT" }] }),
          "Sent to Billing for approval"), "Send to Billing");
    }
  }
  return null;
}

function TaskRow({ k, o, canWork, onDone }: { k: any; o: any; canWork: boolean; onDone: () => void }) {
  const notify = useNotify();
  const [findings, setFindings] = useState(k.findings ?? "");
  const move = async (status: string) => {
    try { await put(`/crm/tasks/${k.id}`, { status, findings: findings || undefined }); onDone(); }
    catch (e: any) { notify({ tone: "error", title: "Task not updated", text: e.message }); }
  };
  const next: Record<string, string[]> = { OPEN: ["ACCEPTED", "ON_THE_WAY"], ACCEPTED: ["ON_THE_WAY", "ON_SITE"], ON_THE_WAY: ["ON_SITE"], ON_SITE: [] };
  return (
    <div className={`task-row ${k.status === "DONE" ? "done" : ""}`}>
      <div><b>{o.lists.task_kinds[k.kind] ?? k.kind}</b>{k.mandatory && <span className="small-note"> · required</span>} · {k.assigned_to ?? "unassigned"} · <span className="badge">{lower(k.status)}</span>
        {k.done_at && <span className="small-note"> · done {when(k.done_at)}</span>}</div>
      {k.findings && k.status === "DONE" && <div className="small-note">{k.findings}</div>}
      {canWork && !["DONE", "CANCELLED"].includes(k.status) && <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginTop: 4 }}>
        {(next[k.status] ?? []).map((s) => <button key={s} className="ghost small" onClick={() => move(s)}>{lower(s)}</button>)}
        <input style={{ flex: 1, minWidth: 200 }} value={findings} onChange={(e) => setFindings(e.target.value)} placeholder="What was found and done" />
        <button className="small" disabled={!findings.trim()} onClick={() => move("DONE")}>Done</button>
        <button className="ghost small" onClick={() => move("CANCELLED")}>Drop</button></div>}
    </div>
  );
}

// ------------------------------------------------------------------ my field / back-office tasks
export function MyTasks() {
  const o = useCrmOptions();
  const d = useApi<any[]>("/crm/tasks/mine");
  const [open, setOpen] = useState<string | null>(null);
  return (
    <>
      <PageHeader title="My tasks" sub="Inspections, repairs, reconnections, meter checks and call-backs assigned to you on tickets. Mark “on the way” and the customer gets an SMS with your first name." actions={<UserBox />} />
      <ErrorBox error={d.error} />
      <div className="card" style={{ padding: 0 }}><table>
        <thead><tr><th className="l">Ticket</th><th className="l">Task</th><th className="l">Customer · where</th><th className="l">Problem</th><th className="l">Status</th><th className="l" /></tr></thead>
        <tbody>{!d.data ? <tr><td colSpan={6}><Loading /></td></tr> : !d.data.length ? <tr><td colSpan={6} className="muted">No tasks waiting for you.</td></tr> : d.data.map((k) => (
          <tr key={k.id}><td className="l mono"><a onClick={() => setOpen(k.ref)} href="#!">{k.ref}</a> <Prio p={k.priority} /></td><td className="l">{o?.lists?.task_kinds?.[k.kind] ?? k.kind}</td>
            <td className="l">{k.contact_name ?? "–"}<div className="small-note">{k.contact_phone ?? ""} · {k.landmark ?? k.zone ?? ""}</div></td>
            <td className="l">{k.sub_name}<div className="small-note">{k.short_message}</div></td><td className="l"><span className="badge">{lower(k.status)}</span></td>
            <td className="l">{k.latitude && k.longitude && <a href={`https://www.google.com/maps/dir/?api=1&destination=${k.latitude},${k.longitude}`} target="_blank" rel="noreferrer">directions</a>}</td></tr>))}</tbody></table></div>
      {open && o && <TicketView refNo={open} o={o} onClose={() => { setOpen(null); d.reload(); }} />}
    </>
  );
}

// ------------------------------------------------------------------ outages
export function Outages() {
  const o = useCrmOptions();
  const notify = useNotify();
  const [status, setStatus] = useState("ACTIVE");
  const d = useApi<any[]>(`/crm/outages?status=${status}`, [status]);
  const zones = useApi<any>("/settings/reference");
  const [f, setF] = useState<any>(null);
  const [restore, setRestore] = useState<any>(null);
  const save = async () => {
    try { const r = await post("/crm/outages", { ...f, zones: f.zones }); notify({ tone: "success", title: `${r.ref} recorded`, text: `${r.linked} open no-water tickets linked` }); setF(null); d.reload(); }
    catch (e: any) { notify({ tone: "error", title: "Not saved", text: e.message }); }
  };
  const zoneList: string[] = (zones.data?.zones ?? []).map((z: any) => z.zone ?? z);
  return (
    <>
      <PageHeader title="Outages" sub="One record for a supply interruption: no-water and low-pressure tickets from the affected zones join it and the customers are told the expected restoration time. Restoring it resolves them all." actions={<UserBox />} />
      <div className="toolbar"><div className="seg">{[["ACTIVE", "Active"], ["RESTORED", "Restored"], ["", "All"]].map(([k, l]) => <button key={k} className={status === k ? "on" : ""} onClick={() => setStatus(k)}>{l}</button>)}</div>
        <span className="spacer" />{has(o, "crm_supervise", "add") && <button onClick={() => setF({ kind: "UNPLANNED", zones: [] })}><Icon name="plus" size={15} /> Record outage</button>}</div>
      <div className="card" style={{ padding: 0 }}><table>
        <thead><tr><th className="l">Outage</th><th className="l">Kind</th><th className="l">Zones</th><th className="l">Cause</th><th className="l">Started</th><th className="l">Expected back</th><th>Tickets</th><th className="l" /></tr></thead>
        <tbody>{!d.data ? <tr><td colSpan={8}><Loading /></td></tr> : !d.data.length ? <tr><td colSpan={8} className="muted">None.</td></tr> : d.data.map((x) => (
          <tr key={x.ref}><td className="l mono">{x.ref}</td><td className="l">{lower(x.kind)}</td><td className="l">{x.zones.join(", ")}</td><td className="l">{x.cause}</td><td className="l">{when(x.starts_at)}</td>
            <td className="l">{when(x.eta)}</td><td>{x.tickets}</td>
            <td className="l">{x.status === "ACTIVE" ? has(o, "crm_supervise", "add") && <button className="small" onClick={() => setRestore({ ref: x.ref })}>Supply restored</button> : <span className="badge ok">restored {when(x.restored_at)}</span>}</td></tr>))}</tbody></table></div>
      {f && <Modal title="Record an outage" onClose={() => setF(null)}>
        <div className="grid g2">
          <label className="f">Kind<select value={f.kind} onChange={(e) => setF({ ...f, kind: e.target.value })}><option value="UNPLANNED">Unplanned</option><option value="PLANNED">Planned (maintenance)</option></select></label>
          <label className="f">Expected restoration<input type="datetime-local" value={f.eta ?? ""} onChange={(e) => setF({ ...f, eta: e.target.value })} /></label></div>
        <label className="f">Zones affected</label>
        <div className="chips">{zoneList.map((z) => <button key={z} type="button" className={`chip ${f.zones.includes(z) ? "on" : ""}`} onClick={() => setF({ ...f, zones: f.zones.includes(z) ? f.zones.filter((y: string) => y !== z) : [...f.zones, z] })}>{z}</button>)}</div>
        <label className="f">Cause (internal)<input value={f.cause ?? ""} onChange={(e) => setF({ ...f, cause: e.target.value })} /></label>
        <label className="f">What customers are told<input value={f.public_text ?? ""} onChange={(e) => setF({ ...f, public_text: e.target.value })} /></label>
        <div className="modal-actions"><button className="ghost" onClick={() => setF(null)}>Cancel</button><button disabled={!f.zones.length} onClick={save}>Save</button></div>
      </Modal>}
      {restore && <Modal title={`Restore ${restore.ref}`} onClose={() => setRestore(null)}>
        <label className="f">Message to the customers<input value={restore.text ?? "Water supply has been restored in your area"} onChange={(e) => setRestore({ ...restore, text: e.target.value })} /></label>
        <div className="modal-actions"><button className="ghost" onClick={() => setRestore(null)}>Cancel</button>
          <button onClick={async () => { const r = await post(`/crm/outages/${restore.ref}/restore`, { resolution_public: restore.text }); notify({ tone: "success", title: `${r.resolved} tickets resolved` }); setRestore(null); d.reload(); }}>Restore and resolve the tickets</button></div>
      </Modal>}
    </>
  );
}

/** The CRM tickets of one account (shown on the Billing account page). */
export function AccountTickets({ acc }: { acc: string }) {
  const { can } = useAuth();
  const ok = can("crm_tickets");
  const d = useApi<any[]>(ok ? `/crm/accounts/${acc}/tickets` : null, [acc, ok]);
  if (!ok) return null;
  return (
    <div className="card" style={{ padding: 0, marginBottom: 12 }}>
      <div className="drill-bar"><b>Complaints & enquiries (CRM)</b><span className="spacer" />{can("crm_tickets", "add") && <Link className="btn small" to={`/crm/tickets?new=&acc=${acc}`}>Raise ticket</Link>}</div>
      <table><tbody>{(d.data ?? []).map((t: any) => <tr key={t.ref}><td className="l mono"><Link to={`/crm/tickets?ref=${t.ref}`}>{t.ref}</Link></td><td className="l">{t.sub_name}<div className="small-note">{t.short_message}</div></td>
        <td className="l small-note">{when(t.created_at)} · {lower(t.channel)}</td><td className="l"><TicketStatus s={t.status} /></td><td className="l">{t.breached && !["RESOLVED", "CLOSED", "CANCELLED"].includes(t.status) ? <span className="badge bad">overdue</span> : null}</td></tr>)}</tbody></table>
      {d.data && !d.data.length && <p className="muted" style={{ padding: 12 }}>No tickets.</p>}
    </div>
  );
}
