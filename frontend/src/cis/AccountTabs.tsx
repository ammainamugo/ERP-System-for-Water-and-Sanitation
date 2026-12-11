import { useEffect, useMemo, useRef, useState } from "react";
import { SewerBasisCard } from "./SewerWorks";
import { Link } from "react-router-dom";
import { get, post, put, qs } from "../api";
import { useAuth } from "../auth";
import { Loading, useApi } from "../components/ui";
import { useDebounced } from "../components/table";
import { dateTime, kes, month, n0, n2 } from "../format";
import { Icon } from "../icons";
import { useNotify } from "../notify";
import { Flags, Modal, Status } from "./common";
import MapView from "./MapView";
import { googleSatellite, googleStreetView } from "./geo";
import { ReadingStatus } from "./Readings";

const ORIGIN: Record<string, [string, string]> = {
  LISTING: ["billing report", "Uploaded billing report (before go-live)"], READINGS: ["meter reading", "Captured in the meter reading module"],
  BILLING: ["billing run", "Issued by this system"], RECEIPTS: ["receipt", "Receipted in this system"],
};
export const Origin = ({ o }: { o: string }) => <span className={`origin o-${o.toLowerCase()}`} title={ORIGIN[o]?.[1]}>{ORIGIN[o]?.[0] ?? o.toLowerCase()}</span>;
const pdfUrl = (acc: string, p: Record<string, any>) => `/api/cis/accounts/${acc}/pdf?${qs(p)}`;
const lower = (s?: string | null) => (s ?? "").replace(/_/g, " ").toLowerCase();

function useTab<T = any>(acc: string, tab: string) { return useApi<T>(`/cis/accounts/${acc}/${tab}`, [acc]); }

/* ------------------------------------------------------------------ search / filter for every tab */
type Flt = { q: string; from: string; to: string };
const NOF: Flt = { q: "", from: "", to: "" };
/** Rows matching the words typed (all of them, anywhere in the row's text) and the month range. */
function useFilter<T>(rows: T[] | undefined | null, text: (r: T) => (string | number | null | undefined)[], when?: (r: T) => string | null | undefined) {
  const [f, setF] = useState<Flt>(NOF);
  const dq = useDebounced(f.q, 200);
  const out = useMemo(() => {
    const words = dq.toLowerCase().split(/\s+/).filter(Boolean);
    return (rows ?? []).filter((r) => {
      if (when && (f.from || f.to)) {
        const m = String(when(r) ?? "").slice(0, 7);
        if (!m || (f.from && m < f.from) || (f.to && m > f.to)) return false;
      }
      if (!words.length) return true;
      const hay = text(r).map((x) => (x == null ? "" : String(x))).join(" ").toLowerCase();
      return words.every((w) => hay.includes(w));
    });
  }, [rows, dq, f.from, f.to]);
  return { f, setF, rows: out };
}

function toCsv(rows: any[], name: string) {
  if (!rows.length) return;
  const cols = Object.keys(rows[0]).filter((k) => typeof rows[0][k] !== "object" || rows[0][k] === null);
  const esc = (v: any) => { const t = v == null ? "" : String(v); return /[",\n]/.test(t) ? `"${t.replace(/"/g, '""')}"` : t; };
  const blob = new Blob([[cols.join(","), ...rows.map((r) => cols.map((c) => esc(r[c])).join(","))].join("\n")], { type: "text/csv" });
  const a = document.createElement("a"); a.href = URL.createObjectURL(blob); a.download = `${name}.csv`; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 2000);
}

/** Search box, month range, result count, clear and export. */
export function FilterBar({ flt, placeholder, total, shown, months = true, children, csv }: {
  flt: { f: Flt; setF: (f: Flt) => void }; placeholder: string; total: number; shown: number; months?: boolean; children?: any; csv?: () => void;
}) {
  const { f, setF } = flt;
  const on = !!(f.q || f.from || f.to);
  return (
    <div className="filter-bar">
      <input type="search" value={f.q} placeholder={placeholder} onChange={(e) => setF({ ...f, q: e.target.value })} />
      {months && <><label className="mrange">From<input type="month" value={f.from} onChange={(e) => setF({ ...f, from: e.target.value })} /></label>
        <label className="mrange">To<input type="month" value={f.to} onChange={(e) => setF({ ...f, to: e.target.value })} /></label></>}
      {children}
      <span className="spacer" />
      <span className="small-note">{on ? <><b>{n0(shown)}</b> of {n0(total)}</> : `${n0(total)} row(s)`}</span>
      {on && <button className="ghost small" onClick={() => setF(NOF)}>Clear</button>}
      {csv && <button className="ghost small" title="Download what is shown as CSV" onClick={csv}><Icon name="download" size={14} /> CSV</button>}
    </div>
  );
}
const Empty = ({ children }: { children: any }) => <div className="empty-state"><Icon name="info" size={18} /> {children}</div>;

/** Print a PDF without leaving the page. */
export function printPdf(url: string) {
  const f = document.createElement("iframe");
  f.style.cssText = "position:fixed;right:0;bottom:0;width:0;height:0;border:0";
  f.src = url;
  f.onload = () => { try { f.contentWindow?.focus(); f.contentWindow?.print(); } catch { window.open(url, "_blank"); } setTimeout(() => f.remove(), 60000); };
  document.body.appendChild(f);
}

/* ------------------------------------------------------------------ documents: view, print, download */
export function DocMenu({ acc, periods }: { acc: string; periods: string[] }) {
  const [open, setOpen] = useState(false);
  const [kind, setKind] = useState("BILL");
  const [period, setPeriod] = useState(periods[0] ?? "");
  const today = new Date().toISOString().slice(0, 10);
  const [start, setStart] = useState(() => { const d = new Date(); d.setFullYear(d.getFullYear() - 1); return d.toISOString().slice(0, 10); });
  const [end, setEnd] = useState(today);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => { if (!period && periods[0]) setPeriod(periods[0]); }, [periods.join()]);
  useEffect(() => { const h = (e: MouseEvent) => { if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false); }; document.addEventListener("mousedown", h); return () => document.removeEventListener("mousedown", h); }, []);
  const p = kind === "BILL" ? { kind, period } : { kind, start, end };
  return (
    <div className="menu-wrap" ref={ref}>
      <button className="secondary" onClick={() => setOpen(!open)}><Icon name="file" size={15} /> Documents <span className="caret">▾</span></button>
      {open && <div className="menu-pop doc-pop">
        <div className="seg">{[["BILL", "Bill"], ["STATEMENT", "Statement"], ["LEDGER", "Ledger"]].map(([k, l]) => <button key={k} className={kind === k ? "on" : ""} onClick={() => setKind(k)}>{l}</button>)}</div>
        {kind === "BILL" ? <label className="f">Month<select value={period} onChange={(e) => setPeriod(e.target.value)}>{periods.map((x) => <option key={x} value={x}>{month(x)}</option>)}</select></label>
          : <div className="form-grid" style={{ gridTemplateColumns: "1fr 1fr" }}><label className="f">From<input type="date" value={start} onChange={(e) => setStart(e.target.value)} /></label>
            <label className="f">To<input type="date" value={end} onChange={(e) => setEnd(e.target.value)} /></label></div>}
        <div className="doc-acts">
          <a className="btn ghost" href={pdfUrl(acc, p)} target="_blank" rel="noreferrer"><Icon name="eye" size={15} /> View</a>
          <button className="ghost" onClick={() => printPdf(pdfUrl(acc, p))}><Icon name="printer" size={15} /> Print</button>
          <a className="btn ghost" href={pdfUrl(acc, { ...p, download: true })}><Icon name="download" size={15} /> Download</a>
        </div>
      </div>}
    </div>
  );
}

/* ------------------------------------------------------------------ send by SMS / WhatsApp / email / app */
const CH: [string, string, string][] = [["SMS", "SMS", "message"], ["WHATSAPP", "WhatsApp", "message"], ["EMAIL", "Email", "mail"], ["APP", "Mobile app", "bell"]];
export function SendModal({ acc, onClose, onSent }: { acc: string; onClose: () => void; onSent?: () => void }) {
  const notify = useNotify();
  const o = useApi<any>(`/cis/accounts/${acc}/send/options`, [acc]);
  const [f, setF] = useState<any>({ kind: "BILL", period: "", start: "", end: "", channels: ["SMS"], message: "", phone: "", email: "" });
  const [busy, setBusy] = useState(false);
  const [res, setRes] = useState<any>(null);
  useEffect(() => { if (o.data && !f.period) setF((x: any) => ({ ...x, period: o.data.periods[0] ?? "" })); }, [o.data]);
  if (!o.data) return <Modal title="Send to customer" onClose={onClose}><Loading /></Modal>;
  const a = o.data.account, cfg = o.data.configured;
  const tog = (c: string) => setF({ ...f, channels: f.channels.includes(c) ? f.channels.filter((x: string) => x !== c) : [...f.channels, c] });
  const to: Record<string, string> = { SMS: f.phone || a.mobile || "no mobile", WHATSAPP: f.phone || a.mobile || "no mobile", EMAIL: f.email || a.email || "no email",
    APP: o.data.app_users.length ? `${o.data.app_users.length} app user(s), ${o.data.app_users.reduce((s: number, u: any) => s + Number(u.devices), 0)} device(s)` : "not on the app" };
  const send = async () => {
    setBusy(true);
    try {
      const doc = f.kind === "NONE" ? { kind: "NONE" } : f.kind === "BILL" ? { kind: "BILL", period: f.period } : { kind: f.kind, start: f.start || undefined, end: f.end || undefined };
      const r = await post(`/cis/accounts/${acc}/send`, { channels: f.channels, doc, message: f.message || undefined, phone: f.phone || undefined, email: f.email || undefined });
      setRes(r); onSent?.();
      const ok = r.results.filter((x: any) => ["SENT", "QUEUED"].includes(x.status)).length;
      notify({ tone: ok ? "success" : "warning", title: ok ? `Sent on ${ok} channel(s)` : "Not sent automatically — see the results" });
    } catch (e: any) { notify({ tone: "error", title: "Not sent", text: e.message }); }
    setBusy(false);
  };
  return (
    <Modal wide title={<>Send to {a.name} <span className="mono small-note">{a.acc_no}</span></>} onClose={onClose}>
      {!res ? <div className="send-grid">
        <section>
          <b className="lbl-b">What to send</b>
          <div className="seg wrap">{Object.entries(o.data.doc_kinds).map(([k, l]: any) => <button key={k} className={f.kind === k ? "on" : ""} onClick={() => setF({ ...f, kind: k })}>{l}</button>)}</div>
          {f.kind === "BILL" && <label className="f">Bill for<select value={f.period} onChange={(e) => setF({ ...f, period: e.target.value })}>{o.data.periods.map((x: string) => <option key={x} value={x}>{month(x)}</option>)}</select></label>}
          {["STATEMENT", "LEDGER"].includes(f.kind) && <div className="form-grid" style={{ gridTemplateColumns: "1fr 1fr" }}>
            <label className="f">From<input type="date" value={f.start} onChange={(e) => setF({ ...f, start: e.target.value })} placeholder="12 months ago" /></label>
            <label className="f">To<input type="date" value={f.end} onChange={(e) => setF({ ...f, end: e.target.value })} /></label></div>}
          {f.kind !== "NONE" && <p className="small-note">The customer gets a secure link to the PDF (valid 14 days, opens without signing in). Email also attaches the PDF.</p>}
          <label className="f" style={{ marginTop: 8 }}>Message {f.kind !== "NONE" && <span className="small-note">(leave empty for the standard text with the link, balance and paybill)</span>}
            <textarea rows={4} value={f.message} onChange={(e) => setF({ ...f, message: e.target.value })} placeholder={f.kind === "NONE" ? "Type the message" : "Dear …, your water bill for … is ready: <link>. Balance KES …. Pay via M-Pesa Paybill …"} /></label>
        </section>
        <section>
          <b className="lbl-b">Send by</b>
          <div className="ch-list">{CH.map(([k, l, ic]) => <label key={k} className={`ch ${f.channels.includes(k) ? "on" : ""}`}>
            <input type="checkbox" checked={f.channels.includes(k)} onChange={() => tog(k)} />
            <Icon name={ic} size={16} /><span><b>{l}</b><small>{to[k]}</small></span>
            <span className={`badge ${cfg[k] ? "ok" : "warn"}`}>{cfg[k] ? "connected" : k === "WHATSAPP" ? "send from WhatsApp" : "not set up"}</span></label>)}</div>
          <div className="form-grid" style={{ gridTemplateColumns: "1fr 1fr", marginTop: 8 }}>
            <label className="f">Other mobile<input value={f.phone} onChange={(e) => setF({ ...f, phone: e.target.value })} placeholder={a.mobile ?? ""} /></label>
            <label className="f">Other email<input value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })} placeholder={a.email ?? ""} /></label>
          </div>
        </section>
      </div> : <div>
        <ul className="send-res">{res.results.map((r: any, i: number) => <li key={i}>
          <span className={`badge ${["SENT", "QUEUED"].includes(r.status) ? "ok" : r.status === "MANUAL" ? "info" : r.status === "NOT_CONFIGURED" ? "warn" : "bad"}`}>{lower(r.status)}</span>
          <b>{CH.find((c) => c[0] === r.channel)?.[1]}</b> <span className="small-note">{r.to ?? ""}</span> {r.error && <span className="small-note">— {r.error}</span>}
          {r.open && <a className="btn small" href={r.open} target="_blank" rel="noreferrer" style={{ marginLeft: 8 }}>Open WhatsApp</a>}</li>)}</ul>
        <div className="callout info small"><b>Message:</b> {res.text}</div>
        {res.link && <p className="small-note">Link: <a href={res.link} target="_blank" rel="noreferrer">{res.link.slice(0, 80)}…</a></p>}
      </div>}
      <div className="modal-actions">
        <button className="ghost" onClick={onClose}>{res ? "Close" : "Cancel"}</button>
        {!res && <button disabled={busy || !f.channels.length || (f.kind === "NONE" && !f.message.trim())} onClick={send}><Icon name="send" size={15} /> Send</button>}
      </div>
    </Modal>
  );
}

/* ------------------------------------------------------------------ tabs */
export function ReadingsTab({ acc }: { acc: string }) {
  const d = useTab<any[]>(acc, "readings");
  const [photo, setPhoto] = useState<any>(null);
  const [src, setSrc] = useState("");
  const base = useMemo(() => (d.data ?? []).filter((r) => !src || r.origin === src), [d.data, src]);
  const flt = useFilter(base, (r: any) => [month(r.period), r.period, r.method, r.status, r.reader, r.note, r.exception_code, (r.flags ?? []).join(" "), r.cur_rdg, r.bill_type], (r: any) => r.period);
  if (!d.data) return <Loading />;
  return (
    <div className="card" style={{ padding: 0 }}>
      <FilterBar flt={flt} placeholder="Search: month, method, reason, reader, status…" total={base.length} shown={flt.rows.length} csv={() => toCsv(flt.rows, `readings_${acc}`)}>
        <div className="seg">{[["", "All"], ["READINGS", "Meter reading"], ["LISTING", "Billing reports"]].map(([k, l]) => <button key={k} className={src === k ? "on" : ""} onClick={() => setSrc(k)}>{l}</button>)}</div>
      </FilterBar>
      <div className="tbl-wrap"><table className="rows">
      <thead><tr><th className="l">Month</th><th>Previous</th><th>Current</th><th>m³</th><th>Expected</th><th className="l">Method</th><th className="l">Reasons / remark</th>
        <th className="l">Status</th><th className="l">Reader · date</th><th className="l">Source</th><th className="l">Photo</th></tr></thead>
      <tbody>{flt.rows.length === 0 ? <tr><td colSpan={11} className="empty">{d.data.length ? "No reading matches." : "No readings yet."}</td></tr> : flt.rows.map((r: any, i: number) => (
        <tr key={r.id ?? `l${i}`} className={r.origin === "READINGS" ? `st-${["OK", "ACCEPTED", "CORRECTED", "ESTIMATE", "SERVICE"].includes(r.status) ? "active" : ["FLAGGED", "REREAD"].includes(r.status) ? "pending" : "cancelled"}` : ""}>
          <td className="l"><b>{month(r.period)}</b>{r.bill_type === "FINAL" && <span className="badge bad" style={{ marginLeft: 4 }}>final</span>}</td>
          <td>{n0(r.prev_rdg)}</td><td>{r.cur_rdg == null ? <span className="muted">{lower(r.exception_code) || "–"}</span> : n0(r.cur_rdg)}</td>
          <td><b>{n0(r.consumption ?? r.billed_m3)}</b></td><td>{r.expected != null ? n2(r.expected) : ""}</td>
          <td className="l"><span className="badge">{lower(r.method) || "–"}</span></td>
          <td className="l">{r.flags?.length ? <Flags flags={r.flags} /> : null}<div className="cell-sub">{r.note ?? r.decision_note ?? r.cancel_reason ?? ""}</div></td>
          <td className="l">{r.origin === "READINGS" ? <ReadingStatus s={r.status} /> : <span className="badge">billed</span>}</td>
          <td className="l small-note">{r.reader ?? ""}<br />{r.rdg_date ?? ""}</td><td className="l"><Origin o={r.origin} /></td>
          <td className="l">{r.photo ? <button className="thumb-btn" onClick={() => setPhoto(r)}><img src={`/api/cis/photos/${r.photo}`} alt="meter" loading="lazy" /></button> : ""}</td>
        </tr>))}</tbody></table></div>
      {photo && <Modal title={`Meter photo · ${month(photo.period)} · ${n0(photo.cur_rdg)}`} onClose={() => setPhoto(null)}>
        <img className="photo-full" src={`/api/cis/photos/${photo.photo}`} alt="meter reading" />
        <p className="small-note">Read by {photo.reader} on {photo.rdg_date}{photo.latitude ? ` · GPS ${Number(photo.latitude).toFixed(5)}, ${Number(photo.longitude).toFixed(5)}` : ""}</p>
        <a className="btn ghost" href={`/api/cis/photos/${photo.photo}`} target="_blank" rel="noreferrer">Open full size</a></Modal>}
    </div>
  );
}

export function BillsTab({ acc, onInvoice }: { acc: string; onInvoice: (no: string) => void }) {
  const d = useTab<any[]>(acc, "bills");
  const [only, setOnly] = useState("");
  const base = useMemo(() => (d.data ?? []).filter((r) => !only || (only === "M" ? r.kind === "PERIODIC" : only === "X" ? r.material : r.kind !== "PERIODIC")), [d.data, only]);
  const flt = useFilter(base, (r: any) => [r.invoice_no, r.items, r.status, r.kind, r.period && month(r.period), r.inv_date, r.amount], (r: any) => r.kind === "PERIODIC" && r.period ? r.period : r.inv_date);
  if (!d.data) return <Loading />;
  const rows = flt.rows;
  return (
    <div className="card" style={{ padding: 0 }}>
      <FilterBar flt={flt} placeholder="Search: invoice number, item, amount, month…" total={base.length} shown={rows.length} csv={() => toCsv(rows, `bills_${acc}`)}>
        <div className="seg">{[["", "All"], ["M", "Monthly bills"], ["O", "Other invoices"], ["X", "Materials"]].map(([k, l]) => <button key={k} className={only === k ? "on" : ""} onClick={() => setOnly(k)}>{l}</button>)}</div>
      </FilterBar>
      <div className="tbl-wrap"><table className="rows">
        <thead><tr><th className="l">Month / date</th><th className="l">Invoice</th><th className="l">Items</th><th>m³</th><th>Amount</th><th className="l">Status</th><th className="l">Source</th><th></th></tr></thead>
        <tbody>{rows.length === 0 ? <tr><td colSpan={8} className="empty">Nothing here.</td></tr> : rows.map((r, i) => (
          <tr key={r.invoice_no ?? `p${i}`} className={r.invoice_no && r.origin === "BILLING" ? "clickable" : ""} onClick={() => r.invoice_no && r.origin === "BILLING" && onInvoice(r.invoice_no)}>
            <td className="l"><b>{r.kind === "PERIODIC" && r.period ? month(r.period) : r.inv_date}</b></td><td className="l mono">{r.invoice_no ?? "–"}</td>
            <td className="l small-note">{r.items}{r.material && <span className="badge info" style={{ marginLeft: 4 }}>materials</span>}</td>
            <td>{r.m3 != null ? n2(r.m3) : ""}</td><td><b>{n2(r.amount)}</b></td><td className="l"><Status s={r.status} /></td><td className="l"><Origin o={r.origin} /></td>
            <td onClick={(e) => e.stopPropagation()}>{r.kind === "PERIODIC" && r.period && <a className="icon-btn" title="View the bill" href={pdfUrl(acc, r.invoice_no ? { kind: "BILL", invoice_no: r.invoice_no } : { kind: "BILL", period: r.period })} target="_blank" rel="noreferrer"><Icon name="eye" size={14} /></a>}</td>
          </tr>))}</tbody></table></div>
    </div>
  );
}

const REPAIR_TONE: Record<string, string> = { SUBMITTED: "warn", CHARGED: "ok", NOT_CHARGED: "info", REJECTED: "bad" };
export function MaterialsTab({ acc, onInvoice }: { acc: string; onInvoice: (no: string) => void }) {
  const d = useTab<any>(acc, "materials");
  const [photo, setPhoto] = useState<string | null>(null);
  const flt = useFilter(d.data?.invoices, (r: any) => [r.invoice_no, r.items, r.status, r.amount, r.inv_date], (r: any) => r.inv_date ?? r.period);
  if (!d.data) return <Loading />;
  const { connection, repairs, plans } = d.data;
  const none = !connection.length && !repairs.length && !plans.length && !d.data.invoices.length;
  return (
    <>
      <p className="small-note" style={{ marginTop: 0 }}>Material invoices are only for <b>materials used to connect</b> the customer (from the survey's bill of materials) and <b>materials used for a repair</b> at the premises (recorded by the plumber on the phone app). Connection and reconnection fees, deposits and penalties are under Bills & invoices.</p>
      {none && <div className="card"><Empty>No materials have been used or invoiced on this account.</Empty></div>}
      {connection.map((c: any) => <div className="card" key={c.app_no}>
        <div className="drill-bar" style={{ padding: 0, marginBottom: 6 }}><b>Connection materials — {c.app_no}</b><span className="small-note">surveyed by {c.survey_by ?? "–"}{c.survey_at ? ` · ${dateTime(c.survey_at)}` : ""}{c.invoice_no ? ` · invoice ${c.invoice_no}` : ""}</span><span className="spacer" /><Status s={c.status} /></div>
        <table className="rows"><thead><tr><th className="l">Material</th><th>Qty</th><th>Unit price</th><th>Amount</th></tr></thead>
          <tbody>{(c.bom ?? []).map((x: any, i: number) => <tr key={i}><td className="l">{x.name ?? x.code}<div className="cell-sub mono">{x.code}</div></td><td>{n2(x.qty)} {x.unit ?? ""}</td><td>{n2(x.unit_price ?? x.rate)}</td><td><b>{n2(x.amount)}</b></td></tr>)}
            <tr className="opening-row"><td className="l">Total</td><td /><td /><td>{n2((c.bom ?? []).reduce((s: number, x: any) => s + Number(x.amount || 0), 0))}</td></tr></tbody></table>
      </div>)}
      {plans.map((p: any) => <div className="card" key={p.plan_no}>
        <div className="drill-bar" style={{ padding: 0, marginBottom: 8 }}><b>Connection materials in instalments — {p.plan_no}</b><span className="small-note">{p.app_no ? `${p.app_no} · ` : ""}{p.installments} × {kes(p.installment)} from {p.start_date}</span><span className="spacer" /><Status s={p.status} /></div>
        <div className="inst-row">{p.schedule.map((x: any) => <div key={x.n} className={`inst ${x.status.toLowerCase()}`} title={`${x.due_date} · ${kes(x.amount)} · paid ${kes(x.paid)}`}><b>{x.n}</b><small>{x.due_date?.slice(5)}</small><small>{x.invoice_no ?? lower(x.status)}</small></div>)}</div>
      </div>)}
      {repairs.length > 0 && <div className="card" style={{ padding: 0 }}>
        <div className="drill-bar"><b>Repairs at the premises</b><span className="small-note">materials recorded by the plumber; the office decides whether the customer is charged</span></div>
        {repairs.map((r: any) => <div key={r.repair_no} className="repair-row">
          <div className="drill-bar" style={{ padding: 0 }}><span className="mono">{r.repair_no}</span>{r.request_ref && <span className="small-note">for {r.request_ref}</span>}
            <span className="small-note">{r.plumber} · {dateTime(r.created_at)}</span><span className="spacer" />
            <span className={`badge ${REPAIR_TONE[r.status] ?? ""}`}>{r.status === "SUBMITTED" ? "awaiting decision" : lower(r.status)}</span>{r.invoice_no && <button className="ghost small" onClick={() => onInvoice(r.invoice_no)}>{r.invoice_no}</button>}</div>
          <div style={{ margin: "4px 0 6px" }}>{r.work_done}{!r.chargeable && <span className="badge info" style={{ marginLeft: 6 }}>plumber: utility side</span>}</div>
          {r.lines.length > 0 && <table className="rows compact"><tbody>{r.lines.map((x: any, i: number) => <tr key={i}><td className="l">{x.name}</td><td>{n2(x.qty)} {x.unit}</td><td>{n2(x.unit_price)}</td><td><b>{n2(x.amount)}</b></td></tr>)}
            <tr className="opening-row"><td className="l">Total</td><td /><td /><td>{n2(r.total)}</td></tr></tbody></table>}
          {r.decision_note && <div className="cell-sub">{r.decided_by}: {r.decision_note}</div>}
          {r.photos?.length > 0 && <div className="thumbs">{r.photos.map((p: string) => <button key={p} className="thumb-btn big" onClick={() => setPhoto(p)}><img src={`/api/cis/photos/${p}`} alt="repair" loading="lazy" /></button>)}</div>}
        </div>)}
      </div>}
      {d.data.invoices.length > 0 && <div className="card" style={{ padding: 0 }}>
        <div className="drill-bar"><b>Material invoices</b></div>
        <FilterBar flt={flt} placeholder="Search: invoice number, material, amount…" total={d.data.invoices.length} shown={flt.rows.length} />
        <table className="rows"><thead><tr><th className="l">Date</th><th className="l">Invoice</th><th className="l">Items</th><th>Amount</th><th className="l">Status</th><th className="l">Source</th></tr></thead>
          <tbody>{flt.rows.map((r: any, i: number) => (
            <tr key={r.invoice_no ?? i} className={r.origin === "BILLING" ? "clickable" : ""} onClick={() => r.origin === "BILLING" && onInvoice(r.invoice_no)}>
              <td className="l">{r.inv_date ?? month(r.period)}</td><td className="l mono">{r.invoice_no ?? "–"}</td><td className="l small-note">{r.items}</td><td><b>{n2(r.amount)}</b></td><td className="l"><Status s={r.status} /></td><td className="l"><Origin o={r.origin} /></td></tr>))}</tbody></table>
      </div>}
      {photo && <Modal title="Repair photo" onClose={() => setPhoto(null)}><img className="photo-full" src={`/api/cis/photos/${photo}`} alt="repair" /></Modal>}
    </>
  );
}

export function PaymentsTab({ acc }: { acc: string }) {
  const d = useTab<any[]>(acc, "payments");
  const flt = useFilter(d.data, (r: any) => [r.ref, r.reference, r.payer, r.method, r.status, r.amount, r.received_by], (r: any) => r.at);
  if (!d.data) return <Loading />;
  const tot = flt.rows.filter((r: any) => r.status === "POSTED").reduce((s: number, r: any) => s + Number(r.amount || 0), 0);
  return (
    <div className="card" style={{ padding: 0 }}>
      <FilterBar flt={flt} placeholder="Search: receipt number, M-Pesa / bank reference, payer, method…" total={d.data.length} shown={flt.rows.length} csv={() => toCsv(flt.rows, `payments_${acc}`)}>
        <span className="small-note">total shown <b>{kes(tot)}</b></span></FilterBar>
      <div className="tbl-wrap"><table className="rows">
      <thead><tr><th className="l">Date</th><th className="l">Receipt</th><th className="l">Method</th><th className="l">Reference</th><th className="l">Payer</th><th>Amount</th><th className="l">Status</th><th className="l">Source</th></tr></thead>
      <tbody>{flt.rows.length === 0 ? <tr><td colSpan={8} className="empty">{d.data.length ? "No payment matches." : "No payments."}</td></tr> : flt.rows.map((r: any, i: number) => (
        <tr key={r.ref ?? i} className={r.status !== "POSTED" ? "st-cancelled" : ""}><td className="l">{dateTime(r.at)}</td><td className="l mono">{r.ref}</td><td className="l">{lower(r.method)}</td>
          <td className="l mono small-note">{r.reference ?? ""}</td><td className="l">{r.payer ?? ""}</td><td><b>{n2(r.amount)}</b></td>
          <td className="l"><Status s={r.status} />{r.transferred_to && <div className="cell-sub">→ {r.transferred_to}</div>}{r.reversal_reason && <div className="cell-sub">{r.reversal_reason}</div>}</td><td className="l"><Origin o={r.origin} /></td></tr>))}</tbody>
    </table></div></div>
  );
}

export function LedgerTab({ acc }: { acc: string }) {
  const d = useTab<any>(acc, "ledger");
  const flt = useFilter(d.data?.rows, (r: any) => [r.text, r.ref, r.kind, r.debit, r.credit], (r: any) => r.date);
  if (!d.data) return <Loading />;
  return (
    <div className="card" style={{ padding: 0 }}>
      <div className="drill-bar"><b>Running balance</b><span className="small-note">newest first · before go-live: monthly totals from the billing reports</span><span className="spacer" /><span>Balance <b>{kes(d.data.balance)}</b></span></div>
      <FilterBar flt={flt} placeholder="Search: invoice, receipt, payment, adjustment…" total={d.data.rows.length} shown={flt.rows.length} csv={() => toCsv(flt.rows, `ledger_${acc}`)} />
      <div className="tbl-wrap" style={{ maxHeight: 560 }}><table className="rows">
        <thead><tr><th className="l">Date</th><th className="l">Entry</th><th className="l">Reference</th><th>Debit</th><th>Credit</th><th>Balance</th><th className="l">Source</th></tr></thead>
        <tbody>{flt.rows.map((r: any, i: number) => <tr key={i} className={r.kind === "OPENING" ? "opening-row" : ""}>
          <td className="l">{r.kind === "MONTH" ? month(r.date) : r.date}</td><td className="l">{r.text}</td><td className="l mono small-note">{r.ref ?? ""}</td>
          <td>{r.debit ? n2(r.debit) : ""}</td><td className="ok-text">{r.credit ? n2(r.credit) : ""}</td><td><b>{r.balance != null ? n2(r.balance) : ""}</b></td><td className="l"><Origin o={r.origin} /></td></tr>)}</tbody>
      </table></div>
    </div>
  );
}

export function RecurringTab({ acc, onChanged }: { acc: string; onChanged: () => void }) {
  const notify = useNotify();
  const { can } = useAuth();
  const d = useTab<any>(acc, "recurring");
  const [ask, setAsk] = useState<any>(null);
  const [add, setAdd] = useState<any>(null);
  if (!d.data) return <Loading />;
  const act = async (fn: () => Promise<any>, msg: string) => { try { await fn(); notify({ tone: "success", title: msg }); setAsk(null); setAdd(null); d.reload(); onChanged(); } catch (e: any) { notify({ tone: "error", title: "Not saved", text: e.message }); } };
  return (
    <>
      <SewerBasisCard acc={acc} />
      <div className="card" style={{ padding: 0 }}>
        <div className="drill-bar"><b>Billed every month</b><span className="small-note">switching on or off applies from the next billing run · needs the recurring-bills right</span><span className="spacer" />
          {can("recurring", "add") && <button className="small secondary" onClick={() => setAdd({ code: "", amount: "", reason: "" })}><Icon name="plus" size={14} /> Add fixed monthly charge</button>}</div>
        <table className="rows"><thead><tr><th className="l">Charge</th><th className="l">How it is worked out</th><th className="l">Came from</th><th className="l">Since</th><th className="l">Last change</th><th className="l">On / off</th></tr></thead>
          <tbody>{d.data.rows.length === 0 ? <tr><td colSpan={6} className="empty">No recurring bills besides water.</td></tr> : d.data.rows.map((r: any) => (
            <tr key={r.id} className={r.active ? "st-active" : "st-cancelled"}>
              <td className="l"><b>{r.description}</b><div className="cell-sub mono">{r.code}</div></td>
              <td className="l">{r.basis === "SERVICE" ? `${n0(r.percent ?? d.data.sewer_percent)}% of the water volume (tariff)` : `${kes(r.amount)} a month`}</td>
              <td className="l">{r.source_label}{r.source_ref && <div className="cell-sub">{r.source_ref}</div>}</td>
              <td className="l small-note">{r.start_period ? month(r.start_period) : dateTime(r.created_at)}</td>
              <td className="l small-note">{r.changed_by ? <>{r.changed_by} · {dateTime(r.changed_at)}<div className="cell-sub">{r.change_reason}</div></> : "–"}</td>
              <td className="l"><button className={`switch ${r.active ? "on" : ""}`} disabled={!can("recurring", "edit")} title={can("recurring", "edit") ? "Switch on / off" : "You do not have the right to change recurring bills"}
                onClick={() => setAsk({ ...r, to: !r.active, reason: "" })}><span /></button> <small>{r.active ? "on" : "off"}</small></td>
            </tr>))}</tbody></table>
      </div>
      {d.data.material_plans.length > 0 && <div className="card"><b>Material instalments</b> <span className="small-note">(from the new-connection plan; invoiced with the monthly bills)</span>
        <ul className="trail">{d.data.material_plans.map((p: any) => <li key={p.plan_no}>{p.plan_no} · {p.installments} × {kes(p.installment)} · {p.paid_n} paid · <Status s={p.status} /></li>)}</ul></div>}
      {ask && <Modal title={`${ask.to ? "Switch on" : "Switch off"}: ${ask.description}`} onClose={() => setAsk(null)}>
        {ask.code === "SEWER" && <div className="callout info small">The sewer charge follows the service type: switching it {ask.to ? "on makes the account water and sewer" : "off makes the account water only"}. The change is recorded on the account.</div>}
        <label className="f" style={{ marginTop: 10 }}>Reason (kept with the change)<input autoFocus value={ask.reason} onChange={(e) => setAsk({ ...ask, reason: e.target.value })} placeholder={ask.to ? "e.g. sewer connected on site, job MJ2026-00012" : "e.g. sewer line not connected; confirmed by inspection"} /></label>
        <div className="modal-actions"><button className="ghost" onClick={() => setAsk(null)}>Cancel</button><button disabled={!ask.reason.trim()} onClick={() => act(() => put(`/cis/accounts/${acc}/recurring/${ask.id}`, { active: ask.to, reason: ask.reason }), ask.to ? "Switched on" : "Switched off")}>{ask.to ? "Switch on" : "Switch off"}</button></div>
      </Modal>}
      {add && <Modal title="Add a fixed monthly charge" onClose={() => setAdd(null)}>
        <div className="form-grid" style={{ gridTemplateColumns: "2fr 1fr" }}>
          <label className="f">Charge<select value={add.code} onChange={(e) => { const t = d.data.bill_types.find((x: any) => x.code === e.target.value); setAdd({ ...add, code: e.target.value, amount: add.amount || t?.default_amount || "" }); }}><option value="">Choose…</option>{d.data.bill_types.map((t: any) => <option key={t.code} value={t.code}>{t.name}</option>)}</select></label>
          <label className="f">KES a month<input type="number" value={add.amount} onChange={(e) => setAdd({ ...add, amount: e.target.value })} /></label>
          <label className="f" style={{ gridColumn: "1 / -1" }}>Reason / authority<input value={add.reason} onChange={(e) => setAdd({ ...add, reason: e.target.value })} /></label>
        </div>
        <div className="modal-actions"><button className="ghost" onClick={() => setAdd(null)}>Cancel</button><button disabled={!add.code || !add.amount || !add.reason} onClick={() => act(() => post(`/cis/accounts/${acc}/recurring`, add), "Added")}>Add</button></div>
      </Modal>}
    </>
  );
}

export function CommitmentsTab({ acc }: { acc: string }) {
  const d = useTab<any>(acc, "commitments");
  const flt = useFilter(d.data?.actions, (a: any) => [a.kind, a.outcome, a.message, a.note, a.by_user, a.campaign, a.amount], (a: any) => a.at);
  if (!d.data) return <Loading />;
  const { promises, plans } = d.data;
  const actions = flt.rows;
  return (
    <div className="grid" style={{ gridTemplateColumns: "minmax(0,1fr) minmax(0,1fr)", gap: 14 }}>
      <div>
        <div className="card"><b>Promises to pay</b>
          {promises.length === 0 ? <Empty>No promises recorded.</Empty> : <table className="rows" style={{ marginTop: 6 }}><tbody>{promises.map((p: any) => <tr key={p.id}>
            <td className="l"><b>{kes(p.amount)}</b> by {p.due_date}<div className="cell-sub">{p.made_via?.toLowerCase()} · {p.created_by} · {dateTime(p.created_at)}</div></td><td className="l"><Status s={p.status} />{p.paid_amount != null && <div className="cell-sub">paid {kes(p.paid_amount)}</div>}</td></tr>)}</tbody></table>}</div>
        <div className="card"><b>Payment plans</b>
          {plans.length === 0 ? <Empty>No payment plans.</Empty> : plans.map((p: any) => <div key={p.id} style={{ marginTop: 8 }}>
            <div className="drill-bar" style={{ padding: 0 }}><span className="mono">{p.plan_no}</span><span className="small-note">arrears {kes(p.arrears)} · down {kes(p.down_payment)} · {p.installments} × {kes(p.installment)}</span><span className="spacer" /><Status s={p.status} /></div>
            <div className="inst-row">{p.schedule.map((x: any) => <div key={x.n} className={`inst ${x.status.toLowerCase()}`} title={`${x.due_date} · ${kes(x.amount)} · paid ${kes(x.paid)}`}><b>{x.n}</b><small>{x.due_date?.slice(5)}</small></div>)}</div></div>)}</div>
      </div>
      <div className="card"><b>Collection activity</b>
        <FilterBar flt={flt} placeholder="Search: reminder, call, visit, outcome, officer…" total={d.data.actions.length} shown={actions.length} />
        {actions.length === 0 ? <Empty>No reminders, calls or visits recorded.</Empty> : <ul className="timeline">{actions.map((a: any) => <li key={a.id}><span className="tl-dot" /><div><b>{lower(a.kind)}</b>{a.amount ? ` · ${kes(a.amount)}` : ""}{a.outcome ? ` · ${lower(a.outcome)}` : ""}
          <div className="cell-sub">{a.message ?? a.note ?? ""}</div><small>{a.by_user} · {dateTime(a.at)}{a.campaign ? ` · ${a.campaign}` : ""}</small></div></li>)}</ul>}</div>
    </div>
  );
}

export function DisconnectionsTab({ acc }: { acc: string }) {
  const d = useTab<any>(acc, "disconnections");
  const flt = useFilter(d.data?.orders, (o: any) => [o.order_no, o.status, o.reason, o.method, o.disconnected_by, o.reconnected_by, o.cancel_reason], (o: any) => o.created_at);
  if (!d.data) return <Loading />;
  const { status_changes, listing } = d.data;
  const orders = flt.rows;
  return (
    <div className="grid" style={{ gridTemplateColumns: "minmax(0,1.4fr) minmax(0,1fr)", gap: 14 }}>
      <div className="card"><b>Disconnection and reconnection orders</b>
        <FilterBar flt={flt} placeholder="Search: order number, status, reason, officer…" total={d.data.orders.length} shown={orders.length} />
        {orders.length === 0 ? <Empty>No disconnection orders.</Empty> : orders.map((o: any) => <div key={o.id} className="order-card">
          <div className="drill-bar" style={{ padding: 0 }}><span className="mono">{o.order_no}</span><span className="small-note">{lower(o.reason)} · balance {kes(o.balance)}</span><span className="spacer" /><Status s={o.status} /></div>
          <ul className="timeline">{[["Notice", o.notice_at, o.created_by], ["Approved", o.approved_at, o.approved_by], [`Disconnected${o.method ? ` (${lower(o.method)})` : ""}${o.reading != null ? ` at ${n0(o.reading)}` : ""}`, o.disconnected_at, o.disconnected_by],
            ["Reconnection requested", o.reconnect_requested_at, o.reconnect_requested_by], ["Reconnected", o.reconnected_at, o.reconnected_by]].filter((x) => x[1]).map(([t, at, by]: any) =>
            <li key={t}><span className="tl-dot" /><div><b>{t}</b><small>{by ?? ""} · {dateTime(at)}</small></div></li>)}
            {o.cancel_reason && <li><span className="tl-dot bad" /><div><b>Cancelled</b><small>{o.cancelled_by} · {o.cancel_reason}</small></div></li>}</ul>
          {(o.photo || o.reconnect_photo) && <div className="thumbs">{[o.photo, o.reconnect_photo].filter(Boolean).map((p: string) => <a key={p} href={`/api/cis/photos/${p}`} target="_blank" rel="noreferrer"><img src={`/api/cis/photos/${p}`} alt="field" loading="lazy" /></a>)}</div>}
        </div>)}</div>
      <div>
        <div className="card"><b>Account status changes</b>
          {status_changes.length === 0 ? <Empty>No status changes in this system.</Empty> : <ul className="timeline">{status_changes.map((c: any, i: number) => <li key={i}><span className="tl-dot" /><div><b>{c.old ?? "–"} → {c.new}</b><div className="cell-sub">{c.reason}</div><small>{c.by_user} · {dateTime(c.at)}</small></div></li>)}</ul>}</div>
        {listing.length > 0 && <div className="card"><b>From the billing reports</b><ul className="trail">{listing.map((l: any) => <li key={l.period}>{month(l.period)} · {l.acc_status} · {l.disc_type}</li>)}</ul></div>}
      </div>
    </div>
  );
}

export function MessagesTab({ acc, reloadKey }: { acc: string; reloadKey: number }) {
  const d = useApi<any[]>(`/cis/accounts/${acc}/messages`, [acc, reloadKey]);
  const flt = useFilter(d.data, (m: any) => [m.body, m.to_addr, m.channel, m.status, m.created_by, m.doc_kind], (m: any) => m.created_at);
  if (!d.data) return <Loading />;
  return (
    <div className="card" style={{ padding: 0 }}>
      <FilterBar flt={flt} placeholder="Search: text, channel (sms, whatsapp, email, app), status, sender…" total={d.data.length} shown={flt.rows.length} csv={() => toCsv(flt.rows, `messages_${acc}`)} />
      <div className="tbl-wrap"><table className="rows">
      <thead><tr><th className="l">When</th><th className="l">Channel</th><th className="l">To</th><th className="l">Message</th><th className="l">Status</th><th className="l">By</th></tr></thead>
      <tbody>{flt.rows.length === 0 ? <tr><td colSpan={6} className="empty">{d.data.length ? "No message matches." : "No messages sent."}</td></tr> : flt.rows.map((m: any) => <tr key={m.channel + m.id}>
        <td className="l small-note">{dateTime(m.created_at)}</td><td className="l"><span className="badge">{m.channel === "APP" ? "app" : lower(m.channel)}</span></td><td className="l small-note">{m.to_addr}</td>
        <td className="l"><div className="msg-body">{m.body}</div></td>
        <td className="l"><span className={`badge ${["SENT", "QUEUED"].includes(m.status) ? "ok" : m.status === "MANUAL" ? "info" : m.status === "NOT_CONFIGURED" ? "warn" : "bad"}`}>{lower(m.status)}</span>{m.error && <div className="cell-sub">{m.error}</div>}</td>
        <td className="l small-note">{m.created_by ?? ""}</td></tr>)}</tbody></table></div></div>
  );
}

export function LocationTab({ acc }: { acc: string }) {
  const d = useTab<any>(acc, "location");
  if (!d.data) return <Loading />;
  const pts = d.data.points;
  const ac = d.data.account;
  const where = ac ? [ac.plot_no && `Plot ${ac.plot_no}`, ac.landmark, ac.zone && `${ac.zone} / ${ac.route}`].filter(Boolean).join(" · ") : "";
  if (!pts.length) return <div className="card"><Empty>No GPS position recorded yet{where ? ` (on record: ${where})` : ""}. The first field reading, survey, installation or coordinates report with GPS records it.</Empty></div>;
  const main = pts[0];
  const C: Record<string, string> = { ACCOUNT: "#0f7b8a", LISTING: "#7A5AF8", READING: "#12805c", METER_JOB: "#D9480F", DISCONNECTION: "#B42318", UPLOAD: "#B54708" };
  return (
    <div className="grid" style={{ gridTemplateColumns: "minmax(0,2fr) minmax(0,1fr)", gap: 14 }}>
      <div className="card" style={{ padding: 0, overflow: "hidden" }}>
        <MapView height={420} points={pts.map((p: any, i: number) => ({ a: String(i), n: p.label, y: p.lat, x: p.lon, v: p.kind }))} color={(p) => C[p.v] ?? "#475467"} popup={(p) => p.n} focus={{ y: main.lat, x: main.lon, zoom: 17 }} />
      </div>
      <div className="card"><b>Positions on record</b>
        <ul className="loc-list">{pts.map((p: any, i: number) => <li key={i}><span className="sw-dot" style={{ background: C[p.kind] }} /><div><b className={p.mismatch ? "t-warn" : ""}>{p.label}</b><small className="mono">{p.lat.toFixed(6)}, {p.lon.toFixed(6)}</small></div></li>)}</ul>
        <div className="doc-acts"><a className="btn ghost" href={`https://www.google.com/maps/dir/?api=1&destination=${main.lat},${main.lon}`} target="_blank" rel="noreferrer"><Icon name="target" size={15} /> Directions</a>
          <a className="btn ghost" href={googleSatellite(main.lat, main.lon, 20)} target="_blank" rel="noreferrer" title="Satellite view down to houses and gates">Google Maps</a>
          <a className="btn ghost" href={googleStreetView(main.lat, main.lon)} target="_blank" rel="noreferrer">Street View</a>
          <Link className="btn ghost" to={`/cis/map?acc=${acc}`}>Meter map</Link></div>
        {d.data.account && <p className="small-note">{[d.data.account.plot_no, d.data.account.landmark, d.data.account.zone, d.data.account.route].filter(Boolean).join(" · ")}</p>}
      </div>
    </div>
  );
}

export function AuditTab({ acc }: { acc: string }) {
  const d = useTab<any>(acc, "audit");
  const [view, setView] = useState("actions");
  const fa = useFilter(d.data?.actions, (a: any) => [a.action, a.entity, a.ref, a.by_user, JSON.stringify(a.detail ?? "")], (a: any) => a.at);
  const fc = useFilter(d.data?.changes, (c: any) => [c.field, c.old, c.new, c.reason, c.by_user], (c: any) => c.at);
  const fv = useFilter(d.data?.access, (a: any) => [a.username, a.action, a.path, a.ip], (a: any) => a.at);
  if (d.error) return <div className="card"><Empty>{d.error}</Empty></div>;
  if (!d.data) return <Loading />;
  const cur = view === "actions" ? fa : view === "changes" ? fc : fv;
  const total = (view === "actions" ? d.data.actions : view === "changes" ? d.data.changes : d.data.access).length;
  return (
    <div className="card" style={{ padding: 0 }}>
      <div className="drill-bar"><div className="seg">{[["actions", `Actions (${d.data.actions.length})`], ["changes", `Field changes (${d.data.changes.length})`], ["access", `Who opened it (${d.data.access.length})`]].map(([k, l]) => <button key={k} className={view === k ? "on" : ""} onClick={() => setView(k)}>{l}</button>)}</div></div>
      <FilterBar flt={cur} placeholder="Search: action, user, reference, detail…" total={total} shown={cur.rows.length} csv={() => toCsv(cur.rows, `audit_${view}_${acc}`)} />
      <div className="tbl-wrap" style={{ maxHeight: 560 }}><table className="rows">
        {view === "actions" && <><thead><tr><th className="l">When</th><th className="l">What</th><th className="l">Reference</th><th className="l">Detail</th><th className="l">By</th></tr></thead>
          <tbody>{fa.rows.map((a: any, i: number) => <tr key={i}><td className="l small-note">{dateTime(a.at)}</td><td className="l"><b>{lower(a.action)}</b><div className="cell-sub">{a.entity}</div></td><td className="l mono small-note">{a.ref}</td>
            <td className="l"><code className="detail">{a.detail ? JSON.stringify(a.detail).slice(0, 220) : ""}</code></td><td className="l">{a.by_user}</td></tr>)}</tbody></>}
        {view === "changes" && <><thead><tr><th className="l">When</th><th className="l">Field</th><th className="l">From</th><th className="l">To</th><th className="l">Reason</th><th className="l">By</th></tr></thead>
          <tbody>{fc.rows.map((c: any, i: number) => <tr key={i}><td className="l small-note">{dateTime(c.at)}</td><td className="l">{c.field}</td><td className="l">{c.old ?? "–"}</td><td className="l"><b>{c.new ?? "–"}</b></td><td className="l">{c.reason}</td><td className="l">{c.by_user}</td></tr>)}</tbody></>}
        {view === "access" && <><thead><tr><th className="l">When</th><th className="l">User</th><th className="l">Action</th><th className="l">Page / data</th><th className="l">IP</th></tr></thead>
          <tbody>{fv.rows.map((a: any, i: number) => <tr key={i}><td className="l small-note">{dateTime(a.at)}</td><td className="l">{a.username}</td><td className="l">{lower(a.action)}</td><td className="l mono small-note">{a.path}</td><td className="l small-note">{a.ip}</td></tr>)}</tbody></>}
      </table></div>
    </div>
  );
}
