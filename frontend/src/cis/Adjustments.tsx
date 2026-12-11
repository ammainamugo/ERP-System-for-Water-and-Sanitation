import { DataUpload } from "./Ledger";
import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { get, openTab, post, put, qs } from "../api";
import { useAuth } from "../auth";
import { ErrorBox, Loading, PageHeader, Stat, useApi } from "../components/ui";
import { dateTime, n0, n2 } from "../format";
import { Icon } from "../icons";
import { useNotify } from "../notify";
import { Modal, UserBox } from "./common";
import { Att, DocPicker } from "./pickers";

const lower = (s?: string | null) => (s ?? "").replace(/_/g, " ").toLowerCase();
const PERIODIC = ["WATER", "SEWER", "LEVY", "METER_RENT"];
const MODES_FOR: Record<string, string[]> = { WATER: ["VOLUME", "AMOUNT"], SEWER: ["VOLUME", "HOUSES", "AMOUNT"], LEVY: ["AMOUNT"], METER_RENT: ["MONTHS", "AMOUNT"] };
const monthNow = () => new Date().toISOString().slice(0, 7);
const statusBadge = (a: any) => a.status === "PENDING" ? <span className="badge warn">approval {a.levels_done + 1} of {a.levels_needed}</span>
  : <span className={`badge ${a.status === "APPROVED" ? "ok" : a.status === "REVERSED" ? "info" : "bad"}`}>{lower(a.status)}</span>;

export default function Adjustments() {
  const { can } = useAuth();
  const [sp, setSp] = useSearchParams();
  const [status, setStatus] = useState("");
  const [kind, setKind] = useState("");
  const [category, setCategory] = useState("");
  const [q, setQ] = useState(sp.get("acc") ?? "");
  const d = useApi<any>(`/cis/adjustments?${qs({ status, kind, category, q })}`, [status, kind, category, q]);
  const [open, setOpen] = useState<number | null>(null);
  const [neu, setNeu] = useState<string | null>(sp.get("new") ? (sp.get("acc") ?? "") : null);
  const c = d.data?.counts ?? {};
  const t = d.data?.totals ?? {};
  const tabs: [string, string, number | undefined][] = [["", "All", undefined], ["PENDING_1", "Pending approval 1", c.PENDING_1], ["PENDING_2", "Pending approval 2", c.PENDING_2],
    ["APPROVED", "Approved", c.APPROVED], ["REJECTED", "Rejected", c.REJECTED], ["REVERSED", "Reversed", c.REVERSED], ["CANCELLED", "Withdrawn", c.CANCELLED]];
  return (
    <>
      <PageHeader title="Account adjustments" sub="Credit notes and debit notes with line items by bill type — water and sewer re-priced on the correct volume with the tariff of the month, levy following, meter rent by months, other charges against their invoices. Approved by different people, then numbered and posted to the account."
        actions={<><UserBox /><DataUpload dataset="adjustments" label="Upload adjustments file" /></>} />
      <div className="grid g4" style={{ marginBottom: 14 }}>
        <Stat label="Waiting for approval 1" value={n0(c.PENDING_1 ?? 0)} tone={c.PENDING_1 ? "warn" : undefined} onClick={() => setStatus("PENDING_1")} />
        <Stat label="Waiting for approval 2" value={n0(c.PENDING_2 ?? 0)} tone={c.PENDING_2 ? "warn" : undefined} onClick={() => setStatus("PENDING_2")} hint={`KES ${n0(t.pending)} pending in all`} />
        <Stat label="Credited this month" value={`KES ${n0(t.cr)}`} hint="approved credit notes" />
        <Stat label="Debited this month" value={`KES ${n0(t.dr)}`} hint="approved debit notes" />
      </div>
      <div className="pipeline">{tabs.map(([k, l, n]) => <button key={k} className={status === k ? "on" : ""} onClick={() => setStatus(k)}>{l}{n !== undefined && <b>{n0(n ?? 0)}</b>}</button>)}</div>
      <div className="toolbar">
        <label className="f">Search<input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Account, old account, name, ADJ / CN / DN number, particulars" style={{ minWidth: 320 }} /></label>
        <div className="seg">{[["", "Both"], ["CREDIT", "Credit notes"], ["DEBIT", "Debit notes"]].map(([k, l]) => <button key={k} className={kind === k ? "on" : ""} onClick={() => setKind(k)}>{l}</button>)}</div>
        <label className="f">Reason<select value={category} onChange={(e) => setCategory(e.target.value)}><option value="">All</option>{Object.entries(d.data?.categories ?? {}).map(([k, v]: any) => <option key={k} value={k}>{v}</option>)}<option value="REVERSAL">Reversal</option></select></label>
        <span className="spacer" />
        {can("adjustments", "add") && <button onClick={() => setNeu("")}><Icon name="plus" size={15} /> New adjustment</button>}
      </div>
      <ErrorBox error={d.error} />
      <div className="card" style={{ padding: 0 }}><div className="tbl-wrap"><table className="adj-table">
        <thead><tr><th className="l">Number</th><th className="l">Raised</th><th className="l">Status</th><th className="l">Name</th><th className="l">Account</th><th className="l">Old acc</th>
          <th className="l">Particulars</th><th className="l">Reason</th><th className="l">Bill types</th><th>Amount</th><th>DR / CR</th><th>Balance before</th><th>Balance after</th><th>Files</th></tr></thead>
        <tbody>{!d.data ? <tr><td colSpan={14}><Loading /></td></tr> : !d.data.rows.length ? <tr><td colSpan={14} className="muted">No adjustments here.</td></tr> : d.data.rows.map((a: any) => (
          <tr key={a.id} className={`clickable ${a.status === "APPROVED" ? "row-ok" : ""}`} onClick={() => setOpen(a.id)}>
            <td className="l mono">{a.doc_no ?? a.adj_no}{a.doc_no && <div className="small-note">{a.adj_no}</div>}</td>
            <td className="l small-note">{String(a.created_at).slice(0, 10)}<div>{a.created_by}</div></td>
            <td className="l">{statusBadge(a)}</td><td className="l"><b>{a.name}</b></td><td className="l mono">{a.acc_no}</td><td className="l mono small-note">{a.legacy_acc ?? ""}</td>
            <td className="l small-note ellipsis" title={a.particulars}>{a.particulars}</td>
            <td className="l small-note">{d.data.categories[a.category] ?? lower(a.category)}</td><td className="l small-note">{lower(a.bill_types)}</td>
            <td><b>{n2(a.kind === "CREDIT" ? -a.total : a.total)}</b></td><td><span className={`badge ${a.kind === "CREDIT" ? "ok" : "warn"}`}>{a.kind === "CREDIT" ? "CR" : "DR"}</span></td>
            <td>{a.balance_before != null ? n2(a.balance_before) : "–"}</td><td>{a.balance_after != null ? n2(a.balance_after) : "–"}</td><td>{a.docs || "–"}</td></tr>))}</tbody>
      </table></div></div>
      {open !== null && <View id={open} onClose={() => setOpen(null)} onChanged={d.reload} />}
      {neu !== null && <NewAdjustment acc={neu} onClose={() => { setNeu(null); if (sp.get("new")) setSp({}); }} onDone={(id) => { setNeu(null); d.reload(); setOpen(id); }} />}
    </>
  );
}

// ------------------------------------------------------------------ raising an adjustment
function NewAdjustment({ acc: acc0, onClose, onDone }: { acc: string; onClose: () => void; onDone: (id: number) => void }) {
  const notify = useNotify();
  const o = useApi<any>("/cis/adjustments/options");
  const kinds = useApi<any>("/cis/requests/settings");
  const [acc, setAcc] = useState(acc0);
  const [a, setA] = useState<any>(null);
  const [h, setH] = useState<any>({ kind: "CREDIT", category: "", ticket_ref: "", related_ref: "", particulars: "", remarks: "" });
  const [lines, setLines] = useState<any[]>([]);
  const [bills, setBills] = useState<Record<string, any>>({});
  const [invs, setInvs] = useState<Record<string, any[]>>({});
  const [res, setRes] = useState<any>(null);
  const [docs, setDocs] = useState<Att[]>([]);
  const [busy, setBusy] = useState(false);
  const look = async (no = acc) => {
    try { const r = await get(`/cis/accounts/${no.trim()}/overview`); setA(r); setLines([newLine()]); setRes(null); }
    catch (e: any) { setA(null); notify({ tone: "error", title: "Account not found", text: e.message }); }
  };
  useEffect(() => { if (acc0) look(acc0); }, []);
  const newLine = () => ({ bill_type: "WATER", period: monthNow(), mode: "VOLUME", billed_m3: "", correct_m3: "", follow: true, houses: "", months: 1, qty: 1, rate: "", invoice_no: "", description: "" });
  const accNo = a?.account?.acc_no;
  const loadBill = async (period: string) => {
    if (!accNo || !period || bills[period]) return bills[period];
    const b = await get(`/cis/adjustments/bill?acc_no=${accNo}&period=${period}-01`); setBills((x) => ({ ...x, [period]: b })); return b;
  };
  const loadInv = (bt: string) => { if (accNo && bt && !invs[bt]) get(`/cis/adjustments/invoices?acc_no=${accNo}&bill_type=${bt}`).then((r) => setInvs((x) => ({ ...x, [bt]: r }))); };
  const set = async (i: number, k: string, v: any) => {
    setRes(null);
    let n = { ...lines[i], [k]: v };
    if (k === "bill_type") { const modes = MODES_FOR[v] ?? ["AMOUNT"]; n.mode = modes[0]; n.invoice_no = ""; if (!PERIODIC.includes(v)) loadInv(v); }
    setLines((ls) => ls.map((x, j) => (j === i ? n : x)));
    if ((k === "period" || k === "bill_type" || k === "mode") && n.mode === "VOLUME" && n.period) {
      const b = await loadBill(n.period);
      if (b?.m3 != null && (n.billed_m3 === "" || k === "period")) setLines((ls) => ls.map((x, j) => (j === i ? { ...x, billed_m3: b.m3 } : x)));
    }
    if (k === "period" && PERIODIC.includes(n.bill_type)) loadBill(v);
  };
  const body = () => ({ acc_no: accNo, ...h, lines: lines.map((l) => ({ ...l, period: PERIODIC.includes(l.bill_type) ? `${l.period}-01` : (l.period ? `${l.period}-01` : null) })), documents: docs });
  const calc = async () => { try { setRes(await post("/cis/adjustments/calc", body())); } catch (e: any) { setRes(null); notify({ tone: "error", title: "Cannot work it out", text: e.message }); } };
  const save = async () => {
    setBusy(true);
    try { const r = await post("/cis/adjustments", body()); notify({ tone: "success", title: `${r.adj_no} raised — KES ${n2(r.total)}`, text: `Waiting for ${r.levels} approval${r.levels > 1 ? "s" : ""} by other people.` }); onDone(r.id); }
    catch (e: any) { notify({ tone: "error", title: "Not raised", text: e.message }); }
    setBusy(false);
  };
  const types: any[] = o.data?.bill_types ?? [];
  const btName = (c: string) => types.find((t) => t.code === c)?.name ?? lower(c);
  return (
    <Modal wide title="New account adjustment" onClose={onClose}>
      <div className="adj-form">
        <div className="form-grid" style={{ gridTemplateColumns: "minmax(0,1.2fr) minmax(0,1fr) minmax(0,1fr)" }}>
          <label className="f"><span>Account <span className="req">*</span></span><div style={{ display: "flex", gap: 6 }}><input value={acc} onChange={(e) => setAcc(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") look(); }} placeholder="Account number" />
            <button type="button" className="secondary" onClick={() => look()}><Icon name="search" size={14} /></button></div></label>
          <div className="f"><span>Note</span><div className="seg">{Object.entries(o.data?.kinds ?? {}).map(([k, v]: any) => <button key={k} type="button" className={h.kind === k ? "on" : ""} onClick={() => { setH({ ...h, kind: k }); setRes(null); }}>{v.split(" (")[0]}</button>)}</div></div>
          <label className="f"><span>Reason <span className="req">*</span></span><select value={h.category} onChange={(e) => setH({ ...h, category: e.target.value })}><option value="">Choose…</option>{Object.entries(o.data?.categories ?? {}).map(([k, v]: any) => <option key={k} value={k}>{v}</option>)}</select></label>
        </div>
        {a && <div className="existing-card" style={{ margin: "8px 0" }}><div><b>{a.account.acc_no}</b> · {a.account.name} <span className="badge">{a.account.status}</span> <span className="badge info">{lower(a.account.service)}</span> <span className="badge">{a.account.category}</span></div>
          <div className="small-note">{[a.account.zone, a.account.route, a.account.plot_no].filter(Boolean).join(" · ")} · balance <b>KES {n2(a.balance?.balance ?? 0)}</b> · <Link to={`/cis/accounts/${a.account.acc_no}`} target="_blank">open the account</Link></div></div>}
        {a && <>
          <div className="form-grid" style={{ gridTemplateColumns: "1fr 1fr 2fr" }}>
            <label className="f">Complaint / ticket<input value={h.ticket_ref} onChange={(e) => setH({ ...h, ticket_ref: e.target.value.toUpperCase() })} placeholder="SR2600019" /></label>
            <label className="f">Related invoice / adjustment<input value={h.related_ref} onChange={(e) => setH({ ...h, related_ref: e.target.value.toUpperCase() })} /></label>
            <label className="f">Remarks (internal)<input value={h.remarks} onChange={(e) => setH({ ...h, remarks: e.target.value })} /></label>
          </div>
          <h3 style={{ margin: "12px 0 4px" }}>Line items</h3>
          <div className="adj-lines">{lines.map((l, i) => { const b = bills[l.period]; const modes = MODES_FOR[l.bill_type] ?? ["AMOUNT"]; const periodic = PERIODIC.includes(l.bill_type);
            return <div key={i} className="adj-line">
              <span className="num">{i + 1}</span>
              <label className="f">Bill type<select value={l.bill_type} onChange={(e) => set(i, "bill_type", e.target.value)}>
                <optgroup label="Monthly bill">{types.filter((t) => t.periodic).map((t) => <option key={t.code} value={t.code}>{t.name}</option>)}</optgroup>
                <optgroup label="Other charges">{types.filter((t) => !t.periodic).map((t) => <option key={t.code} value={t.code}>{t.name}</option>)}</optgroup></select></label>
              <label className="f">Month affected<input type="month" value={l.period ?? ""} onChange={(e) => set(i, "period", e.target.value)} /></label>
              <label className="f">Worked out<select value={l.mode} onChange={(e) => set(i, "mode", e.target.value)}>{modes.map((m) => <option key={m} value={m}>{o.data?.modes?.[m] ?? m}</option>)}</select></label>
              {l.mode === "VOLUME" && <><label className="f">Billed m³<input type="number" value={l.billed_m3} onChange={(e) => set(i, "billed_m3", e.target.value)} /></label>
                <label className="f">Correct m³<input type="number" value={l.correct_m3} onChange={(e) => set(i, "correct_m3", e.target.value)} /></label>
                {l.bill_type === "WATER" && <label className="check" style={{ alignSelf: "end" }}><input type="checkbox" checked={l.follow} onChange={(e) => set(i, "follow", e.target.checked)} /> Sewer & levy follow</label>}</>}
              {l.mode === "HOUSES" && <><label className="f">Houses<input type="number" value={l.houses} onChange={(e) => set(i, "houses", e.target.value)} /></label>
                <label className="f">Months<input type="number" value={l.months} onChange={(e) => set(i, "months", e.target.value)} /></label></>}
              {l.mode === "MONTHS" && <><label className="f">Months<input type="number" value={l.months} onChange={(e) => set(i, "months", e.target.value)} /></label>
                <label className="f">Per month (KES)<input type="number" value={l.rate} onChange={(e) => set(i, "rate", e.target.value)} placeholder={a.account.meter_rent ? String(a.account.meter_rent) : ""} /></label></>}
              {l.mode === "AMOUNT" && <>{!periodic && <label className="f">Against invoice<select value={l.invoice_no} onChange={(e) => set(i, "invoice_no", e.target.value)}><option value="">– none</option>
                  {(invs[l.bill_type] ?? []).map((v: any) => <option key={v.invoice_no} value={v.invoice_no}>{v.invoice_no} · {v.inv_date} · KES {n0(v.amount)}{h.kind === "CREDIT" ? ` (open ${n0(v.open)})` : ""}</option>)}</select></label>}
                <label className="f">Qty<input type="number" value={l.qty} onChange={(e) => set(i, "qty", e.target.value)} style={{ width: 70 }} /></label>
                <label className="f">Amount (KES)<input type="number" value={l.rate} onChange={(e) => set(i, "rate", e.target.value)} /></label></>}
              <label className="f" style={{ flex: "1 1 200px" }}>Description (optional)<input value={l.description} onChange={(e) => set(i, "description", e.target.value)} /></label>
              {lines.length > 1 && <button type="button" className="ghost small" onClick={() => { setLines(lines.filter((_, j) => j !== i)); setRes(null); }}><Icon name="x" size={13} /></button>}
              {periodic && b && <div className="small-note bill-hint">Billed {l.period}: {b.source ? <>{b.m3 != null ? `${n0(b.m3)} m³ · ` : ""}water {n0(b.water)} · sewer {n0(b.sewer)} · levy {n0(b.levy)}{b.meter_rent ? ` · meter rent ${n0(b.meter_rent)}` : ""} ({b.source === "BILLING" ? b.invoice_no : "billing listing"})</> : "no bill found for this month"}</div>}
            </div>; })}</div>
          <button type="button" className="ghost small" onClick={() => { setLines([...lines, newLine()]); setRes(null); }}><Icon name="plus" size={13} /> Add a line</button>
          <div className="form-grid" style={{ gridTemplateColumns: "1fr 1fr", marginTop: 10 }}>
            <label className="f"><span>Particulars (printed on the note) <span className="req">*</span></span><textarea rows={3} value={h.particulars} onChange={(e) => setH({ ...h, particulars: e.target.value })} placeholder="e.g. Meter tested 30% fast (report MT-221); Aug–Oct 2026 re-billed on the corrected volumes" /></label>
            <div><span className="small-note">Supporting documents (meter test report, photos, letter)</span>{kinds.data && <DocPicker kinds={kinds.data.document_kinds} value={docs} onChange={setDocs} allowed={["SUPPORT", "PHOTO", "OTHER"]} />}</div>
          </div>
          {res && <div className="card adj-result">
            <table><thead><tr><th className="l">Bill type</th><th className="l">Month</th><th className="l">Details</th><th>Qty</th><th>Amount (KES)</th></tr></thead>
              <tbody>{res.lines.map((l: any, i: number) => <tr key={i} className={l.auto ? "auto" : ""}><td className="l">{btName(l.bill_type)}{l.auto && <span className="badge info" style={{ marginLeft: 6 }}>follows</span>}</td><td className="l">{l.period?.slice(0, 7) ?? "–"}</td>
                <td className="l small-note">{l.description}{l.invoice_no ? ` · ${l.invoice_no}` : ""}</td><td>{l.qty != null ? n2(l.qty) : ""}</td><td><b>{n2(l.amount)}</b></td></tr>)}
                <tr className="grp"><td className="l" colSpan={4}><b>Total {h.kind === "CREDIT" ? "credit" : "debit"}</b></td><td><b>{n2(res.total)}</b></td></tr></tbody></table>
            <div className="kpi-inline" style={{ marginTop: 8 }}><span>Balance now <b>KES {n2(res.balance_before)}</b></span><span>After approval <b>KES {n2(res.balance_after)}</b></span>
              <span>Approvals needed <b>{o.data?.levels}</b></span>{res.notes.map((n: string) => <span key={n} className="bad-text">{n}</span>)}</div></div>}
        </>}
      </div>
      <div style={{ display: "flex", gap: 8, justifyContent: "flex-end", marginTop: 12 }}>
        <button className="secondary" onClick={onClose}>Cancel</button>
        <button className="secondary" disabled={!a || !lines.length} onClick={calc}>Work it out</button>
        <button disabled={!res || busy || !h.category || !h.particulars.trim()} onClick={save}>Raise {h.kind === "CREDIT" ? "credit" : "debit"} note for approval</button>
      </div>
    </Modal>
  );
}

// ------------------------------------------------------------------ one adjustment
function View({ id, onClose, onChanged }: { id: number; onClose: () => void; onChanged: () => void }) {
  const notify = useNotify();
  const { can, me } = useAuth();
  const d = useApi<any>(`/cis/adjustments/${id}`, [id]);
  const [note, setNote] = useState("");
  const [prev, setPrev] = useState<any[] | null>(null);
  const h = d.data?.adjustment;
  const act = async (fn: () => Promise<any>, msg: (r: any) => string) => { try { const r = await fn(); notify({ tone: "success", title: msg(r) }); setNote(""); d.reload(); onChanged(); } catch (e: any) { notify({ tone: "error", title: "Not done", text: e.message }); } };
  const mine = h && me && h.created_by.toLowerCase() === me.username.toLowerCase();
  const approvedByMe = d.data?.approvals?.some((x: any) => x.decision === "APPROVED" && x.by_user.toLowerCase() === me?.username?.toLowerCase());
  return (
    <Modal wide title={h ? <>{h.doc_no ?? h.adj_no} · {h.kind === "CREDIT" ? "Credit note" : "Debit note"} {statusBadge(h)}</> : "Adjustment"} onClose={onClose}>
      <ErrorBox error={d.error} />
      {!h ? <Loading /> : <div className="grid" style={{ gridTemplateColumns: "minmax(0,1.5fr) minmax(0,1fr)", gap: 16 }}>
        <div>
          <table className="kv-wrap"><tbody>{[["Account", <span key="a"><Link to={`/cis/accounts/${h.acc_no}`}>{h.acc_no}</Link> · {d.data.account.name}{d.data.account.legacy_acc ? ` · old ${d.data.account.legacy_acc}` : ""} · {lower(d.data.account.service)} · {d.data.account.category}</span>],
            ["Reason", d.data.categories[h.category] ?? lower(h.category)], ["Particulars", h.particulars], ...(h.remarks ? [["Remarks", h.remarks]] : []),
            ...(h.ticket_ref ? [["Ticket", <Link key="t" to={`/cis/requests?q=${h.ticket_ref}`}>{h.ticket_ref}</Link>]] : []), ...(h.related_ref ? [["Related", h.related_ref]] : []),
            ...(d.data.original ? [["Reverses", `${d.data.original.doc_no} (${lower(d.data.original.status)})`]] : []),
            ...(d.data.reversal ? [["Reversed by", `${d.data.reversal.doc_no ?? d.data.reversal.adj_no} (${lower(d.data.reversal.status)})`]] : []),
            ["Raised", `${dateTime(h.created_at)} by ${h.created_by}`],
            ["Balance", h.balance_before != null ? `KES ${n2(h.balance_before)} → ${n2(h.balance_after)} (now ${n2(d.data.balance_now)})` : `now KES ${n2(d.data.balance_now)} → ${n2(d.data.balance_now + (h.kind === "CREDIT" ? -h.total : +h.total))} once approved`]]
            .map(([k, v]: any) => <tr key={k}><td className="l muted" style={{ width: 110 }}>{k}</td><td className="l">{v}</td></tr>)}</tbody></table>
          <table style={{ marginTop: 10 }}><thead><tr><th className="l">#</th><th className="l">Bill type</th><th className="l">Month</th><th className="l">Details</th><th>Amount (KES)</th></tr></thead>
            <tbody>{d.data.lines.map((l: any) => <tr key={l.line}><td className="l">{l.line}</td><td className="l">{lower(l.bill_type)}{l.auto && <span className="badge info" style={{ marginLeft: 6 }}>follows</span>}</td><td className="l">{l.period?.slice(0, 7) ?? "–"}</td>
              <td className="l small-note" style={{ whiteSpace: "normal" }}>{l.description}{l.invoice_no ? ` · ${l.invoice_no}` : ""}</td><td>{n2(l.amount)}</td></tr>)}
              <tr className="grp"><td className="l" colSpan={4}><b>Total {h.kind === "CREDIT" ? "credited" : "debited"}</b></td><td><b>{n2(h.total)}</b></td></tr></tbody></table>
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginTop: 12, alignItems: "end" }}>
            {h.status === "PENDING" && can("adjustments", "approve") && !mine && !approvedByMe && <>
              <label className="f" style={{ flex: 1, minWidth: 220 }}>Your remarks<input value={note} onChange={(e) => setNote(e.target.value)} /></label>
              <button onClick={() => act(() => post(`/cis/adjustments/${id}/approve`, { note }), (r) => r.status === "APPROVED" ? `Approved — ${r.doc_no} posted; balance KES ${n2(r.balance_after)}` : `Level ${r.level} of ${r.needed} approved`)}>Approve (level {h.levels_done + 1} of {h.levels_needed})</button>
              <button className="secondary" onClick={() => act(() => post(`/cis/adjustments/${id}/reject`, { note }), () => "Rejected")}>Reject</button></>}
            {h.status === "PENDING" && mine && <button className="ghost" onClick={() => { const r = window.prompt("Why withdraw it?"); if (r) act(() => put(`/cis/adjustments/${id}/cancel`, { reason: r }), () => "Withdrawn"); }}>Withdraw</button>}
            {h.status === "APPROVED" && !d.data.reversal && can("adjustments", "add") && <button className="secondary" onClick={() => { const r = window.prompt("Why reverse it? (the opposite note is raised for approval)"); if (r) act(() => post(`/cis/adjustments/${id}/reverse`, { reason: r }), (x) => `Reversal ${x.adj_no} raised for approval`); }}>Reverse</button>}
            <button className="secondary" onClick={() => openTab(`/cis/adjustments/${id}/pdf`)}><Icon name="printer" size={14} /> {h.status === "APPROVED" ? (h.kind === "CREDIT" ? "Credit note" : "Debit note") : "Draft"} PDF</button>
          </div>
        </div>
        <div>
          <h3 style={{ marginBottom: 4 }}>Approvals ({h.levels_done} of {h.levels_needed})</h3>
          <ul className="trail">{d.data.approvals.map((x: any, i: number) => <li key={i}>Level {x.level} · <b>{lower(x.decision)}</b> by {x.by_user} · {dateTime(x.at)}{x.note ? ` — ${x.note}` : ""}</li>)}{!d.data.approvals.length && <li className="muted">none yet</li>}</ul>
          <h3 style={{ marginBottom: 4 }}>Files</h3>
          <ul className="trail">{d.data.documents.map((x: any) => <li key={x.id}><a href={`/api/cis/documents/${x.id}`} target="_blank" rel="noreferrer">{x.filename ?? lower(x.kind)}</a> · {x.uploaded_by}</li>)}{!d.data.documents.length && <li className="muted">none</li>}</ul>
          <h3 style={{ marginBottom: 4 }}>History</h3>
          <ul className="trail">{d.data.trail.map((t: any) => <li key={t.id}><b>{lower(t.action)}</b> by {t.by_user} · {dateTime(t.at)}</li>)}</ul>
          <button className="ghost small" onClick={() => get(`/cis/adjustments/previous?acc_no=${h.acc_no}`).then(setPrev)}>Previous system adjustments of this account</button>
          {prev && <div className="tbl-wrap" style={{ maxHeight: 220 }}><table><tbody>{prev.map((p: any) => <tr key={p.id}><td className="l small-note">{p.adj_date ?? p.period}</td><td><span className={`badge ${p.adj_type === "CR" ? "ok" : "warn"}`}>{p.adj_type}</span></td><td>{n2(p.amount)}</td><td className="l small-note" style={{ whiteSpace: "normal" }}>{p.particulars}</td></tr>)}
            {!prev.length && <tr><td className="muted">none</td></tr>}</tbody></table></div>}
        </div>
      </div>}
    </Modal>
  );
}
