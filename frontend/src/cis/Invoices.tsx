import { DataUpload, UploadedHistory } from "./Ledger";
import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { get, openTab, post, qs } from "../api";
import { ErrorBox, Loading, PageHeader, Tabs, useApi } from "../components/ui";
import { dateTime, month, n0, n2 } from "../format";
import { Icon } from "../icons";
import { useNotify } from "../notify";
import { Modal, Status, UserBox } from "./common";

export default function Invoices() {
  const [sp] = useSearchParams();
  const [tab, setTab] = useState("all");
  const [q, setQ] = useState("");
  const [kind, setKind] = useState("");
  const [period, setPeriod] = useState(sp.get("period") ?? "");
  const status = tab === "pending" ? "CANCEL_PENDING" : tab === "cancelled" ? "CANCELLED" : "";
  const list = useApi<any>(`/cis/invoices?${qs({ q, status, kind, period })}`, [q, status, kind, period]);
  const [open, setOpen] = useState<string | null>(null);
  const [create, setCreate] = useState(false);
  const rows = list.data?.rows ?? [];
  return (
    <>
      <PageHeader title="Invoices"
        sub="Periodic bills from the billing run and one-off charges. Cancellations need a second person's approval."
        actions={<><UserBox /><DataUpload dataset="sales" label="Upload invoices file" onDone={list.reload} /><button onClick={() => setCreate(true)}><Icon name="plus" size={15} /> New invoice</button></>} />
      <Tabs value={tab} onChange={setTab} tabs={[["all", "All invoices"], ["file", "Uploaded from the old system"], ["pending", `Cancellations to approve (${list.data?.cancel_pending ?? 0})`], ["cancelled", "Cancelled"]]} />
      {tab === "file" ? <><div className="toolbar"><label className="f">Search<input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Invoice or account" /></label></div>
        <UploadedHistory kind="invoices" q={q} /></> : <>
      <div className="toolbar">
        <label className="f">Search<input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Invoice, account or name" /></label>
        <label className="f">Kind<select value={kind} onChange={(e) => setKind(e.target.value)}><option value="">All</option><option value="PERIODIC">Periodic (billing run)</option><option value="MANUAL">Other charges</option></select></label>
        <label className="f">Month<input type="month" value={period.slice(0, 7)} onChange={(e) => setPeriod(e.target.value ? e.target.value + "-01" : "")} /></label>
      </div>
      <ErrorBox error={list.error} />
      <div className="card" style={{ padding: 0 }}><div className="tbl-wrap"><table>
        <thead><tr><th className="l">Invoice</th><th className="l">Date</th><th className="l">Account</th><th className="l">Customer</th><th className="l">Items</th><th>m³</th><th>Amount</th><th className="l">Status</th><th className="l">By</th></tr></thead>
        <tbody>{!list.data ? <tr><td colSpan={9}><Loading /></td></tr> : !rows.length ? <tr><td colSpan={9} className="muted">No invoices.</td></tr> : rows.map((r: any) => (
          <tr key={r.id} className="clickable" onClick={() => setOpen(r.invoice_no)}>
            <td className="l mono">{r.invoice_no}</td><td className="l">{r.inv_date}</td><td className="l mono">{r.acc_no ?? "–"}</td><td className="l">{r.name}</td>
            <td className="l small-note">{r.items}</td><td>{r.m3 !== null ? n2(r.m3) : ""}</td><td><b>{n2(r.amount)}</b></td><td className="l"><Status s={r.status} /></td>
            <td className="l small-note">{r.created_by}{r.cancel_requested_by ? <><br />cancel: {r.cancel_requested_by}</> : null}</td></tr>))}</tbody>
      </table></div>{rows.length >= 300 && <div className="small-note" style={{ padding: 10 }}>Latest 300 shown — search or filter for others.</div>}</div></>}
      {open && <InvoiceView no={open} onClose={() => setOpen(null)} onChanged={() => list.reload()} />}
      {create && <NewInvoice onClose={() => setCreate(false)} onDone={() => { setCreate(false); list.reload(); }} />}
    </>
  );
}

export function InvoiceView({ no, onClose, onChanged }: { no: string; onClose: () => void; onChanged: () => void }) {
  const notify = useNotify();
  const d = useApi<any>(`/cis/invoices/${no}`, [no]);
  const [reason, setReason] = useState("");
  const i = d.data?.invoice;
  const act = async (path: string, body: any, msg: string) => {
    try { await post(`/cis/invoices/${no}/${path}`, body); notify({ tone: "success", title: msg }); d.reload(); onChanged(); }
    catch (e: any) { notify({ tone: "error", title: "Not saved", text: e.message }); }
  };
  const rebill = async () => {
    try { const r = await post("/cis/rebill", { acc_no: i.acc_no, period: i.period }); notify({ tone: "success", title: `Re-billed: ${r.invoice_no}`, text: `KES ${n2(r.amount)}` }); onChanged(); }
    catch (e: any) { notify({ tone: "error", title: "Not re-billed", text: e.message }); }
  };
  return (
    <Modal title={<>Invoice {no} {i && <Status s={i.status} />}</>} onClose={onClose}>
      <ErrorBox error={d.error} />
      {!i ? <Loading /> : (
        <>
          <div className="grid g4" style={{ marginBottom: 10 }}>
            <div><div className="small-note">Customer</div><b>{i.name}</b><div className="small-note">{i.acc_no ? <Link to={`/cis/accounts/${i.acc_no}`}>{i.acc_no}</Link> : "non-customer"}</div></div>
            <div><div className="small-note">Date / period</div><b>{i.inv_date}</b><div className="small-note">{month(i.period)}</div></div>
            <div><div className="small-note">Basis</div><b>{(i.basis ?? i.kind).replace(/_/g, " ").toLowerCase()}</b><div className="small-note">{i.m3 !== null ? `${n2(i.m3)} m³` : ""}</div></div>
            <div><div className="small-note">Amount</div><b style={{ fontSize: 20 }}>KES {n2(i.amount)}</b></div>
          </div>
          <table><thead><tr><th className="l">#</th><th className="l">Item</th><th>Qty</th><th>Rate</th><th>Amount</th></tr></thead>
            <tbody>{d.data.lines.map((l: any) => <tr key={l.line}><td className="l">{l.line}</td><td className="l">{l.name}{l.description && l.description !== l.name ? ` — ${l.description}` : ""}</td><td>{n2(l.qty)}</td><td>{l.rate ? n2(l.rate) : ""}</td><td>{n2(l.amount)}</td></tr>)}</tbody></table>
          {d.data.reading && <p className="small-note">Reading {n0(d.data.reading.prev_rdg)} → {n0(d.data.reading.cur_rdg)} on {d.data.reading.rdg_date} by {d.data.reading.reader} ({d.data.reading.status.toLowerCase()}).</p>}
          {i.cancel_reason && <div className="callout warn">Cancellation {i.status === "CANCELLED" ? `approved by ${i.cancelled_by} (credit note ${i.credit_note_no})` : "requested"} — {i.cancel_reason} ({i.cancel_requested_by})</div>}
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginTop: 12, alignItems: "end" }}>
            <button className="secondary" onClick={() => openTab(`/cis/invoices/${no}/pdf`)}><Icon name="file" size={15} /> PDF</button>
            {i.status === "ISSUED" && <>
              <label className="f" style={{ flex: 1 }}>Reason for cancelling<input value={reason} onChange={(e) => setReason(e.target.value)} placeholder="e.g. misread meter; raised on the wrong account" /></label>
              <button className="secondary" disabled={!reason.trim()} onClick={() => act("cancel", { reason }, "Cancellation requested — another person must approve it")}>Request cancellation</button></>}
            {i.status === "CANCEL_PENDING" && <>
              <button onClick={() => act("cancel/decide", { approve: true }, "Invoice cancelled")}>Approve cancellation</button>
              <button className="secondary" onClick={() => act("cancel/decide", { approve: false }, "Cancellation rejected")}>Reject</button></>}
            {i.status === "CANCELLED" && i.kind === "PERIODIC" && i.acc_no && <button onClick={rebill}>Re-bill {month(i.period)} from the current reading decision</button>}
          </div>
          <h3 style={{ marginBottom: 4 }}>Trail</h3>
          <ul className="trail">{d.data.trail.map((t: any) => <li key={t.id}><b>{t.action.replace(/_/g, " ").toLowerCase()}</b> by {t.by_user} · {dateTime(t.at)}
            {t.detail?.reason ? ` — ${t.detail.reason}` : ""}{t.detail?.credit_note ? ` — credit note ${t.detail.credit_note}` : ""}</li>)}
            <li><b>issued</b> by {i.created_by} · {dateTime(i.created_at)}</li></ul>
        </>
      )}
    </Modal>
  );
}

function NewInvoice({ onClose, onDone }: { onClose: () => void; onDone: () => void }) {
  const notify = useNotify();
  const types = useApi<any[]>("/cis/bill-types");
  const [accs, setAccs] = useState("");
  const [customer, setCustomer] = useState("");
  const [note, setNote] = useState("");
  const [lines, setLines] = useState<any[]>([{ bill_type: "", qty: 1, rate: "", description: "" }]);
  const [busy, setBusy] = useState(false);
  const [opts, setOpts] = useState<Record<string, any>>({});     // tariff charges per bill type (for the first account)
  const manual = (types.data ?? []).filter((t) => !t.periodic && t.active);
  const accList = accs.split(/[\s,;]+/).map((x) => x.trim()).filter(Boolean);
  const total = lines.reduce((s, l) => s + Number(l.qty || 0) * Number(l.rate || 0), 0);
  const optKey = (bt: string) => `${bt}|${accList[0] ?? ""}`;
  const loadOpts = (bt: string) => { const k = optKey(bt); if (bt && !opts[k]) get(`/cis/charges/for-invoice?bill_type=${bt}&acc_no=${accList[0] ?? ""}`).then((r) => setOpts((o) => ({ ...o, [k]: r }))).catch(() => null); };
  const pick = (l: any, code: string) => {
    const c = (opts[optKey(l.bill_type)]?.charges ?? []).find((x: any) => x.code === code);
    if (!c) return { ...l, charge_code: "", rate: "", description: "" };
    return { ...l, charge_code: code, description: c.name, base_cost: "", rate: c.basis === "PERCENT_OF_COST" ? "" : c.amount };
  };
  const set = (k: number, f: string, v: any) => setLines(lines.map((l, i) => {
    if (i !== k) return l;
    let n = { ...l, [f]: v };
    if (f === "bill_type") {
      n = { ...n, charge_code: "", base_cost: "" }; loadOpts(v);
      const t = manual.find((x) => x.code === v); if (t?.default_amount && !l.rate) n.rate = t.default_amount;
    }
    if (f === "charge_code") n = pick(n, v);
    if (f === "base_cost") { const c = (opts[optKey(l.bill_type)]?.charges ?? []).find((x: any) => x.code === l.charge_code); if (c) n.rate = v ? Math.round(Number(v) * Number(c.percent)) / 100 : ""; }
    return n;
  }));
  const save = async () => {
    setBusy(true);
    try { const r = await post("/cis/invoices", { acc_nos: accList, customer: accList.length ? undefined : customer, note, lines });
      notify({ tone: "success", title: `${r.invoices.length} invoice(s) issued`, text: r.invoices.slice(0, 5).join(", ") + (r.invoices.length > 5 ? " …" : "") }); onDone(); }
    catch (e: any) { notify({ tone: "error", title: "Not issued", text: e.message }); }
    setBusy(false);
  };
  return (
    <Modal wide title="New invoice (other charges)" onClose={onClose}>
      <div className="form-grid" style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
        <label className="f">Account number(s) — one invoice each<textarea rows={3} value={accs} onChange={(e) => setAccs(e.target.value)} placeholder="10102128, 10100541 … paste a column from Excel for a bulk run" /></label>
        <label className="f">…or a non-customer's name<input value={customer} disabled={accList.length > 0} onChange={(e) => setCustomer(e.target.value)} placeholder="e.g. exhauster service for a walk-in client" /></label>
      </div>
      <table style={{ marginTop: 10 }}><thead><tr><th className="l">Bill type / tariff charge</th><th className="l">Description</th><th>Qty</th><th>Rate (KES)</th><th>Amount</th><th></th></tr></thead>
        <tbody>{lines.map((l, k) => { const o = opts[optKey(l.bill_type)]; const ch = (o?.charges ?? []).find((x: any) => x.code === l.charge_code);
          const off = ch && ch.basis !== "PERCENT_OF_COST" && l.rate !== "" && Math.abs(Number(l.rate) - Number(ch.amount)) > 0.005;
          return <tr key={k} style={{ verticalAlign: "top" }}>
          <td className="l"><select value={l.bill_type} onChange={(e) => set(k, "bill_type", e.target.value)}><option value="">Choose…</option>{manual.map((t) => <option key={t.code} value={t.code}>{t.name}</option>)}</select>
            {o?.charges?.length > 0 && <select value={l.charge_code ?? ""} onChange={(e) => set(k, "charge_code", e.target.value)} style={{ marginTop: 4, display: "block", maxWidth: 300 }}>
              <option value="">Tariff charge… ({o.charges.length})</option>
              {o.charges.map((c: any) => <option key={c.code} value={c.code}>{c.fits ? "" : "⚠ "}{c.name} — {c.basis === "PERCENT_OF_COST" ? `${c.percent}% of cost` : `KES ${Number(c.amount).toLocaleString()}${c.unit && c.unit !== "each" ? " / " + c.unit : ""}`}</option>)}</select>}
            {ch && <div className="small-note" style={{ maxWidth: 300, whiteSpace: "normal" }}>{ch.applies}{ch.fits ? "" : <b className="bad-text"> · not this account ({ch.why_not.join(", ")})</b>}{(ch.extras ?? []).length > 0 && <div className="bad-text">Also charge: {ch.extras.map((e: string) => ({ DOUBLE_DEPOSIT: "double the deposit", ESTIMATED_CONSUMPTION: "the estimated consumption", BACKDATE: "backdated bills from the cut-off" } as any)[e]).join("; ")}</div>}<div>{o.tariff.reference}</div></div>}</td>
          <td className="l"><input value={l.description} onChange={(e) => set(k, "description", e.target.value)} placeholder={off ? "Why a different amount? (required)" : ""} style={off && !l.description ? { borderColor: "var(--bad)" } : undefined} />
            {ch?.basis === "PERCENT_OF_COST" && <label className="f" style={{ marginTop: 4 }}>Cost it is {ch.percent}% of (KES)<input type="number" value={l.base_cost ?? ""} onChange={(e) => set(k, "base_cost", e.target.value)} /></label>}</td>
          <td><input type="number" value={l.qty} onChange={(e) => set(k, "qty", e.target.value)} style={{ width: 70 }} /></td>
          <td><input type="number" value={l.rate} onChange={(e) => set(k, "rate", e.target.value)} style={{ width: 110 }} /></td>
          <td>{n2(Number(l.qty || 0) * Number(l.rate || 0))}</td>
          <td>{lines.length > 1 && <button className="ghost small" onClick={() => setLines(lines.filter((_, i) => i !== k))}><Icon name="x" size={13} /></button>}</td></tr>; })}</tbody></table>
      <button className="ghost small" onClick={() => setLines([...lines, { bill_type: "", qty: 1, rate: "", description: "" }])}><Icon name="plus" size={13} /> Add a line</button>
      <label className="f" style={{ marginTop: 10 }}>Note<input value={note} onChange={(e) => setNote(e.target.value)} /></label>
      <div style={{ display: "flex", alignItems: "center", gap: 10, marginTop: 14 }}>
        <span className="muted">{accList.length > 1 ? `${accList.length} invoices × ` : ""}KES {n2(total)}</span><span className="spacer" style={{ flex: 1 }} />
        <button className="secondary" onClick={onClose}>Cancel</button>
        <button disabled={busy || !lines.every((l) => l.bill_type && Number(l.rate) > 0) || (!accList.length && !customer.trim())} onClick={save}>Issue {accList.length > 1 ? `${accList.length} invoices` : "invoice"}</button>
      </div>
    </Modal>
  );
}
