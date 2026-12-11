import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { get, post, put, qs } from "../api";
import { useAuth } from "../auth";
import { ErrorBox, Loading, PageHeader, useApi } from "../components/ui";
import { dateTime, kes, n0 } from "../format";
import { Icon } from "../icons";
import { useNotify } from "../notify";
import { Modal, UserBox } from "./common";
import { Att, DocPicker } from "./pickers";
import AccountLookup from "./AccountLookup";
import { useRefData } from "../refdata";

const lower = (s?: string | null) => (s ?? "").replace(/_/g, " ").toLowerCase();

export default function Requests() {
  const { can } = useAuth();
  const [kind, setKind] = useState("");
  const [status, setStatus] = useState("OPEN");
  const [sp] = useSearchParams();
  const [q, setQ] = useState(sp.get("q") ?? "");
  const [mine, setMine] = useState(false);
  const { me } = useAuth();
  const d = useApi<any>(`/cis/requests?${qs({ kind, status, q, assigned_to: mine ? me?.username : "" })}`, [kind, status, q, mine]);
  const [open, setOpen] = useState<string | null>(null);
  const [nw, setNw] = useState(sp.get("new") !== null);
  const counts: Record<string, any> = Object.fromEntries((d.data?.counts ?? []).map((c: any) => [c.kind, c]));
  return (
    <>
      <PageHeader title="Account service requests"
        sub={<>Changes of details, closures, added services and tariff reviews, with approvals. Find the account first; every change is kept in the <Link to="/cis/account-audit">accounts audit trail</Link>. Complaints and incidents are <Link to="/crm/tickets">CRM tickets</Link>.</>}
        actions={<><UserBox />{can("customers", "add") && <button onClick={() => setNw(true)}><Icon name="plus" size={15} /> New request</button>}</>} />
      {d.data && <div className="seg-cards">
        <button className={`seg-card ${kind === "" ? "on" : ""}`} onClick={() => setKind("")}><span className="small-note">All open</span><b>{n0((d.data.counts ?? []).reduce((s: number, c: any) => s + c.open, 0))}</b>
          <span className="small-note">{n0((d.data.counts ?? []).reduce((s: number, c: any) => s + c.overdue, 0))} overdue</span></button>
        {Object.entries(d.data.kinds).map(([k, l]: any) => <button key={k} className={`seg-card ${kind === k ? "on" : ""}`} onClick={() => setKind(kind === k ? "" : k)}>
          <span className="small-note">{l}</span><b>{n0(counts[k]?.open ?? 0)}</b><span className="small-note" style={{ color: counts[k]?.overdue ? "var(--bad)" : undefined }}>{n0(counts[k]?.overdue ?? 0)} overdue</span></button>)}</div>}
      <div className="toolbar">
        <label className="f">Status<select value={status} onChange={(e) => setStatus(e.target.value)}><option value="OPEN">Open</option><option value="ALL">All</option>{["DONE", "REJECTED", "CANCELLED", "AWAITING_APPROVAL"].map((s) => <option key={s} value={s}>{lower(s)}</option>)}</select></label>
        <label className="f">Search<input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Reference, account, name, text" /></label>
        <label className="check"><input type="checkbox" checked={mine} onChange={(e) => setMine(e.target.checked)} /> assigned to me</label>
      </div>
      <ErrorBox error={d.error} />
      <div className="card" style={{ padding: 0 }}><div className="tbl-wrap"><table>
        <thead><tr><th className="l">Reference</th><th className="l">Request</th><th className="l">Account</th><th className="l">Channel</th><th className="l">Assigned</th><th className="l">Due</th><th className="l">Status</th></tr></thead>
        <tbody>{!d.data ? <tr><td colSpan={7}><Loading /></td></tr> : !d.data.rows.length ? <tr><td colSpan={7} className="muted">Nothing here.</td></tr> : d.data.rows.map((r: any) => (
          <tr key={r.id} className="clickable" onClick={() => setOpen(r.ref)}>
            <td className="l mono">{r.ref}</td><td className="l"><b>{d.data.kinds[r.kind]}</b>{r.category ? ` · ${lower(r.category)}` : ""}<div className="small-note" style={{ maxWidth: 360, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{r.description}</div></td>
            <td className="l">{r.acc_no ?? "–"}<div className="small-note">{r.name}</div></td><td className="l small-note">{lower(r.channel)}{r.docs ? ` · ${r.docs} file(s)` : ""}</td>
            <td className="l">{r.assigned_to ?? "–"}</td><td className={`l small-note`} style={{ color: r.overdue ? "var(--bad)" : undefined }}>{dateTime(r.due_at)}{r.overdue ? " · overdue" : ""}</td>
            <td className="l"><span className={`badge ${r.status === "DONE" ? "ok" : r.status === "REJECTED" ? "bad" : r.status === "AWAITING_APPROVAL" ? "warn" : ""}`}>{lower(r.status)}</span></td></tr>))}</tbody>
      </table></div></div>
      {open && <RequestView refNo={open} onClose={() => setOpen(null)} onChanged={d.reload} />}
      {nw && <NewRequest acc={sp.get("acc") ?? undefined} kind={sp.get("new") || undefined} onClose={() => setNw(false)} onDone={(ref) => { setNw(false); d.reload(); setOpen(ref); }} />}
    </>
  );
}

/** Which service the account can add: sewer to water-only, water to sewer-only; nothing for water-and-sewer or exhauster. */
export function AddableService({ url, onPick }: { url: string | null; onPick: (svc: string) => void }) {
  const [r, setR] = useState<any>(null);
  useEffect(() => {
    if (!url) { setR(null); return; }
    let live = true;
    const t = setTimeout(() => get(url).then((x) => { if (live) { setR(x); onPick(x.service ?? ""); } }).catch(() => live && setR(null)), 300);
    return () => { live = false; clearTimeout(t); };
  }, [url]);
  if (!url) return <div className="f small-note">Choose the account first.</div>;
  if (!r) return <div className="f small-note">Checking the account…</div>;
  return r.service
    ? <div className="callout info small" style={{ alignSelf: "end" }}>Adds <b>{r.service.toLowerCase()}</b> to this {lower(r.current)} account.</div>
    : <div className="callout warn small" style={{ alignSelf: "end" }}>{r.why}. Only water-only accounts can add sewer and sewer-only accounts can add water.</div>;
}

export function NewRequest({ onClose, onDone, acc, kind }: { onClose: () => void; onDone: (ref: string) => void; acc?: string; kind?: string }) {
  const notify = useNotify();
  const s = useApi<any>("/cis/requests/settings");
  const cats = useApi<any>("/cis/lookup/categories");
  const ref = useRefData();
  const [f, setF] = useState<any>({ kind: kind ?? "DETAILS_UPDATE", acc_no: acc ?? "", category: "", description: "", details: {}, channel: "WALK_IN" });
  const [docs, setDocs] = useState<Att[]>([]);
  const [a, setA] = useState<any>(null);              // the account as it stands now (lookup)
  const [pick, setPick] = useState<string[]>([]);    // what is changing
  const [busy, setBusy] = useState(false);
  const set = (k: string, v: any) => setF((x: any) => ({ ...x, details: { ...x.details, [k]: v } }));
  const acct = a?.account;
  const toggle = (k: string) => setPick((p) => { const on = p.includes(k); if (on) setF((x: any) => { const d = { ...x.details }; delete d[k]; return { ...x, details: d }; }); return on ? p.filter((x) => x !== k) : [...p, k]; });
  const changed = pick.filter((k) => f.details[k] !== undefined && f.details[k] !== "" && String(f.details[k]) !== String(acct?.[k] ?? ""));
  const save = async () => {
    setBusy(true);
    try {
      const details = f.kind === "DETAILS_UPDATE" ? Object.fromEntries(changed.map((k) => [k, f.details[k]])) : f.details;
      const r = await post("/cis/requests", { ...f, acc_no: acct?.acc_no ?? f.acc_no, details, documents: docs });
      notify({ tone: "success", title: `${r.ref} registered` }); onDone(r.ref);
    } catch (e: any) { notify({ tone: "error", title: "Not saved", text: e.message }); }
    finally { setBusy(false); }
  };
  if (!s.data) return <Modal title="New request" onClose={onClose}><Loading /></Modal>;
  const U: Record<string, string> = s.data.updatable;
  const statuses: any[] = (ref?.statuses ?? []).filter((x: any) => x.grp !== "CLOSED");
  const zones: any[] = (ref?.zones ?? []).filter((z: any) => z.scheme !== "UNMAPPED");
  const routes: any[] = (ref?.routes ?? []).filter((r: any) => r.active && r.zone === (f.details.zone ?? acct?.zone));
  const input = (k: string) => {
    const v = f.details[k] ?? "";
    if (k === "category") return <select value={v} onChange={(e) => set(k, e.target.value)}><option value="">Choose…</option>{Object.keys(cats.data?.deposits ?? {}).filter((c) => c !== "_default").concat((cats.data?.categories ?? []).filter((c: string) => !(c in (cats.data?.deposits ?? {})))).map((c) => <option key={c}>{c}</option>)}</select>;
    if (k === "status") return <select value={v} onChange={(e) => set(k, e.target.value)}><option value="">Choose…</option>{statuses.map((x) => <option key={x.code} value={x.code}>{x.label}</option>)}</select>;
    if (k === "zone") return <select value={v} onChange={(e) => { set("zone", e.target.value); if (!pick.includes("route")) setPick((p) => [...p, "route"]); }}><option value="">Choose…</option>{zones.map((z) => <option key={z.zone} value={z.zone}>{z.zone}</option>)}</select>;
    if (k === "route") return <select value={v} onChange={(e) => set(k, e.target.value)}><option value="">Choose…</option>{routes.map((r) => <option key={r.id} value={r.route}>{r.route}</option>)}</select>;
    if (k === "scheme") return <select value={v} onChange={(e) => set(k, e.target.value)}><option value="">Choose…</option>{(ref?.schemes ?? []).filter((x: string) => x !== "UNMAPPED").map((x: string) => <option key={x}>{x}</option>)}</select>;
    if (k === "id_type") return <select value={v} onChange={(e) => set(k, e.target.value)}><option value="">Choose…</option>{["NATIONAL_ID", "PASSPORT", "ALIEN_ID", "COMPANY_REG"].map((x) => <option key={x} value={x}>{lower(x)}</option>)}</select>;
    return <input value={v} type={["households", "latitude", "longitude"].includes(k) ? "number" : "text"} onChange={(e) => set(k, e.target.value)} placeholder={k === "mobile" || k === "mobile2" ? "07xx xxx xxx" : ""} />;
  };
  const needsId = f.kind === "DETAILS_UPDATE" && changed.some((k) => k === "name" || k === "id_no");
  const closeTickets = (a?.tickets ?? []) as any[];
  const closed = a?.status_group === "CLOSED";
  return (
    <Modal wide title="New customer request" onClose={onClose}>
      <div className="grid" style={{ gridTemplateColumns: "minmax(0,1.1fr) minmax(0,1fr) minmax(0,.7fr)", gap: 10, alignItems: "start" }}>
        <AccountLookup value={acc} onPick={(x) => { setA(x); setPick([]); setF((y: any) => ({ ...y, acc_no: x?.account?.acc_no ?? "", details: {} })); }} autoFocus={!acc} />
        <label className="f">Request<select value={f.kind} onChange={(e) => { setF({ ...f, kind: e.target.value, category: "", details: {} }); setPick([]); }}>{Object.entries(s.data.kinds).filter(([k]) => !["COMPLAINT", "INCIDENT"].includes(k)).map(([k, l]: any) => <option key={k} value={k}>{l}</option>)}</select>
          <span className="small-note">A complaint or incident? <Link to={`/crm/tickets?new=&acc=${acct?.acc_no ?? ""}`} onClick={onClose}>Raise a CRM ticket</Link></span></label>
        <label className="f">Channel<select value={f.channel} onChange={(e) => setF({ ...f, channel: e.target.value })}>{["WALK_IN", "PHONE", "EMAIL", "FIELD", "LETTER"].map((c) => <option key={c} value={c}>{lower(c)}</option>)}</select></label>
      </div>
      {!acct ? <div className="callout" style={{ marginTop: 10 }}>Find the account first: its current details fill in, so only what is really changing is entered.</div> : closed ? <div className="callout warn" style={{ marginTop: 10 }}>This account is closed.</div> : <>
        {f.kind === "DETAILS_UPDATE" && <div className="form-sec" style={{ marginTop: 10 }}><h4>What is changing?</h4>
          <div className="chip-pick">{Object.entries(U).map(([k, l]) => <button key={k} type="button" className={pick.includes(k) ? "" : "secondary"} onClick={() => toggle(k)}>{pick.includes(k) ? "✓ " : ""}{l}</button>)}</div>
          {pick.length > 0 && <div className="change-grid"><span className="hd">Field</span><span className="hd">Now</span><span className="hd">Change to</span>
            {pick.map((k) => <span key={k} style={{ display: "contents" }}><b>{U[k]}</b><span className="cur" title={String(acct[k] ?? "")}>{acct[k] != null && acct[k] !== "" ? String(acct[k]) : "–"}</span>{input(k)}</span>)}</div>}
          {pick.includes("category") && <div className="small-note" style={{ marginTop: 6 }}>A category change also changes the deposit: for a deposit refund or top-up use “Tariff (category) review”.</div>}
          {needsId && <div className="small-note warn-text" style={{ marginTop: 6 }}>Attach a copy of the ID (or company certificate) for a change of name or ID number.</div>}
          {pick.length > 0 && <div className="small-note" style={{ marginTop: 6 }}>{changed.length} change(s). Each is recorded field by field (old → new, who asked, who approved) in the accounts audit trail.</div>}
        </div>}
        {f.kind === "ADD_SERVICE" && <div style={{ marginTop: 10 }}><AddableService url={`/cis/requests/addable?acc=${encodeURIComponent(acct.acc_no)}`} onPick={(v) => set("service", v)} /></div>}
        {f.kind === "TARIFF_REVIEW" && <div className="form-grid two" style={{ marginTop: 10 }}>
          <div className="f"><span>Current category</span><div className="dep-auto"><b>{acct.category ?? "–"}</b></div></div>
          <label className="f">New category<select value={f.details.new_category ?? ""} onChange={(e) => set("new_category", e.target.value)}><option value="">Choose…</option>{Object.keys(cats.data?.deposits ?? {}).filter((k) => k !== "_default" && k !== acct.category).map((c) => <option key={c}>{c}</option>)}</select></label>
          <label className="f">Deposit difference<select value={f.details.refund_as ?? "OFFSET"} onChange={(e) => set("refund_as", e.target.value)}><option value="OFFSET">Set against the bill</option><option value="CASH">Refund in cash</option></select></label></div>}
        {f.kind === "CLOSURE" && <div className="form-sec" style={{ marginTop: 10 }}><h4>Close the account</h4>
          <div className="form-grid two">
            <label className="f"><span>Customer care ticket with the customer's request</span><select value={f.details.crm_ticket ?? ""} onChange={(e) => set("crm_ticket", e.target.value)}>
              <option value="">Open a new “Close of account” ticket (attachments go on it)</option>{closeTickets.map((t: any) => <option key={t.ref} value={t.ref}>{t.ref} · {t.sub_name} · {lower(t.status)}</option>)}</select></label>
            <label className="f"><span>Deposit balance, as the customer asks</span><select value={f.details.refund_as ?? "CASH"} onChange={(e) => set("refund_as", e.target.value)}><option value="CASH">Refund in cash (M-Pesa / bank)</option><option value="TRANSFER">Move to another of their accounts</option></select></label>
            {f.details.refund_as === "TRANSFER" && <div style={{ gridColumn: "1 / -1" }}><AccountLookup label="Account the refund moves to" onPick={(x) => set("transfer_to", x?.account?.acc_no ?? "")} /></div>}
          </div>
          <div className="small-note" style={{ marginTop: 6 }}>Balance {kes(a.balance)} · deposit held {kes(a.deposit)}. Once approved the closure opens in <Link to="/cis/customers">Account closures</Link>: final reading and bill → meter removal and return to store → deposit refund (a transfer needs the code sent to the customer's phone) → approval.</div></div>}
      </>}
      <label className="f" style={{ marginTop: 10 }}>Description<textarea rows={3} value={f.description} onChange={(e) => setF({ ...f, description: e.target.value })} placeholder={f.kind === "CLOSURE" ? "e.g. customer is moving out on 30 Dec; reading to be taken that day" : ""} /></label>
      <div style={{ marginTop: 8 }}><b>Attachments</b><DocPicker kinds={s.data.document_kinds} value={docs} onChange={setDocs} required={needsId ? ["ID"] : []} /></div>
      <div style={{ display: "flex", gap: 8, justifyContent: "flex-end", marginTop: 10 }}><button className="secondary" onClick={onClose}>Cancel</button>
        <button disabled={busy || !acct || closed || (f.kind === "DETAILS_UPDATE" && !changed.length)} onClick={save}>Register</button></div>
    </Modal>
  );
}

export function RequestView({ refNo, onClose, onChanged }: { refNo: string; onClose: () => void; onChanged: () => void }) {
  const notify = useNotify();
  const { can, me } = useAuth();
  const d = useApi<any>(`/cis/requests/${refNo}`, [refNo]);
  const staff = useApi<any[]>("/cis/staff?module=customers&action=edit");
  const [note, setNote] = useState("");
  const [internal, setInternal] = useState(false);
  const [f, setF] = useState<any>({});
  const r = d.data?.request;
  const act = async (fn: () => Promise<any>, msg: (x: any) => string) => { try { const x = await fn(); notify({ tone: "success", title: msg(x) }); d.reload(); onChanged(); } catch (e: any) { notify({ tone: "error", title: "Not done", text: e.message }); } };
  const closed = r && ["DONE", "REJECTED", "CANCELLED"].includes(r.status);
  const approvedByMe = d.data?.approvals?.some((x: any) => x.by_user === me?.username && x.decision === "APPROVED");
  return (
    <Modal wide title={r ? <>{r.ref} · {d.data.kinds[r.kind]} <span className="badge">{lower(r.status)}</span></> : "Request"} onClose={onClose}>
      <ErrorBox error={d.error} />
      {!r ? <Loading /> : <div className="grid" style={{ gridTemplateColumns: "minmax(0,1.3fr) minmax(0,1fr)", gap: 16 }}>
        <div>
          <table><tbody>{[["Account", r.acc_no ? <Link key="a" to={`/cis/accounts/${r.acc_no}`}>{r.acc_no} · {d.data.account?.name}</Link> : "–"], ["Category", lower(r.category) || "–"],
            ["Channel", `${lower(r.channel)} · by ${r.created_by} · ${dateTime(r.created_at)}`], ["Due", dateTime(r.due_at)], ["Assigned", r.assigned_to ?? "–"]]
            .map(([k, v]: any) => <tr key={k}><td className="l muted" style={{ width: 100 }}>{k}</td><td className="l">{v}</td></tr>)}</tbody></table>
          {r.description && <p style={{ whiteSpace: "pre-wrap" }}>{r.description}</p>}
          {d.data.changes && <table style={{ marginTop: 6 }}><thead><tr><th className="l">Field</th><th className="l">Now</th><th className="l">Requested</th></tr></thead>
            <tbody>{d.data.changes.map((c: any) => <tr key={c.field}><td className="l">{c.label}</td><td className="l">{c.old ?? "–"}</td><td className="l"><b>{String(c.new)}</b></td></tr>)}</tbody></table>}
          {d.data.tariff && !closed && <div className="callout info" style={{ marginTop: 8 }}>{d.data.tariff.current} → <b>{d.data.tariff.requested}</b>. Deposit held {kes(d.data.tariff.deposit_held)}, required {kes(d.data.tariff.deposit_new)}:
            {d.data.tariff.refund > 0 ? <> <b>{kes(d.data.tariff.refund)}</b> back to the customer ({r.details.refund_as === "CASH" ? "cash refund" : "set against the bill"}).</> : d.data.tariff.top_up > 0 ? <> top-up of <b>{kes(d.data.tariff.top_up)}</b> will be invoiced.</> : " no difference."}</div>}
          {r.kind !== "DETAILS_UPDATE" && Object.keys(r.details ?? {}).length > 0 && !d.data.tariff && <ul className="trail">{Object.entries(r.details).map(([k, v]: any) => <li key={k}>{lower(k)}: <b>{String(v)}</b></li>)}</ul>}
          {r.outcome?.message && <div className="callout info" style={{ marginTop: 8 }}>{r.outcome.message}{r.outcome.closure && <> <Link to="/cis/customers">Open Account closures →</Link></>}</div>}
          {r.resolution && <div className="callout info" style={{ marginTop: 8 }}>{r.resolution}</div>}

          {!closed && <div className="card" style={{ margin: "12px 0 0" }}>
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "end" }}>
              {can("customers", "edit") && <><label className="f">Assign to<select value={f.to ?? r.assigned_to ?? ""} onChange={(e) => setF({ ...f, to: e.target.value })}><option value="">–</option>{(staff.data ?? []).map((u) => <option key={u.username} value={u.username}>{u.full_name}</option>)}</select></label>
                <button className="secondary" disabled={!f.to} onClick={() => act(() => put(`/cis/requests/${r.ref}/assign`, { to: f.to }), () => "Assigned")}>Assign</button></>}
            </div>
            {r.kind === "COMPLAINT" ? can("customers", "edit") && <div style={{ display: "flex", gap: 8, marginTop: 10, alignItems: "end" }}>
              <label className="f" style={{ flex: 1 }}>Resolution (sent to the customer)<input value={f.resolution ?? ""} onChange={(e) => setF({ ...f, resolution: e.target.value })} /></label>
              <button onClick={() => act(() => put(`/cis/requests/${r.ref}/resolve`, { resolution: f.resolution }), () => "Resolved")}>Resolve</button></div>
              : can("customers", "approve") && !approvedByMe && <div style={{ marginTop: 10 }}>
                <b>Decision</b>{d.data.approvals.length > 0 && <span className="small-note"> · level {d.data.approvals.filter((x: any) => x.decision === "APPROVED").length + 1}</span>}
                <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "end", marginTop: 6 }}>
                  {r.details?.ownership_change && <div className="callout warn" style={{ flexBasis: "100%" }}><b>Change of ownership.</b> On approval the account goes into the new owner's name, the previous owner's personal details and documents are archived and deleted after the retention period, and the previous owner loses access in the customer portal.
                    <label className="check" style={{ marginTop: 6 }}><input type="checkbox" checked={!!f.accept_arrears} onChange={(e) => setF({ ...f, accept_arrears: e.target.checked })} /> The new owner takes over any outstanding balance</label></div>}
                  {r.kind === "CLOSURE" && <div className="callout info small" style={{ flexBasis: "100%" }}>Approving opens the closure in Account closures ({r.details?.crm_ticket ? `ticket ${r.details.crm_ticket}` : "with its Customer care ticket"}): final reading and bill, meter removal, deposit {r.details?.refund_as === "TRANSFER" ? `moved to ${r.details?.transfer_to ?? "another account"} (customer's code)` : "refund"}, then approval to close.</div>}
                  {r.kind === "INCIDENT" && ["METER_THEFT", "METER_DAMAGED"].includes(r.category) && <label className="f">Action<select value={f.action ?? "REPLACE"} onChange={(e) => setF({ ...f, action: e.target.value })}><option value="REPLACE">Raise meter replacement</option><option value="SERVICE">Send for servicing</option></select></label>}
                  {r.kind === "ADD_SERVICE" && <label className="f">Connection fee (KES)<input type="number" value={f.fee ?? ""} onChange={(e) => setF({ ...f, fee: e.target.value })} placeholder="standard fee" /></label>}
                  {r.kind === "TARIFF_REVIEW" && (d.data.tariff?.refund ?? 0) > 0 && <><label className="f">Deposit difference<select value={f.refund_as ?? r.details.refund_as ?? "OFFSET"} onChange={(e) => setF({ ...f, refund_as: e.target.value })}><option value="OFFSET">Set against the bill</option><option value="CASH">Cash refund</option></select></label>
                    {(f.refund_as ?? r.details.refund_as) === "CASH" && <label className="f">Pay to (M-Pesa / bank)<input value={f.pay_to ?? ""} onChange={(e) => setF({ ...f, pay_to: e.target.value, payee: d.data.account?.name })} /></label>}</>}
                  <label className="f" style={{ flex: 1, minWidth: 180 }}>Note<input value={f.note ?? ""} onChange={(e) => setF({ ...f, note: e.target.value })} /></label>
                  <button onClick={() => act(() => post(`/cis/requests/${r.ref}/approve`, f), (x) => x.status === "DONE" ? (x.message ?? "Done") : `Level ${x.level} of ${x.needed} approved`)}>Approve</button>
                  <button className="secondary" onClick={() => act(() => post(`/cis/requests/${r.ref}/reject`, f), () => "Rejected — customer informed")}>Reject</button>
                </div></div>}
            {can("customers", "edit") && <button className="ghost small" style={{ marginTop: 8 }} onClick={() => { const x = window.prompt("Why cancel?"); if (x) act(() => put(`/cis/requests/${r.ref}/cancel`, { reason: x }), () => "Cancelled"); }}>Cancel request</button>}
          </div>}

          <h3>Conversation</h3>
          <div className="thread">{d.data.notes.map((n: any) => <div key={n.id} className={`msg ${n.from_customer ? "" : "me"}`} style={n.internal ? { background: "#fff8db" } : undefined}>
            <div>{n.note}</div><small>{n.from_customer ? "Customer" : n.by_user}{n.internal ? " · internal note" : ""} · {dateTime(n.at)}</small></div>)}
            {!d.data.notes.length && <p className="muted">No messages.</p>}</div>
          {!closed && <div style={{ display: "flex", gap: 8, marginTop: 8, alignItems: "center" }}><input style={{ flex: 1 }} value={note} onChange={(e) => setNote(e.target.value)} placeholder={internal ? "Internal note (customer does not see it)" : "Reply to the customer (also sent by SMS)"} />
            <label className="check"><input type="checkbox" checked={internal} onChange={(e) => setInternal(e.target.checked)} /> internal</label>
            <button disabled={!note.trim()} onClick={() => act(() => post(`/cis/requests/${r.ref}/notes`, { note, internal }).then((x) => { setNote(""); return x; }), () => "Sent")}>Send</button></div>}
        </div>
        <div>
          <h3 style={{ marginTop: 0, marginBottom: 4 }}>Attachments</h3>
          <ul className="trail">{d.data.documents.map((x: any) => <li key={x.id}><a href={`/api/cis/documents/${x.id}`} target="_blank" rel="noreferrer">{lower(x.kind)}</a> · {x.filename}</li>)}{!d.data.documents.length && <li className="muted">none</li>}</ul>
          <h3 style={{ marginBottom: 4 }}>Approvals</h3>
          <ul className="trail">{d.data.approvals.map((x: any) => <li key={x.id}>Level {x.level} · <b>{lower(x.decision)}</b> by {x.by_user} · {dateTime(x.at)}</li>)}{!d.data.approvals.length && <li className="muted">none</li>}</ul>
          <h3 style={{ marginBottom: 4 }}>Trail</h3>
          <ul className="trail">{d.data.trail.map((t: any) => <li key={t.id}><b>{lower(t.action)}</b> by {t.by_user} · {dateTime(t.at)}</li>)}</ul>
        </div>
      </div>}
    </Modal>
  );
}
