/** v4.27: tax returns that build themselves. The calendar (VAT and withholding by the 20th, payroll taxes by the 9th, moved to the
 * working day before), each month's returns from preparation to payment under two people, the registers they come from, the
 * files for iTax in one click each, reconciliation to iTax's eTIMS schedules, VAT withheld by customers, and the check that every
 * bill of a run has its KRA number or waits in the retry queue. */
import { ReactNode, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { download, post, put } from "../api";
import { useAuth } from "../auth";
import { ErrorBox, Loading, PageHeader, Stat, Tabs, useApi } from "../components/ui";
import { n0, n2 } from "../format";
import { Icon } from "../icons";
import { useNotify } from "../notify";

const TONE: Record<string, string> = { OPEN: "", PREPARED: "warn", APPROVED: "info", FILED: "ok", PAID: "ok", NIL: "ok" };
const Badge = ({ s }: { s: string }) => <span className={`badge ${TONE[s] ?? ""}`}>{s.toLowerCase()}</span>;
const lastMonth = () => { const d = new Date(); d.setDate(1); d.setMonth(d.getMonth() - 1); return d.toISOString().slice(0, 7); };
const mlabel = (p: string) => new Date(p.slice(0, 7) + "-01T00:00:00").toLocaleDateString("en-GB", { month: "long", year: "numeric" });
const Q = (s: string) => window.prompt(s) || null;

function useAct() {
  const notify = useNotify();
  return async (fn: () => Promise<any>, ok?: string | ((r: any) => string), after?: (r: any) => void) => {
    try { const r = await fn(); if (ok) notify({ tone: "success", title: "Done", text: typeof ok === "function" ? ok(r) : ok }); after?.(r); return r; }
    catch (e: any) { notify({ tone: "error", title: "Not done", text: e.message }); return null; }
  };
}
function Modal({ title, sub, onClose, children }: { title: ReactNode; sub?: ReactNode; onClose: () => void; children: ReactNode }) {
  return <div className="modal-back" onClick={onClose}><div className="modal wide" onClick={(e) => e.stopPropagation()} role="dialog" aria-modal="true">
    <div className="modal-head"><div style={{ flex: 1 }}><h2 style={{ margin: 0 }}>{title}</h2>{sub && <div className="small-note">{sub}</div>}</div>
      <button className="ghost" onClick={onClose} aria-label="Close"><Icon name="x" size={18} /></button></div><div style={{ marginTop: 10 }}>{children}</div></div></div>;
}

export default function Tax() {
  const [sp, setSp] = useSearchParams();
  const tab = sp.get("tab") ?? "overview";
  return <>
    <PageHeader title="Tax returns" sub="Returns that build themselves from what is already in the system: VAT from the eTIMS sales and the purchases KRA signed, withholding from the payments made, payroll taxes from payroll — filed, paid and reconciled to iTax." />
    <Tabs tabs={[["overview", "This month"], ["returns", "Returns"], ["registers", "Registers"], ["billrun", "Bill run at KRA"], ["recon", "Reconcile to iTax"],
      ["credits", "VAT withheld from us"], ["settings", "Calendar & settings"]]} value={tab} onChange={(t) => setSp({ tab: t })} />
    {tab === "overview" && <Overview go={(t) => setSp({ tab: t })} />}
    {tab === "returns" && <Returns focus={sp.get("r")} />}
    {tab === "registers" && <Registers />}
    {tab === "billrun" && <BillRun />}
    {tab === "recon" && <Recon />}
    {tab === "credits" && <Credits />}
    {tab === "settings" && <Settings />}
  </>;
}

function Overview({ go }: { go: (t: string) => void }) {
  const d = useApi<any>("/tax");
  if (!d.data) return <><ErrorBox error={d.error} /><Loading /></>;
  const v = d.data.vat, m = d.data.month.slice(0, 7), br = d.data.bill_run;
  const next = d.data.calendar.filter((r: any) => !["FILED", "PAID", "NIL"].includes(r.status));
  return <>
    <div className="card" style={{ marginBottom: 12, display: "flex", gap: 12, alignItems: "center", flexWrap: "wrap" }}>
      <div style={{ flex: 1, minWidth: 260 }}><h3 style={{ margin: 0 }}>{mlabel(m)}: the files for iTax</h3>
        <div className="small-note">Built from the registers as they stand now; the return is prepared, approved and filed under Returns.</div></div>
      <button onClick={() => download(`/tax/files/vat/${m}-01`)}><Icon name="download" /> VAT return (VAT3)</button>
      <button onClick={() => download(`/tax/files/withholding/${m}-01`)}><Icon name="download" /> Withholding returns</button>
    </div>
    <div className="grid g4" style={{ marginBottom: 12 }}>
      <Stat label={`VAT ${v.payable > 0 ? "payable" : "credit"}, ${mlabel(m)}`} value={`KES ${n0(v.payable > 0 ? v.payable : v.carry_forward)}`} tone={v.payable > 0 ? "warn" : "ok"}
        hint={`output ${n0(v.output_vat)} − input ${n0(v.input_vat)} − withheld ${n0(v.withholding_credits)}${Number(v.credit_brought_forward) ? ` − b/f ${n0(v.credit_brought_forward)}` : ""}`} onClick={() => go("registers")} />
      <Stat label="Next due" value={next[0] ? `${next[0].obligation} ${new Date(next[0].due_date).toLocaleDateString("en-GB", { day: "numeric", month: "short" })}` : "—"}
        tone={next.some((r: any) => r.overdue) ? "bad" : next[0]?.days_left <= 5 ? "warn" : undefined} hint={`${next.length} return(s) open${next.some((r: any) => r.overdue) ? " · some overdue" : ""}`} onClick={() => go("returns")} />
      {br ? <Stat label={`Bill run ${br.period.slice(0, 7)} at KRA`} value={`${n0(br.counts.signed)} of ${n0(br.bills)} signed`} tone={br.complete ? "ok" : "bad"}
        hint={br.complete ? `${n0(br.counts.retry_queue)} in the retry queue · none missing` : `${n0(br.counts.attention)} need someone`} onClick={() => go("billrun")} /> : <Stat label="Bill run" value="—" />}
      <Stat label="Exempt sales (water & sewer)" value={`KES ${n0(v.exempt_sales)}`} hint={`${n0(v.sales_documents)} documents signed, ${n0(v.sales_credit_notes)} credit notes`} />
    </div>
    {v.warning && <div className="card warn" style={{ marginBottom: 12 }}>{v.warning}</div>}
    <div className="card" style={{ padding: 0 }}><div className="drill-bar"><b>Calendar</b><span className="small-note" style={{ marginLeft: 8 }}>due dates fall on working days; reminders go out 5 days and 1 day before</span></div>
      <table><thead><tr><th className="l">Due</th><th className="l">Return</th><th className="l">For</th><th>Amount</th><th className="l">State</th><th className="l" /></tr></thead><tbody>
        {d.data.calendar.map((r: any) => <tr key={r.id} className="click" onClick={() => go("returns")}><td className="l"><b>{new Date(r.due_date).toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short" })}</b></td>
          <td className="l">{r.name}</td><td className="l small-note">{mlabel(r.period)}</td><td>{r.amount != null ? n0(r.amount) : ""}</td><td className="l"><Badge s={r.status} /></td>
          <td className="l small-note">{r.overdue ? <span className="neg">{-r.days_left} day(s) late</span> : !["FILED", "PAID", "NIL"].includes(r.status) ? `${r.days_left} day(s) left` : r.filed_ref ?? ""}</td></tr>)}</tbody></table></div>
  </>;
}

// ------------------------------------------------------------------ returns
function Returns({ focus }: { focus: string | null }) {
  const [m, setM] = useState(lastMonth());
  const d = useApi<any[]>(`/tax/returns?period=${m}-01`, [m]);
  const [open, setOpen] = useState<number | null>(focus ? Number(focus) : null);
  return <>
    <div className="card filters"><div className="filter-row"><input type="month" value={m} onChange={(e) => setM(e.target.value)} />
      <button className="secondary small" onClick={() => download(`/tax/files/vat/${m}-01`)}><Icon name="download" /> VAT files</button>
      <button className="secondary small" onClick={() => download(`/tax/files/withholding/${m}-01`)}><Icon name="download" /> Withholding files</button>
      <span className="small-note">Prepared by one person, approved by another, then filed on iTax, paid with the slip and recorded here.</span></div></div>
    <div className="card" style={{ padding: 0 }}><table><thead><tr><th className="l">Return</th><th className="l">Due</th><th>Amount</th><th className="l">State</th><th className="l">iTax</th><th className="l">Slip</th><th className="l">Paid</th></tr></thead><tbody>
      {(d.data ?? []).map((r) => <tr key={r.id} className="click" onClick={() => setOpen(r.id)}><td className="l">{r.name}<div className="small-note">{r.tax_head}</div></td>
        <td className={`l ${r.overdue ? "neg" : ""}`}>{r.due_date}</td><td>{r.amount != null ? n2(r.amount) : ""}</td><td className="l"><Badge s={r.status} /></td>
        <td className="l small-note mono">{r.filed_ref ?? ""}</td><td className="l small-note mono">{r.prn ?? ""}</td><td className="l small-note">{r.paid_on ?? ""}</td></tr>)}</tbody></table></div>
    {open && <ReturnView id={open} onClose={() => { setOpen(null); d.reload(); }} />}
  </>;
}

function ReturnView({ id, onClose }: { id: number; onClose: () => void }) {
  const { can, me } = useAuth();
  const act = useAct();
  const d = useApi<any>(`/tax/returns/${id}`, [id]);
  const accs = useApi<any[]>("/cash/accounts");
  const [amt, setAmt] = useState("");
  const [pay, setPay] = useState<any>({ paid_on: new Date().toISOString().slice(0, 10) });
  if (!d.data) return <Modal title="Return" onClose={onClose}><Loading /></Modal>;
  const r = d.data, f = r.figures;
  const mine = (r.prepared_by ?? "").toLowerCase() === (me?.username ?? "").toLowerCase();
  return <Modal title={`${r.name} — ${mlabel(r.period)}`} sub={`due ${r.due_date}${r.overdue ? " (overdue)" : ""} · ${r.status.toLowerCase()}${r.prepared_by ? ` · prepared by ${r.prepared_by}` : ""}${r.approved_by ? ` · approved by ${r.approved_by}` : ""}`} onClose={onClose}>
    {r.return_kind === "VAT3" && f && <table><tbody>
      {[["Output VAT, 16%", f.sales.B.tax], ["Output VAT, 8%", f.sales.E.tax], ["Input VAT claimed", -f.input_vat], ["VAT withheld by customers", -f.withholding_credits],
        ["Credit brought forward", Number(f.credit_brought_forward) ? -f.credit_brought_forward : 0], [f.net >= 0 ? "VAT payable" : "Credit carried forward", Math.abs(f.net)]].map(([k, v]: any) =>
        <tr key={k}><td className="l">{k}</td><td><b>{n2(v)}</b></td></tr>)}
      <tr><td className="l small-note">Sales: exempt {n0(f.sales.A.taxable)} · zero-rated {n0(f.sales.C.taxable)} · {f.sales_documents} documents</td><td className="small-note">{f.purchases_not_claimable.count ? `${f.purchases_not_claimable.count} purchase invoice(s) not claimable (no eTIMS): VAT ${n0(f.purchases_not_claimable.vat)}` : ""}</td></tr>
      {f.warning && <tr><td colSpan={2} className="l"><div className="callout warn">{f.warning}</div></td></tr>}</tbody></table>}
    {["WHT", "WHVAT"].includes(r.return_kind) && f && <table><tbody>{f.by_supplier.map((x: any) => <tr key={x.cert_no}><td className="l">{x.name}<div className="small-note">{x.pin} · {x.cert_no}</div></td><td>{n2(x.taxable)}</td><td><b>{n2(x.amount)}</b></td></tr>)}
      <tr className="total"><td className="l"><b>{f.certificates} certificate(s)</b></td><td /><td><b>{n2(f.total)}</b></td></tr></tbody></table>}
    {!r.return_kind && f && <p>Amount: <b>{n2(f.entered)}</b> <span className="small-note">({f.source})</span></p>}
    <div className="filter-row" style={{ marginTop: 10 }}>
      <button className="secondary small" onClick={() => download(`/tax/returns/${id}/download`)}><Icon name="download" /> Files</button>
      {["OPEN", "PREPARED"].includes(r.status) && can("tax", "add") && <>{!r.return_kind && <input type="number" placeholder="Amount from payroll" value={amt} onChange={(e) => setAmt(e.target.value)} style={{ width: 160 }} />}
        <button onClick={() => act(() => post(`/tax/returns/${id}/prepare`, r.return_kind ? {} : { amount: amt, source: "payroll" }), "Prepared", d.reload)}>{r.status === "OPEN" ? "Prepare" : "Prepare again"}</button></>}
      {r.status === "PREPARED" && can("tax", "approve") && !mine && <button onClick={() => act(() => post(`/tax/returns/${id}/approve`, {}), "Approved for filing", d.reload)}>Approve for filing</button>}
      {r.status === "APPROVED" && can("tax", "add") && <button onClick={() => { const a = Q("iTax acknowledgement number"); if (a) act(() => post(`/tax/returns/${id}/file`, { ack: a }), "Filed", d.reload); }}>Record as filed</button>}
      {["APPROVED", "FILED"].includes(r.status) && Number(r.amount) > 0 && !r.prn && can("tax", "add") && <>
        <button className="secondary" onClick={() => act(() => post(`/tax/returns/${id}/slip`, {}), (x) => `Payment slip ${x.prn}`, d.reload)}>Payment slip (GavaConnect)</button>
        <button className="ghost small" onClick={() => { const p = Q("PRN from the slip generated on iTax"); if (p) act(() => post(`/tax/returns/${id}/slip`, { prn: p }), "Recorded", d.reload); }}>Type a PRN</button></>}
      {r.prn_doc_id && <a className="small-note" href={`/api/dms/documents/${r.prn_doc_id}/file`} target="_blank" rel="noreferrer">slip {r.prn}</a>}
    </div>
    {r.status === "FILED" && Number(r.amount) > 0 && r.prn && can("tax", "add") && <div className="card" style={{ marginTop: 10 }}><b>Record the payment</b><div className="filter-row">
      <label className="f">From<select value={pay.cash_account ?? ""} onChange={(e) => setPay({ ...pay, cash_account: Number(e.target.value) })}><option value="">choose…</option>{(accs.data ?? []).map((a) => <option key={a.id} value={a.id}>{a.code}</option>)}</select></label>
      <label className="f">Paid on<input type="date" value={pay.paid_on} onChange={(e) => setPay({ ...pay, paid_on: e.target.value })} /></label>
      <label className="f">Bank reference<input value={pay.ref ?? ""} onChange={(e) => setPay({ ...pay, ref: e.target.value })} /></label>
      <button disabled={!pay.cash_account} onClick={() => act(() => post(`/tax/returns/${id}/pay`, pay), "Paid and posted", d.reload)}>Record payment</button></div></div>}
  </Modal>;
}

// ------------------------------------------------------------------ registers
function Registers() {
  const [m, setM] = useState(lastMonth());
  const [kind, setKind] = useState("sales");
  const v = useApi<any>(`/tax/vat?period=${m}-01`, [m]);
  const s = useApi<any>(kind === "sales" ? `/tax/registers/sales?period=${m}-01&limit=500` : null, [m, kind]);
  const p = useApi<any[]>(kind === "purchases" ? `/tax/registers/purchases?period=${m}-01` : null, [m, kind]);
  const c = v.data;
  return <>
    <div className="card filters"><div className="filter-row"><input type="month" value={m} onChange={(e) => setM(e.target.value)} />
      <select value={kind} onChange={(e) => setKind(e.target.value)}><option value="sales">sales (eTIMS)</option><option value="purchases">purchases (payables)</option></select>
      {c && <span className="small-note">output VAT <b>{n2(c.output_vat)}</b> · input VAT <b>{n2(c.input_vat)}</b> · withheld <b>{n2(c.withholding_credits)}</b> · {c.net >= 0 ? "payable" : "credit"} <b>{n2(Math.abs(c.net))}</b></span>}</div></div>
    {kind === "sales" && <div className="card" style={{ padding: 0, overflowX: "auto" }}><table><thead><tr><th className="l">Date</th><th className="l">KRA invoice</th><th className="l">Customer</th><th>Exempt</th><th>16% incl.</th><th>VAT 16%</th><th>8% incl.</th><th>VAT 8%</th><th className="l">Credit note of</th></tr></thead><tbody>
      {(s.data?.rows ?? []).map((r: any) => <tr key={r.id}><td className="l">{r.doc_date}</td><td className="l mono">{r.inv_no}<div className="small-note">{r.source} {r.source_ref}</div></td>
        <td className="l">{r.cust_name ?? ""}<div className="small-note">{r.cust_pin ?? "not registered"}</div></td><td>{Number(r.taxable_A) ? n2(r.taxable_A) : ""}</td>
        <td>{Number(r.taxable_B) ? n2(r.taxable_B) : ""}</td><td>{Number(r.tax_B) ? n2(r.tax_B) : ""}</td><td>{Number(r.taxable_E) ? n2(r.taxable_E) : ""}</td><td>{Number(r.tax_E) ? n2(r.tax_E) : ""}</td>
        <td className="l mono small-note">{r.orig_inv_no ?? ""}</td></tr>)}
      {s.data && s.data.count > 500 && <tr><td colSpan={9} className="muted">First 500 of {n0(s.data.count)} — the full register is in the VAT files.</td></tr>}</tbody></table></div>}
    {kind === "purchases" && <div className="card" style={{ padding: 0, overflowX: "auto" }}><table><thead><tr><th className="l">Date</th><th className="l">Supplier</th><th className="l">Invoice</th><th className="l">eTIMS</th><th>Taxable 16%</th><th>VAT 16%</th><th>Taxable 8%</th><th>VAT 8%</th><th className="l">Claimed</th></tr></thead><tbody>
      {(p.data ?? []).map((r: any) => <tr key={r.id} className={r.claimable ? "" : "muted"}><td className="l">{r.inv_date}</td><td className="l">{r.name}<div className="small-note">{r.pin}</div></td>
        <td className="l mono small-note">{r.supplier_ref}<div>{r.inv_no}</div></td><td className="l small-note">{r.etims_no ?? ""}<div>{r.etims_status.toLowerCase()}</div></td>
        <td>{n2(r.taxable_16)}</td><td>{n2(r.vat_16)}</td><td>{Number(r.taxable_8) ? n2(r.taxable_8) : ""}</td><td>{Number(r.vat_8) ? n2(r.vat_8) : ""}</td><td className="l">{r.claimable ? "yes" : <span className="neg">no — not signed by KRA</span>}</td></tr>)}</tbody></table></div>}
  </>;
}

function BillRun() {
  const [m, setM] = useState("");
  const d = useApi<any>(`/tax/bill-run${m ? `?period=${m}-01` : ""}`, [m]);
  const c = d.data;
  return <>
    <div className="card filters"><div className="filter-row"><input type="month" value={m || (c?.period ?? "").slice(0, 7)} onChange={(e) => setM(e.target.value)} />
      <span className="small-note">Every bill of the run must have its KRA number, or wait in the retry queue (KRA unavailable). Anything else needs someone.</span></div></div>
    {!c ? <Loading /> : <>
      <div className="grid g4" style={{ marginBottom: 12 }}><Stat label="Bills in the run" value={n0(c.bills)} /><Stat label="Signed by KRA" value={n0(c.counts.signed)} tone="ok" />
        <Stat label="In the retry queue" value={n0(c.counts.retry_queue)} tone={c.counts.retry_queue ? "warn" : undefined} />
        <Stat label="Need someone" value={n0(c.counts.attention)} tone={c.counts.attention ? "bad" : "ok"} hint={c.complete ? "none: the run is complete" : "held, refused or not picked up"} /></div>
      {c.attention.length > 0 && <div className="card" style={{ padding: 0, marginBottom: 12 }}><div className="drill-bar"><b>Need someone</b></div><table><tbody>{c.attention.slice(0, 200).map((x: any) => <tr key={x.ref}><td className="l mono">{x.ref}</td><td className="l">{x.why}</td></tr>)}</tbody></table></div>}
      {c.retry_queue.length > 0 && <div className="card" style={{ padding: 0 }}><div className="drill-bar"><b>Waiting in the retry queue</b></div><table><tbody>{c.retry_queue.slice(0, 200).map((x: any) => <tr key={x.ref}><td className="l mono">{x.ref}</td><td className="l small-note">{x.attempts} attempt(s) {x.last_error ?? ""}</td></tr>)}</tbody></table></div>}
    </>}
  </>;
}

function Recon() {
  const act = useAct();
  const [m, setM] = useState(lastMonth());
  const d = useApi<any[]>("/tax/reconciliations");
  const [file, setFile] = useState<File | null>(null);
  const [res, setRes] = useState<any>(null);
  const send = (kind: string) => { const fd = new FormData(); fd.append("file", file!); fd.append("period", `${m}-01`); act(() => post(`/tax/reconcile/${kind}`, fd), (r) => `${r.matched} matched`, (r) => { setRes({ kind, ...r }); d.reload(); }); };
  return <>
    <div className="card" style={{ marginBottom: 12 }}><div className="filter-row"><input type="month" value={m} onChange={(e) => setM(e.target.value)} /><input type="file" accept=".csv,.xlsx" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
      <button disabled={!file} onClick={() => send("sales")}>Sales schedule</button><button disabled={!file} className="secondary" onClick={() => send("purchases")}>Purchases schedule</button></div>
      <p className="small-note">Download the month's eTIMS sales or purchases schedule from iTax (Returns → eTIMS reports) and load it here: every invoice is matched and the differences listed.</p>
      {res && <><p><b>{res.matched}</b> matched of {res.ours} ours and {res.itax} on iTax · {res.only_ours_count ?? res.only_ours.length} only ours · {res.only_itax_count ?? res.only_itax.length} only on iTax · {res.differ_count ?? res.differ.length} differ</p>
        <table><tbody>{[...res.differ.map((x: any) => ["differs", x]), ...res.only_ours.map((x: any) => ["only ours", x]), ...res.only_itax.map((x: any) => ["only on iTax", x])].slice(0, 100).map(([k, x]: any, i: number) =>
          <tr key={i}><td className="l"><span className="badge warn">{k}</span></td><td className="l mono">{x.inv_no}</td><td className="l small-note">{x.pin ?? x.ref ?? x.supplier ?? ""}</td><td>{x.ours != null ? n2(x.ours) : ""}</td><td>{x.itax != null ? n2(x.itax) : n2(x.amount ?? x.vat)}</td></tr>)}</tbody></table></>}</div>
    <div className="card" style={{ padding: 0 }}><table><thead><tr><th className="l">Month</th><th className="l">Schedule</th><th>Matched</th><th>Ours</th><th>iTax</th><th className="l">By</th></tr></thead><tbody>
      {(d.data ?? []).map((r) => <tr key={`${r.kind}${r.id}`}><td className="l">{r.period.slice(0, 7)}</td><td className="l">{r.kind.toLowerCase()}</td><td>{r.result.matched}</td><td>{r.result.ours}</td><td>{r.result.itax}</td><td className="l small-note">{r.uploaded_by} {r.uploaded_at.slice(0, 10)}</td></tr>)}</tbody></table></div>
  </>;
}

function Credits() {
  const act = useAct();
  const [m, setM] = useState(lastMonth());
  const d = useApi<any[]>(`/tax/credits?period=${m}-01`, [m]);
  const [f, setF] = useState<any>({ cert_date: new Date().toISOString().slice(0, 10) });
  return <>
    <div className="card" style={{ marginBottom: 12 }}><h3 style={{ marginTop: 0 }}>A withholding VAT certificate from a customer</h3><div className="filter-row">
      {[["cert_no", "Certificate no."], ["customer_pin", "Customer PIN"], ["customer_name", "Customer"], ["invoice_ref", "Our invoice (SI-… settles it)"]].map(([k, l]) =>
        <label key={k} className="f">{l}<input value={f[k] ?? ""} onChange={(e) => setF({ ...f, [k]: e.target.value })} /></label>)}
      <label className="f">Date<input type="date" value={f.cert_date} onChange={(e) => setF({ ...f, cert_date: e.target.value })} /></label>
      <label className="f">VAT withheld<input type="number" value={f.amount ?? ""} onChange={(e) => setF({ ...f, amount: e.target.value })} /></label>
      <button onClick={() => act(() => post("/tax/credits", { ...f, period: `${m}-01` }), (r) => r.warning ?? `${r.cert_no} claimed in ${mlabel(m)}`, () => { setF({ cert_date: f.cert_date }); d.reload(); })}>Record</button></div>
      <p className="small-note">Government bodies withhold VAT when they pay us and send a certificate: it is claimed in the VAT return of <input type="month" value={m} onChange={(e) => setM(e.target.value)} />; against a receivables invoice it also settles that much of the invoice.</p></div>
    <div className="card" style={{ padding: 0 }}><table><tbody>{(d.data ?? []).map((r) => <tr key={r.id}><td className="l mono">{r.cert_no}</td><td className="l">{r.customer_name}<div className="small-note">{r.customer_pin}</div></td>
      <td className="l small-note">{r.invoice_ref ?? ""}{r.receipt_no ? ` · ${r.receipt_no}` : ""}</td><td className="l">{r.cert_date}</td><td><b>{n2(r.amount)}</b></td></tr>)}
      {d.data && !d.data.length && <tr><td className="muted">None for this month.</td></tr>}</tbody></table></div>
  </>;
}

function Settings() {
  const { can } = useAuth();
  const act = useAct();
  const d = useApi<any>("/tax/settings");
  const [s, setS] = useState<any>(null);
  if (!d.data) return <Loading />;
  const st = s ?? d.data.settings;
  return <>
    <div className="card" style={{ padding: 0, marginBottom: 12 }}><table><thead><tr><th className="l">Obligation</th><th>Due day</th><th className="l">Reminders (days before)</th><th className="l">Also remind</th><th className="l">Clears</th><th className="l">Active</th></tr></thead><tbody>
      {d.data.obligations.map((o: any) => <tr key={o.code}><td className="l"><b>{o.code}</b> {o.name}<div className="small-note">{o.note}</div></td><td>{o.due_day}</td>
        <td className="l">{can("tax", "edit") ? <input defaultValue={(o.reminder_days ?? []).join(", ")} style={{ width: 90 }} onBlur={(e) => act(() => put(`/tax/obligations/${o.code}`, { reminder_days: e.target.value.split(",").map((x) => Number(x.trim())).filter((x) => !isNaN(x)) }), "Saved", d.reload)} /> : (o.reminder_days ?? []).join(", ")}</td>
        <td className="l">{can("tax", "edit") ? <input defaultValue={o.notify ?? ""} placeholder="emails" onBlur={(e) => act(() => put(`/tax/obligations/${o.code}`, { notify: e.target.value }), "Saved", d.reload)} /> : o.notify}</td>
        <td className="l mono small-note">{o.liability_account}</td><td className="l">{o.active ? "yes" : "no"}</td></tr>)}</tbody></table></div>
    <div className="card"><h3 style={{ marginTop: 0 }}>Settings</h3><div className="filter-row">
      {[["pin", "Our KRA PIN"], ["notify", "Remind (emails, comma separated)"], ["output_vat_account", "Output VAT"], ["input_vat_account", "Input VAT"], ["whvat_received_account", "VAT withheld by customers"], ["vat_payable_account", "VAT payable to KRA"]].map(([k, l]) =>
        <label key={k} className="f">{l}<input value={st[k] ?? ""} onChange={(e) => setS({ ...st, [k]: e.target.value })} /></label>)}</div>
      {can("tax", "edit") && <button onClick={() => act(() => put("/tax/settings", Object.fromEntries(Object.entries(st).filter(([k]) => k !== "first_period"))), "Saved", () => { setS(null); d.reload(); })}>Save</button>}</div>
  </>;
}
