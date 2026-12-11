/** v4.24: payables — suppliers (payment details under the two-person rule, KRA checks), orders and goods received, supplier invoices
 * (three-way match, eTIMS, withholding), payment vouchers, payment runs (KRA checks, bank file, M-Pesa), withholding returns, ageing. */
import { ReactNode, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { download, openTab, post, put } from "../api";
import { useAuth } from "../auth";
import { RecordDocuments } from "../components/Documents";
import { ErrorBox, Loading, PageHeader, Stat, Tabs, useApi } from "../components/ui";
import { dateTime, n0, n2 } from "../format";
import { Icon } from "../icons";
import { useNotify } from "../notify";

const TONE: Record<string, string> = { DRAFT: "", SUBMITTED: "warn", APPROVED: "ok", PARTLY_PAID: "info", PAID: "ok", CANCELLED: "", REJECTED: "bad", IN_RUN: "info",
  FAILED: "bad", COMPLETED: "ok", PARTLY_RECEIVED: "info", RECEIVED: "ok", CLOSED: "", VALID: "ok", EXEMPT: "info", NOT_FOUND: "bad", MISMATCH: "bad", USED: "bad",
  UNCHECKED: "warn", MATCHED: "ok", VARIANCE: "bad", ACCEPTED: "info", NA: "", ACTIVE: "ok", BLOCKED: "bad", INACTIVE: "" };
const Badge = ({ s, label }: { s: string; label?: string }) => <span className={`badge ${TONE[s] ?? ""}`}>{label ?? s.toLowerCase().replace(/_/g, " ")}</span>;
const today = () => new Date().toISOString().slice(0, 10);

function useAct() {
  const notify = useNotify();
  return async (fn: () => Promise<any>, ok?: string | ((r: any) => string), after?: (r: any) => void) => {
    try {
      const r = await fn();
      if (ok) notify({ tone: r?.warning ? "warning" : "success", title: "Done", text: r?.warning ?? (typeof ok === "function" ? ok(r) : ok) });
      after?.(r);
      return r;
    } catch (e: any) { notify({ tone: "error", title: "Not done", text: e.message }); return null; }
  };
}

function Modal({ title, sub, onClose, children }: { title: ReactNode; sub?: ReactNode; onClose: () => void; children: ReactNode }) {
  return <div className="modal-back" onClick={onClose}><div className="modal wide" onClick={(e) => e.stopPropagation()} role="dialog" aria-modal="true">
    <div className="modal-head"><div style={{ flex: 1 }}><h2 style={{ margin: 0 }}>{title}</h2>{sub && <div className="small-note">{sub}</div>}</div>
      <button className="ghost" onClick={onClose} aria-label="Close"><Icon name="x" size={18} /></button></div>
    <div style={{ marginTop: 10 }}>{children}</div></div></div>;
}

const Q = (label: string) => window.prompt(label) || null;

export default function Payables() {
  const [sp, setSp] = useSearchParams();
  const tab = sp.get("tab") ?? "overview";
  return <>
    <PageHeader title="Payables" sub="Suppliers paid correctly, on time, with KRA happy: every invoice matched to its order and delivery and checked against eTIMS, withholding taken at the right rate, payment details changed only with a second person, and Friday's payments in one approved run." />
    <Tabs tabs={[["overview", "Overview"], ["suppliers", "Suppliers"], ["orders", "Orders & deliveries"], ["invoices", "Invoices"], ["vouchers", "Vouchers"], ["runs", "Payment runs"],
      ["wht", "Withholding"], ["ageing", "Ageing"], ["rules", "Rules"]]} value={tab} onChange={(t) => setSp({ tab: t })} />
    {tab === "overview" && <Overview go={(t) => setSp({ tab: t })} />}
    {tab === "suppliers" && <Suppliers focus={sp.get("s")} />}
    {tab === "orders" && <Orders focus={sp.get("o")} />}
    {tab === "invoices" && <Invoices focus={sp.get("i")} />}
    {tab === "vouchers" && <Vouchers focus={sp.get("v")} />}
    {tab === "runs" && <Runs focus={sp.get("r")} />}
    {tab === "wht" && <Withholding />}
    {tab === "ageing" && <Ageing />}
    {tab === "rules" && <Rules />}
  </>;
}

function Overview({ go }: { go: (t: string) => void }) {
  const d = useApi<any>("/payables");
  if (!d.data) return <><ErrorBox error={d.error} /><Loading /></>;
  const o = d.data, a = o.ageing;
  const max = Math.max(...a.buckets.map(([k]: any) => Number(a.total[k])), 1);
  return <>
    <div className="grid g4" style={{ marginBottom: 12 }}>
      <Stat label="Owed to suppliers" value={`KES ${n0(a.total.total)}`} hint={`${a.suppliers.length} suppliers`} onClick={() => go("ageing")} />
      <Stat label="Overdue or due within 7 days" value={`KES ${n0(o.due_week.reduce((s: number, x: any) => s + Number(x.outstanding), 0))}`} hint={`${o.due_week.length} invoices`} />
      <Stat label="Ready for a payment run" value={`KES ${n0(o.vouchers.to_run_amount)}`} hint={`${o.vouchers.to_run} approved vouchers${o.vouchers.failed ? ` · ${o.vouchers.failed} failed` : ""}`} onClick={() => go("runs")} />
      <Stat label="Waiting" value={n0(Number(o.counts.invoices_waiting) + Number(o.vouchers.waiting) + Number(o.orders.waiting) + Number(o.suppliers.pending_bank))}
        hint={`${o.counts.invoices_waiting} invoices · ${o.vouchers.waiting} vouchers · ${o.orders.waiting} orders · ${o.suppliers.pending_bank} payment details`} />
    </div>
    {(Number(o.counts.etims_missing) > 0 || Number(o.counts.variances) > 0) && <div className="card warn" style={{ marginBottom: 12 }}>
      {Number(o.counts.etims_missing) > 0 && <div><b>{o.counts.etims_missing} invoice(s) without a valid eTIMS number</b> — they cannot be approved or paid. Download the purchases from KRA (KRA eTIMS → Purchases) or ask the supplier. <a onClick={() => go("invoices")}>Open</a></div>}
      {Number(o.counts.variances) > 0 && <div><b>{o.counts.variances} invoice(s) differ from their order or delivery.</b> <a onClick={() => go("invoices")}>Open</a></div>}
    </div>}
    <div className="grid g2" style={{ alignItems: "start" }}>
      <div className="card"><h3 style={{ marginTop: 0 }}>Ageing</h3>
        {a.buckets.map(([k, l]: any) => <div key={k} className="filter-row" style={{ gap: 8, flexWrap: "nowrap", margin: "4px 0" }}>
          <span style={{ width: 110 }}>{l}</span><div style={{ flex: 1, background: "#eef1f5", borderRadius: 4, height: 14 }}>
            <div style={{ width: `${(Number(a.total[k]) / max) * 100}%`, height: 14, borderRadius: 4, background: k === "not_due" ? "#0f766e" : k === "d30" ? "#d4a017" : "#c2410c" }} /></div>
          <b style={{ width: 120, textAlign: "right" }}>{n0(a.total[k])}</b></div>)}</div>
      <div className="card" style={{ padding: 0 }}><div className="drill-bar"><b>Overdue or due within 7 days</b></div><table><tbody>
        {o.due_week.slice(0, 15).map((x: any) => <tr key={x.id}><td className="l">{x.due_date}</td><td className="l">{x.supplier_name}<div className="small-note">{x.supplier_ref}</div></td>
          <td>{n2(x.outstanding)}</td><td className="l">{x.hold ? <Badge s="BLOCKED" label="on hold" /> : <Badge s={x.etims_status} label={`eTIMS ${x.etims_status.toLowerCase().replace("_", " ")}`} />}</td></tr>)}
        {!o.due_week.length && <tr><td className="muted">Nothing due.</td></tr>}</tbody></table></div>
    </div>
  </>;
}

// ------------------------------------------------------------------ suppliers
function Suppliers({ focus }: { focus: string | null }) {
  const [q, setQ] = useState("");
  const d = useApi<any[]>(`/payables/suppliers?q=${encodeURIComponent(q)}`, [q]);
  const [open, setOpen] = useState<string | null>(focus);
  const [edit, setEdit] = useState<any | null>(null);
  return <>
    <div className="card filters"><div className="filter-row"><input placeholder="Name, code or PIN" value={q} onChange={(e) => setQ(e.target.value)} />
      <button onClick={() => setEdit({ supplier_type: "COMPANY", method: "BANK", vat_registered: true, wht_class: "NONE", terms_days: 30, bank: {} })}><Icon name="plus" /> New supplier</button></div></div>
    <div className="card" style={{ padding: 0 }}><table><thead><tr><th className="l">Supplier</th><th className="l">PIN</th><th className="l">Pays by</th><th className="l">Withholding</th><th>Owed</th><th className="l">State</th></tr></thead><tbody>
      {(d.data ?? []).map((s) => <tr key={s.id} className="click" onClick={() => setOpen(String(s.id))}><td className="l">{s.name}<div className="small-note mono">{s.code}</div></td><td className="l mono">{s.pin ?? "—"}</td>
        <td className="l">{s.method.toLowerCase().replace("_", " ")}{s.pending_bank && <span className="badge warn" style={{ marginLeft: 6 }}>new details waiting</span>}</td>
        <td className="l small-note">{s.wht_class !== "NONE" ? s.wht_class.toLowerCase() : ""}{s.vat_registered && !s.whvat_exempt ? " · WHVAT" : ""}</td><td>{n2(s.owed)}</td><td className="l"><Badge s={s.status} /></td></tr>)}</tbody></table></div>
    {open && <SupplierView id={open} onClose={() => setOpen(null)} onChange={d.reload} />}
    {edit && <SupplierEdit s={edit} onClose={() => setEdit(null)} onDone={() => { setEdit(null); d.reload(); }} />}
  </>;
}

const WHT = [["NONE", "goods (none)"], ["PROFESSIONAL", "professional / management 5 %"], ["CONTRACTUAL", "contractual 3 %"], ["RENT", "rent 10 %"], ["COMMISSION", "commission 5 %"]];
function PayFields({ f, set }: { f: any; set: (f: any) => void }) {
  const b = f.bank ?? {}, m = f.mpesa ?? {};
  return <>
    <label className="f">Pay by<select value={f.method} onChange={(e) => set({ ...f, method: e.target.value })}>{["BANK", "MPESA_B2C", "MPESA_PAYBILL", "MPESA_TILL", "CHEQUE"].map((x) => <option key={x} value={x}>{x.toLowerCase().replace("_", " ")}</option>)}</select></label>
    {f.method === "BANK" && <div className="filter-row">{[["bank", "Bank"], ["bank_code", "Bank code"], ["branch_code", "Branch code"], ["account_no", "Account number"], ["account_name", "Account name"]].map(([k, l]) =>
      <label key={k} className="f">{l}<input value={b[k] ?? ""} onChange={(e) => set({ ...f, bank: { ...b, [k]: e.target.value } })} /></label>)}</div>}
    {f.method === "MPESA_B2C" && <label className="f">M-Pesa number<input value={m.phone ?? ""} onChange={(e) => set({ ...f, mpesa: { phone: e.target.value } })} /></label>}
    {f.method === "MPESA_PAYBILL" && <div className="filter-row"><label className="f">Paybill<input value={m.paybill ?? ""} onChange={(e) => set({ ...f, mpesa: { ...m, paybill: e.target.value } })} /></label>
      <label className="f">Account<input value={m.account ?? ""} onChange={(e) => set({ ...f, mpesa: { ...m, account: e.target.value } })} /></label></div>}
    {f.method === "MPESA_TILL" && <label className="f">Till<input value={m.till ?? ""} onChange={(e) => set({ ...f, mpesa: { till: e.target.value } })} /></label>}
    <p className="small-note">Payment details take effect only when another person approves them.</p>
  </>;
}

function SupplierEdit({ s, onClose, onDone }: { s: any; onClose: () => void; onDone: () => void }) {
  const act = useAct();
  const [f, setF] = useState<any>(s);
  const t = (k: string, l: string, extra: any = {}) => <label className="f" {...extra}>{l}<input value={f[k] ?? ""} onChange={(e) => setF({ ...f, [k]: e.target.value })} /></label>;
  return <Modal title={s.id ? s.name : "New supplier"} onClose={onClose}>
    <div className="filter-row">{t("name", "Registered name", { style: { flex: 1 } })}{t("pin", "KRA PIN")}
      <label className="f">Type<select value={f.supplier_type} onChange={(e) => setF({ ...f, supplier_type: e.target.value })}>{["COMPANY", "INDIVIDUAL", "PARTNERSHIP", "GOVERNMENT", "NON_RESIDENT"].map((x) => <option key={x} value={x}>{x.toLowerCase().replace("_", "-")}</option>)}</select></label></div>
    <div className="filter-row">
      <label className="f">Withholding tax<select value={f.wht_class} onChange={(e) => setF({ ...f, wht_class: e.target.value })}>{WHT.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></label>
      <label><input type="checkbox" checked={!!f.vat_registered} onChange={(e) => setF({ ...f, vat_registered: e.target.checked })} /> VAT registered</label>
      <label><input type="checkbox" checked={!!f.whvat_exempt} onChange={(e) => setF({ ...f, whvat_exempt: e.target.checked })} /> exempt from withholding VAT</label>
      {t("terms_days", "Pay within (days)")}{t("tcc_no", "TCC number")}</div>
    <div className="filter-row">{t("email", "Email (remittances)")}{t("phone", "Phone")}{t("contact", "Contact person")}{t("etims_exempt", "No eTIMS invoices because (leave blank)", { style: { flex: 1 } })}</div>
    {!s.id && <PayFields f={f} set={setF} />}
    <button style={{ marginTop: 10 }} onClick={() => act(() => (s.id ? put(`/payables/suppliers/${s.id}`, f) : post("/payables/suppliers", f)), (r) => `${r.code} saved${r.pending_bank ? ": payment details wait for approval" : ""}`, onDone)}>Save</button>
  </Modal>;
}

function SupplierView({ id, onClose, onChange }: { id: string; onClose: () => void; onChange: () => void }) {
  const { can, me } = useAuth();
  const act = useAct();
  const d = useApi<any>(`/payables/suppliers/${encodeURIComponent(id)}`);
  const [pay, setPay] = useState<any | null>(null);
  const [edit, setEdit] = useState(false);
  if (!d.data) return <Modal title="Supplier" onClose={onClose}><ErrorBox error={d.error} /><Loading /></Modal>;
  const s = d.data;
  const done = () => { d.reload(); onChange(); };
  const mine = (p: string) => (p ?? "").toLowerCase() === (me?.username ?? "").toLowerCase();
  const det = (p: any) => p?.bank ? `${p.bank.bank} ${p.bank.account_no} (${p.bank.account_name})` : p?.mpesa ? JSON.stringify(p.mpesa).replace(/[{}"]/g, "") : "—";
  return <Modal title={s.name} sub={`${s.code} · ${s.supplier_type.toLowerCase()} · PIN ${s.pin ?? "—"} · ${s.status.toLowerCase()}`} onClose={onClose}>
    {s.payable_block && <div className="card warn">Not payable: {s.payable_block}</div>}
    <div className="grid g2" style={{ alignItems: "start" }}>
      <div>
        <h3>Payment details</h3><div>{s.method.toLowerCase().replace("_", " ")}: {det({ bank: s.bank, mpesa: s.mpesa })}</div>
        {s.pending_bank && <div className="card warn" style={{ marginTop: 6 }}>Waiting: {s.pending_bank.method.toLowerCase()} {det(s.pending_bank)} — entered by {s.pending_by}, {dateTime(s.pending_at)}
          {can("payables", "approve") && !mine(s.pending_by) && <div className="filter-row" style={{ marginTop: 6 }}><button className="small" onClick={() => act(() => post(`/payables/suppliers/${s.id}/payment-details/approve`, {}), "Approved", done)}>Approve the details</button>
            <button className="ghost small" onClick={() => { const r = Q("Why reject?"); if (r) act(() => post(`/payables/suppliers/${s.id}/payment-details/reject`, { note: r }), "Rejected", done); }}>Reject</button></div>}</div>}
        {can("payables", "add") && <button className="secondary small" style={{ marginTop: 6 }} onClick={() => setPay({ method: s.method, bank: s.bank ?? {}, mpesa: s.mpesa ?? {} })}>Change payment details</button>}
        <h3>KRA</h3>
        <div className="small-note">PIN: {s.last_pin ? <><Badge s={s.last_pin.ok ? "VALID" : "NOT_FOUND"} label={s.last_pin.ok ? "valid" : "not valid"} /> {dateTime(s.last_pin.checked_at)}</> : "not checked"}
          {" · "}TCC {s.tcc_no ?? "—"}: {s.last_tcc ? <><Badge s={s.last_tcc.ok ? "VALID" : "NOT_FOUND"} label={s.last_tcc.ok ? "valid" : "not valid"} /> {dateTime(s.last_tcc.checked_at)}</> : "not checked"}{s.tcc_expiry ? ` · expires ${s.tcc_expiry}` : ""}</div>
        <button className="secondary small" style={{ marginTop: 6 }} onClick={() => act(() => post(`/payables/suppliers/${s.id}/kra-check`), "Checked at KRA", done)}>Check PIN and TCC now</button>
        <div className="small-note" style={{ marginTop: 8 }}>Withholding: {s.wht_class.toLowerCase()} · VAT {s.vat_registered ? "registered" : "not registered"}{s.whvat_exempt ? " · WHVAT exempt" : ""}{s.etims_exempt ? ` · no eTIMS: ${s.etims_exempt}` : ""} · {s.terms_days} days</div>
        {can("payables", "edit") && <div className="filter-row" style={{ marginTop: 8 }}><button className="ghost small" onClick={() => setEdit(true)}>Edit</button>
          {s.status === "ACTIVE" ? <button className="ghost small" onClick={() => { const r = Q("Why block payments to this supplier?"); if (r) act(() => post(`/payables/suppliers/${s.id}/status`, { status: "BLOCKED", reason: r }), "Blocked", done); }}>Block</button>
            : <button className="ghost small" onClick={() => act(() => post(`/payables/suppliers/${s.id}/status`, { status: "ACTIVE", reason: "" }), "Active again", done)}>Unblock</button>}</div>}
      </div>
      <div><h3>Statement</h3><table><tbody><tr><td className="l small-note" colSpan={3}>Opening</td><td>{n2(s.statement.opening)}</td></tr>
        {s.statement.lines.slice(-25).map((l: any, i: number) => <tr key={i}><td className="l small-note">{l.d}</td><td className="l">{l.what} {l.ref}</td><td className={Number(l.amount) < 0 ? "neg" : ""}>{n2(l.amount)}</td><td>{n2(l.balance)}</td></tr>)}
        <tr><td className="l" colSpan={3}><b>Owed</b></td><td><b>{n2(s.statement.closing)}</b></td></tr></tbody></table></div>
    </div>
    <RecordDocuments kind="SUPPLIER" refNo={s.code} defaultType="SUPPLIER_KYC" title="Registration: PIN certificate, TCC, bank letter" compact />
    {pay && <Modal title="New payment details" sub="Take effect only when another person approves them; payments stop until then" onClose={() => setPay(null)}>
      <PayFields f={pay} set={setPay} /><button onClick={() => act(() => post(`/payables/suppliers/${s.id}/payment-details`, pay), "Sent for approval", () => { setPay(null); done(); })}>Send for approval</button></Modal>}
    {edit && <SupplierEdit s={s} onClose={() => setEdit(false)} onDone={() => { setEdit(false); done(); }} />}
  </Modal>;
}

// ------------------------------------------------------------------ orders
function Orders({ focus }: { focus: string | null }) {
  const [f, setF] = useState({ status: "", q: "" });
  const d = useApi<any[]>(`/payables/orders?status=${f.status}&q=${encodeURIComponent(f.q)}`, [f.status, f.q]);
  const [open, setOpen] = useState<string | null>(focus);
  const [nw, setNw] = useState(false);
  return <>
    <div className="card filters"><div className="filter-row">
      <select value={f.status} onChange={(e) => setF({ ...f, status: e.target.value })}>{[["", "all"], ["SUBMITTED", "waiting"], ["APPROVED", "approved"], ["PARTLY_RECEIVED", "partly received"], ["RECEIVED", "received"], ["CLOSED", "closed"]].map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select>
      <input placeholder="Order, supplier, requisition" value={f.q} onChange={(e) => setF({ ...f, q: e.target.value })} />
      <button onClick={() => setNw(true)}><Icon name="plus" /> New order</button></div></div>
    <div className="card" style={{ padding: 0 }}><table><thead><tr><th className="l">Order</th><th className="l">Supplier</th><th className="l">Requisition</th><th>Total</th><th className="l">Deliver by</th><th className="l">State</th></tr></thead><tbody>
      {(d.data ?? []).map((o) => <tr key={o.id} className="click" onClick={() => setOpen(o.po_no)}><td className="l mono">{o.po_no}<div className="small-note">{o.order_date} · {o.created_by}</div></td><td className="l">{o.supplier_name}</td>
        <td className="l mono">{o.req_no ?? ""}</td><td>{n2(o.total)}</td><td className="l">{o.deliver_by ?? ""}</td><td className="l"><Badge s={o.status} /></td></tr>)}</tbody></table></div>
    {nw && <OrderNew onClose={() => setNw(false)} onDone={(o) => { setNw(false); d.reload(); setOpen(o.po_no); }} />}
    {open && <OrderView no={open} onClose={() => setOpen(null)} onChange={d.reload} />}
  </>;
}

function OrderNew({ onClose, onDone }: { onClose: () => void; onDone: (o: any) => void }) {
  const act = useAct();
  const sups = useApi<any[]>("/payables/suppliers?status=ACTIVE");
  const reqs = useApi<any[]>("/budget/requisitions?status=APPROVED");
  const [f, setF] = useState<any>({ supplier_id: "", req_no: "", deliver_by: "", lines: [{ qty: 1, vat_rate: 16 }] });
  const upd = (i: number, k: string, v: any) => setF({ ...f, lines: f.lines.map((l: any, j: number) => (j === i ? { ...l, [k]: v } : l)) });
  return <Modal title="New purchase order" sub="From an approved requisition (its budget is taken over) or typed (it reserves its own budget when approved)" onClose={onClose}>
    <div className="filter-row">
      <label className="f">Supplier<select value={f.supplier_id} onChange={(e) => setF({ ...f, supplier_id: e.target.value })}><option value="">choose…</option>{(sups.data ?? []).map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</select></label>
      <label className="f">From requisition<select value={f.req_no} onChange={(e) => setF({ ...f, req_no: e.target.value })}><option value="">— none: type the lines —</option>{(reqs.data ?? []).map((r) => <option key={r.id} value={r.req_no}>{r.req_no} {r.title} ({n0(r.total)})</option>)}</select></label>
      <label className="f">Deliver by<input type="date" value={f.deliver_by} onChange={(e) => setF({ ...f, deliver_by: e.target.value })} /></label></div>
    {!f.req_no && <><table><thead><tr><th className="l">Item</th><th>Qty</th><th>Unit price</th><th>VAT %</th><th className="l">Account or vote</th><th /></tr></thead><tbody>
      {f.lines.map((l: any, i: number) => <tr key={i}><td className="l"><input value={l.description ?? ""} onChange={(e) => upd(i, "description", e.target.value)} style={{ width: 220 }} /></td>
        <td><input type="number" value={l.qty ?? ""} onChange={(e) => upd(i, "qty", e.target.value)} style={{ width: 70 }} /></td><td><input type="number" value={l.unit_price ?? ""} onChange={(e) => upd(i, "unit_price", e.target.value)} style={{ width: 110 }} /></td>
        <td><input type="number" value={l.vat_rate ?? ""} onChange={(e) => upd(i, "vat_rate", e.target.value)} style={{ width: 60 }} /></td>
        <td className="l"><input placeholder="account" value={l.account_no ?? ""} onChange={(e) => upd(i, "account_no", e.target.value)} style={{ width: 100 }} /> <input placeholder="or vote" value={l.code ?? ""} onChange={(e) => upd(i, "code", e.target.value)} style={{ width: 100 }} /></td>
        <td>{f.lines.length > 1 && <button className="ghost small" onClick={() => setF({ ...f, lines: f.lines.filter((_: any, j: number) => j !== i) })}><Icon name="x" /></button>}</td></tr>)}</tbody></table>
      <button className="ghost small" onClick={() => setF({ ...f, lines: [...f.lines, { qty: 1, vat_rate: 16 }] })}><Icon name="plus" /> Line</button></>}
    <div style={{ marginTop: 10 }}><button onClick={() => act(() => post("/payables/orders", { ...f, lines: f.req_no ? undefined : f.lines }), (o) => `${o.po_no} drafted`, onDone)}>Draft the order</button></div>
  </Modal>;
}

function OrderView({ no, onClose, onChange }: { no: string; onClose: () => void; onChange: () => void }) {
  const { can, me } = useAuth();
  const act = useAct();
  const d = useApi<any>(`/payables/orders/${encodeURIComponent(no)}`, [no]);
  const [rec, setRec] = useState<Record<number, string>>({});
  if (!d.data) return <Modal title={no} onClose={onClose}><ErrorBox error={d.error} /><Loading /></Modal>;
  const o = d.data;
  const done = () => { d.reload(); onChange(); };
  const mine = (o.created_by ?? "").toLowerCase() === (me?.username ?? "").toLowerCase();
  const open = ["APPROVED", "PARTLY_RECEIVED"].includes(o.status);
  return <Modal title={`${o.po_no}: ${o.supplier_name}`} sub={`${o.status.toLowerCase().replace("_", " ")} · ${o.order_date}${o.req_no ? ` · from ${o.req_no}` : ""} · raised by ${o.created_by}`} onClose={onClose}>
    <table><thead><tr><th className="l">#</th><th className="l">Item</th><th>Ordered</th><th>Received</th><th>Invoiced</th><th>Price</th><th>VAT</th><th className="l">Account / vote</th>{open && can("payables", "add") && <th>Receive now</th>}</tr></thead><tbody>
      {o.lines.map((l: any) => <tr key={l.n}><td className="l">{l.n}</td><td className="l">{l.description}</td><td>{n2(l.qty)}</td><td>{n2(l.received)}</td><td>{n2(l.invoiced)}</td><td>{n2(l.unit_price)}</td><td>{l.vat_rate}%</td>
        <td className="l mono small-note">{l.account_no}{l.code ? ` · ${l.code}` : ""}</td>
        {open && can("payables", "add") && <td><input type="number" style={{ width: 80 }} value={rec[l.n] ?? ""} placeholder={String(Math.max(l.qty - l.received, 0))} onChange={(e) => setRec({ ...rec, [l.n]: e.target.value })} /></td>}</tr>)}
      <tr><td colSpan={5} className="l"><b>Total</b> (VAT {n2(o.vat)})</td><td colSpan={4}><b>{n2(o.total)}</b></td></tr></tbody></table>
    {o.commitments.length > 0 && <div className="small-note">Budget held: {o.commitments.map((c: any) => `${c.code} ${n0(c.amount)} (spent ${n0(c.consumed)}, ${c.status.toLowerCase()})`).join(" · ")}</div>}
    {o.grns.length > 0 && <><h3>Deliveries</h3><table><tbody>{o.grns.map((g: any) => <tr key={g.id}><td className="l mono">{g.grn_no}</td><td className="l">{g.received_on} · {g.received_by}</td><td>{n2(g.value)}</td><td className="l"><Badge s={g.status === "POSTED" ? "RECEIVED" : "CANCELLED"} label={g.status.toLowerCase()} /></td>
      <td>{g.status === "POSTED" && can("payables", "approve") && <button className="ghost small" onClick={() => { const r = Q("Why reverse this delivery?"); if (r) act(() => post(`/payables/grns/${g.id}/reverse`, { reason: r }), "Reversed", done); }}>Reverse</button>}</td></tr>)}</tbody></table></>}
    {o.invoices.length > 0 && <div className="small-note">Invoices: {o.invoices.map((i: any) => `${i.supplier_ref} (${i.inv_no}, ${i.status.toLowerCase()})`).join(" · ")}</div>}
    <RecordDocuments kind="PURCHASE_ORDER" refNo={o.po_no} defaultType="DELIVERY_NOTE" title="Quotation, delivery notes" compact />
    <div className="filter-row" style={{ marginTop: 10 }}>
      {o.status === "DRAFT" && <button onClick={() => act(() => post(`/payables/orders/${o.id}/submit`), "Sent for approval", done)}>Send for approval</button>}
      {o.status === "SUBMITTED" && can("payables", "approve") && !mine && <><button onClick={() => act(() => post(`/payables/orders/${o.id}/approve`, {}), "Approved: budget committed", done)}>Approve</button>
        <button className="secondary" onClick={() => { const r = Q("Why reject?"); if (r) act(() => post(`/payables/orders/${o.id}/reject`, { note: r }), "Rejected", done); }}>Reject</button></>}
      {open && can("payables", "add") && <button onClick={() => act(() => post(`/payables/orders/${o.id}/receive`, { lines: Object.entries(rec).map(([n, q]) => ({ n: Number(n), qty: Number(q) })).filter((x) => x.qty > 0) }),
        (r) => `${r.grn.grn_no} posted: ${n2(r.grn.value)} to goods received not invoiced`, () => { setRec({}); done(); })}>Record the delivery</button>}
      {["DRAFT", "SUBMITTED", "APPROVED", "PARTLY_RECEIVED", "RECEIVED"].includes(o.status) && can("payables", "add") &&
        <button className="ghost" onClick={() => { const r = Q(o.grns.length ? "Close the order short? Say why (the budget not spent goes back)" : "Cancel the order? Say why"); if (r) act(() => post(`/payables/orders/${o.id}/cancel`, { reason: r }), "Done", done); }}>{o.grns.length ? "Close short" : "Cancel"}</button>}
    </div>
  </Modal>;
}

// ------------------------------------------------------------------ invoices
function Invoices({ focus }: { focus: string | null }) {
  const [f, setF] = useState({ status: "", q: "" });
  const d = useApi<any[]>(`/payables/invoices?status=${f.status}&q=${encodeURIComponent(f.q)}`, [f.status, f.q]);
  const [open, setOpen] = useState<string | null>(focus);
  const [nw, setNw] = useState(false);
  return <>
    <div className="card filters"><div className="filter-row">
      <select value={f.status} onChange={(e) => setF({ ...f, status: e.target.value })}>{[["", "all"], ["DRAFT", "drafts"], ["SUBMITTED", "waiting"], ["OPEN", "approved, unpaid"], ["PAID", "paid"]].map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select>
      <input placeholder="Invoice, supplier, eTIMS number" value={f.q} onChange={(e) => setF({ ...f, q: e.target.value })} />
      <button onClick={() => setNw(true)}><Icon name="plus" /> Capture an invoice</button></div></div>
    <div className="card" style={{ padding: 0 }}><table><thead><tr><th className="l">Invoice</th><th className="l">Supplier</th><th className="l">Order</th><th>Total</th><th>Outstanding</th><th className="l">Due</th><th className="l">eTIMS</th><th className="l">Match</th><th className="l">State</th></tr></thead><tbody>
      {(d.data ?? []).map((i) => <tr key={i.id} className="click" onClick={() => setOpen(i.inv_no)}><td className="l">{i.supplier_ref}<div className="small-note mono">{i.inv_no}{i.kind === "CREDIT_NOTE" ? " · credit note" : ""}</div></td>
        <td className="l">{i.supplier_name}</td><td className="l mono">{i.po_no ?? ""}</td><td>{n2(i.total)}</td><td>{n2(i.outstanding)}</td><td className="l">{i.due_date}</td>
        <td className="l"><Badge s={i.etims_status} /></td><td className="l">{i.match_status !== "NA" && <Badge s={i.match_status} />}</td><td className="l"><Badge s={i.status} />{i.hold && <Badge s="BLOCKED" label="hold" />}</td></tr>)}</tbody></table></div>
    {nw && <InvoiceNew onClose={() => setNw(false)} onDone={(i) => { setNw(false); d.reload(); setOpen(i.inv_no); }} />}
    {open && <InvoiceView no={open} onClose={() => setOpen(null)} onChange={d.reload} />}
  </>;
}

function InvoiceNew({ onClose, onDone }: { onClose: () => void; onDone: (i: any) => void }) {
  const act = useAct();
  const sups = useApi<any[]>("/payables/suppliers?status=ACTIVE");
  const [f, setF] = useState<any>({ supplier_id: "", kind: "INVOICE", supplier_ref: "", inv_date: today(), etims_no: "", po_id: "", total: "", lines: [{ qty: 1, vat_rate: 16 }] });
  const ords = useApi<any[]>(f.supplier_id ? `/payables/orders?supplier_id=${f.supplier_id}` : null, [f.supplier_id]);
  const po = useApi<any>(f.po_id ? `/payables/orders/${f.po_id}` : null, [f.po_id]);
  const upd = (i: number, k: string, v: any) => setF({ ...f, lines: f.lines.map((l: any, j: number) => (j === i ? { ...l, [k]: v } : l)) });
  const usePo = () => po.data && setF({ ...f, lines: po.data.lines.filter((l: any) => l.received > l.invoiced).map((l: any) => ({ po_line: l.n, description: l.description, qty: l.received - l.invoiced, unit_price: l.unit_price, vat_rate: l.vat_rate })) });
  const sum = f.lines.reduce((s: number, l: any) => s + Number(l.qty || 0) * Number(l.unit_price || 0) * (1 + Number(l.vat_rate || 0) / 100), 0);
  return <Modal title="Capture a supplier invoice" sub="Copy the eTIMS (KRA control unit) invoice number from the supplier's invoice: it is checked against what KRA holds" onClose={onClose}>
    <div className="filter-row">
      <label className="f">Supplier<select value={f.supplier_id} onChange={(e) => setF({ ...f, supplier_id: e.target.value, po_id: "" })}><option value="">choose…</option>{(sups.data ?? []).map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</select></label>
      <label className="f">Kind<select value={f.kind} onChange={(e) => setF({ ...f, kind: e.target.value })}><option value="INVOICE">invoice</option><option value="CREDIT_NOTE">credit note</option></select></label>
      <label className="f">Their number<input value={f.supplier_ref} onChange={(e) => setF({ ...f, supplier_ref: e.target.value })} /></label>
      <label className="f">Date<input type="date" value={f.inv_date} onChange={(e) => setF({ ...f, inv_date: e.target.value })} /></label>
      <label className="f">eTIMS invoice number<input value={f.etims_no} onChange={(e) => setF({ ...f, etims_no: e.target.value })} /></label>
      <label className="f">Total on the invoice<input type="number" value={f.total} onChange={(e) => setF({ ...f, total: e.target.value })} /></label></div>
    <div className="filter-row"><label className="f">Against order<select value={f.po_id} onChange={(e) => setF({ ...f, po_id: e.target.value })}><option value="">— no order (services, utilities) —</option>
      {(ords.data ?? []).filter((o) => ["APPROVED", "PARTLY_RECEIVED", "RECEIVED"].includes(o.status)).map((o) => <option key={o.id} value={o.id}>{o.po_no} ({n0(o.total)})</option>)}</select></label>
      {po.data && <button className="secondary small" onClick={usePo}>Bill what was received and not yet invoiced</button>}</div>
    <table><thead><tr><th className="l">Line</th><th>Qty</th><th>Unit price</th><th>VAT %</th><th className="l">{f.po_id ? "Order line" : "Account or vote"}</th><th className="l">Withholding</th><th /></tr></thead><tbody>
      {f.lines.map((l: any, i: number) => <tr key={i}><td className="l"><input value={l.description ?? ""} onChange={(e) => upd(i, "description", e.target.value)} style={{ width: 200 }} /></td>
        <td><input type="number" value={l.qty ?? ""} onChange={(e) => upd(i, "qty", e.target.value)} style={{ width: 70 }} /></td><td><input type="number" value={l.unit_price ?? ""} onChange={(e) => upd(i, "unit_price", e.target.value)} style={{ width: 110 }} /></td>
        <td><input type="number" value={l.vat_rate ?? ""} onChange={(e) => upd(i, "vat_rate", e.target.value)} style={{ width: 60 }} /></td>
        <td className="l">{f.po_id ? <input type="number" value={l.po_line ?? ""} onChange={(e) => upd(i, "po_line", e.target.value)} style={{ width: 60 }} /> :
          <><input placeholder="account" value={l.account_no ?? ""} onChange={(e) => upd(i, "account_no", e.target.value)} style={{ width: 100 }} /> <input placeholder="or vote" value={l.code ?? ""} onChange={(e) => upd(i, "code", e.target.value)} style={{ width: 90 }} /></>}</td>
        <td className="l"><select value={l.wht_class ?? ""} onChange={(e) => upd(i, "wht_class", e.target.value)}><option value="">supplier's</option>{WHT.map(([v, lb]) => <option key={v} value={v}>{lb}</option>)}</select></td>
        <td>{f.lines.length > 1 && <button className="ghost small" onClick={() => setF({ ...f, lines: f.lines.filter((_: any, j: number) => j !== i) })}><Icon name="x" /></button>}</td></tr>)}</tbody></table>
    <div className="filter-row"><button className="ghost small" onClick={() => setF({ ...f, lines: [...f.lines, { qty: 1, vat_rate: 16 }] })}><Icon name="plus" /> Line</button>
      <b style={{ marginLeft: "auto" }} className={f.total && Math.abs(sum - Number(f.total)) > 1 ? "neg" : ""}>Lines with VAT {n2(sum)}</b></div>
    <button style={{ marginTop: 10 }} onClick={() => act(() => post("/payables/invoices", { ...f, po_id: f.po_id || undefined, total: f.total || undefined }), (i) => `${i.inv_no}: eTIMS ${i.etims_status.toLowerCase().replace("_", " ")}${i.match_status !== "NA" ? `, match ${i.match_status.toLowerCase()}` : ""}`, onDone)}>Capture</button>
  </Modal>;
}

function InvoiceView({ no, onClose, onChange }: { no: string; onClose: () => void; onChange: () => void }) {
  const { can, me } = useAuth();
  const act = useAct();
  const d = useApi<any>(`/payables/invoices/${encodeURIComponent(no)}`, [no]);
  if (!d.data) return <Modal title={no} onClose={onClose}><ErrorBox error={d.error} /><Loading /></Modal>;
  const i = d.data;
  const done = () => { d.reload(); onChange(); };
  const mine = (i.created_by ?? "").toLowerCase() === (me?.username ?? "").toLowerCase();
  const m = i.match ?? {};
  return <Modal title={`${i.supplier_name}: ${i.supplier_ref}`} sub={`${i.inv_no} · ${i.inv_date} · due ${i.due_date}${i.po_no ? ` · order ${i.po_no}` : ""} · ${i.status.toLowerCase().replace("_", " ")} · captured by ${i.created_by}`} onClose={onClose}>
    {i.payable_block && i.status !== "PAID" && <div className="card warn">Cannot be approved or paid: {i.payable_block}</div>}
    <div className="grid g4"><Stat label="Total" value={n2(i.total)} hint={`VAT ${n2(i.vat)}`} /><Stat label="Withholding tax" value={n2(i.wht)} /><Stat label="Withholding VAT" value={n2(i.whvat)} />
      <Stat label="Net to pay" value={n2(Number(i.total) - Number(i.wht) - Number(i.whvat))} hint={Number(i.paid) ? `paid ${n2(i.paid)}` : ""} /></div>
    <div className="filter-row" style={{ margin: "8px 0" }}><span>eTIMS {i.etims_no ?? "—"}: <Badge s={i.etims_status} /></span><span className="small-note">{i.etims_note}</span>
      {["DRAFT", "SUBMITTED"].includes(i.status) && <button className="ghost small" onClick={() => act(() => post(`/payables/invoices/${i.id}/refresh`), "Checked again", done)}>Check again</button>}</div>
    {m.lines && <><h3>Three-way match <Badge s={i.match_status} /></h3><table><thead><tr><th className="l">Order line</th><th>Ordered</th><th>Received</th><th>Billed before</th><th>Billed now</th><th>Order price</th><th>Invoice price</th><th className="l">Result</th></tr></thead><tbody>
      {m.lines.map((x: any, k: number) => <tr key={k}><td className="l">{x.po_line ?? ""} {x.description}</td><td>{n2(x.ordered)}</td><td>{n2(x.received)}</td><td>{n2(x.billed_before)}</td><td>{n2(x.qty)}</td><td>{n2(x.order_price)}</td><td>{n2(x.price)}</td>
        <td className="l"><span className={x.result === "OK" ? "badge ok" : "badge bad"}>{x.result}</span></td></tr>)}</tbody></table>
      {i.variance_note && <div className="small-note">Variance accepted by {i.variance_by}: {i.variance_note}</div>}</>}
    {!m.lines && <table><tbody>{i.lines.map((l: any, k: number) => <tr key={k}><td className="l">{l.description}</td><td>{n2(l.qty)} × {n2(l.unit_price)}</td><td>VAT {l.vat_rate}%</td><td className="l mono small-note">{l.account_no}{l.code ? ` · ${l.code}` : ""}</td></tr>)}</tbody></table>}
    {m.taxes?.length > 0 && <div className="small-note" style={{ marginTop: 6 }}>{m.taxes.map((t: any) => `${t.kind === "WHT" ? `Withholding tax (${t.label})` : "Withholding VAT"}: ${t.rate}% of ${n0(t.base)} = ${n2(t.amount)}${t.note ? ` — ${t.note}` : ""}`).join(" · ")}</div>}
    <RecordDocuments kind="AP_INVOICE" refNo={i.inv_no} defaultType="SUPPLIER_INVOICE" title="The supplier's invoice" readOnly={!["DRAFT", "SUBMITTED"].includes(i.status)} compact />
    <div className="filter-row" style={{ marginTop: 10 }}>
      {i.status === "DRAFT" && <button onClick={() => act(() => post(`/payables/invoices/${i.id}/submit`), "Sent for approval", done)}>Send for approval</button>}
      {i.match_status === "VARIANCE" && can("payables", "approve") && !mine && <button className="secondary" onClick={() => { const r = Q("Why is the difference accepted?"); if (r) act(() => post(`/payables/invoices/${i.id}/accept-variance`, { note: r }), "Variance accepted", done); }}>Accept the variance</button>}
      {i.status === "SUBMITTED" && can("payables", "approve") && !mine && <><button disabled={!!i.payable_block} onClick={() => act(() => post(`/payables/invoices/${i.id}/approve`, {}), "Approved and posted", done)}>Approve</button>
        <button className="secondary" onClick={() => { const r = Q("Why reject?"); if (r) act(() => post(`/payables/invoices/${i.id}/reject`, { note: r }), "Rejected", done); }}>Reject</button></>}
      {["APPROVED", "PARTLY_PAID"].includes(i.status) && can("payables", "add") && <button className="ghost" onClick={() => { if (i.hold) act(() => post(`/payables/invoices/${i.id}/hold`, { hold: false }), "Released from hold", done); else { const r = Q("Why hold payment?"); if (r) act(() => post(`/payables/invoices/${i.id}/hold`, { hold: true, reason: r }), "Held", done); } }}>{i.hold ? "Take off hold" : "Hold payment"}</button>}
      {["DRAFT", "SUBMITTED"].includes(i.status) && <button className="ghost" onClick={() => { const r = Q("Cancel this invoice? Say why"); if (r) act(() => post(`/payables/invoices/${i.id}/cancel`, { reason: r }), "Cancelled", done); }}>Cancel</button>}
    </div>
  </Modal>;
}

// ------------------------------------------------------------------ vouchers
function Vouchers({ focus }: { focus: string | null }) {
  const { can, me } = useAuth();
  const act = useAct();
  const [status, setStatus] = useState("");
  const d = useApi<any[]>(`/payables/vouchers?status=${status}`, [status]);
  const sups = useApi<any[]>("/payables/suppliers?status=ACTIVE");
  const [sid, setSid] = useState("");
  const [open, setOpen] = useState<string | null>(focus);
  const owed = (sups.data ?? []).filter((s) => Number(s.owed) > 0);
  return <>
    <div className="card filters"><div className="filter-row">
      <select value={status} onChange={(e) => setStatus(e.target.value)}>{[["", "all"], ["SUBMITTED", "waiting"], ["APPROVED", "approved"], ["IN_RUN", "in a run"], ["PAID", "paid"], ["FAILED", "failed"]].map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select>
      {can("payables", "add") && <><select value={sid} onChange={(e) => setSid(e.target.value)}><option value="">pay a supplier…</option>{owed.map((s) => <option key={s.id} value={s.id}>{s.name} ({n0(s.owed)})</option>)}</select>
        <button disabled={!sid} onClick={() => act(() => post("/payables/vouchers", { supplier_id: Number(sid) }), (v) => `${v.voucher_no}: net ${n2(v.net)} after withholding`, () => { setSid(""); d.reload(); })}>Prepare a voucher</button>
        <button className="secondary" onClick={async () => { let n = 0; for (const s of owed) { const r = await act(() => post("/payables/vouchers", { supplier_id: s.id })); if (r) n++; } act(async () => ({ n }), (r) => `${r.n} vouchers prepared`, d.reload); }}>Prepare for every supplier owed</button></>}
    </div></div>
    <div className="card" style={{ padding: 0 }}><table><thead><tr><th className="l">Voucher</th><th className="l">Supplier</th><th>Gross</th><th>Withholding</th><th>Net</th><th className="l">By</th><th className="l">State</th><th /></tr></thead><tbody>
      {(d.data ?? []).map((v) => <tr key={v.id}><td className="l mono click" onClick={() => setOpen(v.voucher_no)}>{v.voucher_no}<div className="small-note">{dateTime(v.prepared_at)}</div></td><td className="l">{v.supplier_name}<div className="small-note">{v.method.toLowerCase().replace("_", " ")}</div></td>
        <td>{n2(v.gross)}</td><td>{n2(Number(v.wht) + Number(v.whvat))}</td><td><b>{n2(v.net)}</b></td><td className="l small-note">{v.prepared_by}</td><td className="l"><Badge s={v.status} />{v.fail_reason && <div className="small-note">{v.fail_reason.slice(0, 60)}</div>}</td>
        <td style={{ whiteSpace: "nowrap" }}>{v.status === "SUBMITTED" && can("payables", "approve") && v.prepared_by.toLowerCase() !== (me?.username ?? "").toLowerCase() && <>
          <button className="small" onClick={() => act(() => post(`/payables/vouchers/${v.id}/approve`, {}), "Approved", d.reload)}>Approve</button>
          <button className="ghost small" onClick={() => { const r = Q("Why reject?"); if (r) act(() => post(`/payables/vouchers/${v.id}/reject`, { note: r }), "Rejected", d.reload); }}>Reject</button></>}
          {v.status === "FAILED" && <button className="ghost small" onClick={() => act(() => post(`/payables/vouchers/${v.id}/retry`), "Back to approved", d.reload)}>Pay in the next run</button>}
          {v.status === "PAID" && <button className="ghost small" onClick={() => openTab(`/payables/vouchers/${v.id}/remittance.pdf`)}>Remittance</button>}</td></tr>)}</tbody></table></div>
    {open && <VoucherView no={open} onClose={() => setOpen(null)} />}
  </>;
}

function VoucherView({ no, onClose }: { no: string; onClose: () => void }) {
  const d = useApi<any>(`/payables/vouchers/${encodeURIComponent(no)}`, [no]);
  if (!d.data) return <Modal title={no} onClose={onClose}><Loading /></Modal>;
  const v = d.data;
  return <Modal title={`${v.voucher_no}: ${v.supplier_name}`} sub={`${v.status.toLowerCase()} · prepared by ${v.prepared_by}${v.decided_by ? ` · approved by ${v.decided_by}` : ""}${v.pay_ref ? ` · ${v.pay_ref}` : ""}`} onClose={onClose}>
    <table><tbody>{v.items.map((it: any) => <tr key={it.invoice_id}><td className="l">{it.kind === "CREDIT_NOTE" ? "Credit note" : "Invoice"} {it.supplier_ref} <span className="small-note mono">{it.inv_no}</span></td><td>{n2(it.amount * it.sign)}</td>
      <td className="small-note">WHT {n2(it.wht)} · WHVAT {n2(it.whvat)}</td></tr>)}
      <tr><td className="l">Gross</td><td>{n2(v.gross)}</td><td /></tr><tr><td className="l">Less withholding tax / VAT</td><td>{n2(Number(v.wht) + Number(v.whvat))}</td><td /></tr><tr><td className="l"><b>Net</b></td><td><b>{n2(v.net)}</b></td><td /></tr></tbody></table>
    {v.certs.length > 0 && <div className="small-note" style={{ marginTop: 6 }}>Certificates: {v.certs.map((c: any) => `${c.cert_no} (${c.kind} ${n2(c.amount)})`).join(" · ")}</div>}
    <RecordDocuments kind="AP_VOUCHER" refNo={v.voucher_no} title="Certificates and support" readOnly compact />
  </Modal>;
}

// ------------------------------------------------------------------ runs
function Runs({ focus }: { focus: string | null }) {
  const { can } = useAuth();
  const act = useAct();
  const d = useApi<any[]>("/payables/runs");
  const accs = useApi<any[]>("/cash/accounts");
  const ready = useApi<any[]>("/payables/vouchers?status=APPROVED");
  const [f, setF] = useState<any>({ cash_account: "", pay_date: today(), format: "PESALINK_CSV" });
  const [open, setOpen] = useState<string | null>(focus);
  return <>
    {can("payables", "add") && <div className="card" style={{ marginBottom: 12 }}><h3 style={{ marginTop: 0 }}>New payment run</h3><div className="filter-row">
      <label className="f">Pay from<select value={f.cash_account} onChange={(e) => setF({ ...f, cash_account: e.target.value })}><option value="">choose…</option>{(accs.data ?? []).filter((a) => a.kind !== "PETTY_CASH").map((a) => <option key={a.id} value={a.id}>{a.code} ({n0(a.book_balance)})</option>)}</select></label>
      <label className="f">On<input type="date" value={f.pay_date} onChange={(e) => setF({ ...f, pay_date: e.target.value })} /></label>
      <label className="f">Bank file<select value={f.format} onChange={(e) => setF({ ...f, format: e.target.value })}><option value="PESALINK_CSV">PesaLink bulk (CSV)</option><option value="PAIN001">ISO 20022 pain.001 (host-to-host)</option><option value="BANK_CSV">bank CSV</option></select></label>
      <span>{ready.data?.length ?? 0} approved vouchers, KES {n0((ready.data ?? []).reduce((s, v) => s + Number(v.net), 0))}</span>
      <button disabled={!f.cash_account || !ready.data?.length} onClick={() => act(() => post("/payables/runs", f), (r) => `${r.run_no}: ${r.count} payments`, (r) => { d.reload(); ready.reload(); setOpen(r.run_no); })}>Make up the run</button></div></div>}
    <div className="card" style={{ padding: 0 }}><table><thead><tr><th className="l">Run</th><th className="l">Pay on</th><th className="l">From</th><th>Payments</th><th>Total</th><th className="l">State</th></tr></thead><tbody>
      {(d.data ?? []).map((r) => <tr key={r.id} className="click" onClick={() => setOpen(r.run_no)}><td className="l mono">{r.run_no}<div className="small-note">{r.created_by}</div></td><td className="l">{r.pay_date}</td><td className="l">{r.account_code}</td><td>{r.count}</td><td>{n2(r.total)}</td><td className="l"><Badge s={r.status} /></td></tr>)}</tbody></table></div>
    {open && <RunView no={open} onClose={() => setOpen(null)} onChange={() => { d.reload(); ready.reload(); }} />}
  </>;
}

function RunView({ no, onClose, onChange }: { no: string; onClose: () => void; onChange: () => void }) {
  const { can, me } = useAuth();
  const act = useAct();
  const d = useApi<any>(`/payables/runs/${encodeURIComponent(no)}`, [no]);
  if (!d.data) return <Modal title={no} onClose={onClose}><Loading /></Modal>;
  const r = d.data;
  const done = () => { d.reload(); onChange(); };
  const checks = r.checks ?? {};
  const mine = (r.created_by ?? "").toLowerCase() === (me?.username ?? "").toLowerCase();
  const bad = Object.values(checks).filter((c: any) => !c.ok).length;
  return <Modal title={`${r.run_no}: ${r.count} payments, KES ${n2(r.total)}`} sub={`${r.status.toLowerCase()} · pay on ${r.pay_date} from ${r.account.code} · ${r.format.replace("_", " ").toLowerCase()} · made up by ${r.created_by}`} onClose={onClose}>
    <table><thead><tr><th className="l">Voucher</th><th className="l">Supplier</th><th className="l">By</th><th>Net</th><th className="l">KRA</th><th className="l">State</th><th /></tr></thead><tbody>
      {r.vouchers.map((v: any) => { const c: any = checks[String(v.supplier_id)];
        return <tr key={v.id}><td className="l mono">{v.voucher_no}</td><td className="l">{v.supplier_name}</td><td className="l">{v.method.toLowerCase().replace("_", " ")}</td><td>{n2(v.net)}</td>
          <td className="l">{c ? (c.ok ? <Badge s="VALID" label="PIN and TCC valid" /> : <><Badge s="NOT_FOUND" label="not payable" /><div className="small-note">{c.blocked ?? (c.PIN?.ok === false ? "PIN not valid" : c.TCC?.ok === false ? "no valid TCC" : c.PIN?.error ?? c.TCC?.error ?? "")}</div></>) : <span className="small-note">not checked</span>}</td>
          <td className="l"><Badge s={v.status} />{v.pay_ref && <div className="small-note">{v.pay_ref}</div>}</td>
          <td>{["DRAFT", "SUBMITTED"].includes(r.status) && can("payables", "add") && <button className="ghost small" onClick={() => act(() => post(`/payables/runs/${r.id}/remove/${v.id}`), "Taken out", done)}>Take out</button>}</td></tr>; })}</tbody></table>
    <div className="filter-row" style={{ marginTop: 10 }}>
      {["DRAFT", "SUBMITTED"].includes(r.status) && <button className={r.status === "DRAFT" ? "" : "secondary"} onClick={() => act(() => post(`/payables/runs/${r.id}/kra-check`), "Checked at KRA", done)}>Check every supplier at KRA</button>}
      {r.status === "SUBMITTED" && can("payables", "approve") && !mine && <button disabled={bad > 0} title={bad ? "Take out the suppliers KRA does not clear" : ""}
        onClick={() => act(() => post(`/payables/runs/${r.id}/approve`, {}), "Approved: bank file written, M-Pesa sent, remittances queued", done)}>Approve the run</button>}
      {r.status === "SUBMITTED" && mine && <span className="small-note">You made up the run: another person approves it.</span>}
      {["APPROVED", "COMPLETED"].includes(r.status) && r.file_sha && <><button className="secondary" onClick={() => download(`/payables/runs/${r.id}/file`)}><Icon name="download" /> Bank file</button>
        <span className="small-note mono">SHA-256 {r.file_sha.slice(0, 16)}…</span></>}
    </div>
  </Modal>;
}

// ------------------------------------------------------------------ withholding, ageing, rules
function Withholding() {
  const [m, setM] = useState(today().slice(0, 7));
  const [kind, setKind] = useState("WHT");
  const d = useApi<any>(`/payables/wht?month=${m}-01&kind=${kind}`, [m, kind]);
  return <>
    <div className="card filters"><div className="filter-row"><input type="month" value={m} onChange={(e) => setM(e.target.value)} />
      <select value={kind} onChange={(e) => setKind(e.target.value)}><option value="WHT">withholding income tax</option><option value="WHVAT">withholding VAT</option></select>
      {d.data && <><b>KES {n2(d.data.total)}</b><span className="small-note">to remit by {d.data.due}</span></>}
      <button className="secondary" onClick={() => download(`/payables/wht/export?month=${m}-01&kind=${kind}`)}><Icon name="download" /> CSV for iTax</button></div></div>
    <div className="card" style={{ padding: 0 }}><table><thead><tr><th className="l">Certificate</th><th className="l">Supplier</th><th className="l">PIN</th><th>Taxable</th><th>Rate</th><th>Withheld</th><th className="l">Voucher</th></tr></thead><tbody>
      {(d.data?.rows ?? []).map((r: any) => <tr key={r.cert_no}><td className="l mono">{r.cert_no}</td><td className="l">{r.name}</td><td className="l mono">{r.pin}</td><td>{n2(r.taxable)}</td><td>{n2(r.rate)}%</td><td>{n2(r.amount)}</td><td className="l mono">{r.voucher_no}</td></tr>)}
      {d.data && !d.data.rows.length && <tr><td colSpan={7} className="muted">Nothing withheld this month.</td></tr>}</tbody></table></div>
  </>;
}

function Ageing() {
  const d = useApi<any>("/payables/ageing");
  if (!d.data) return <Loading />;
  const a = d.data;
  return <div className="card" style={{ padding: 0 }}><table><thead><tr><th className="l">Supplier</th>{a.buckets.map(([k, l]: any) => <th key={k}>{l}</th>)}<th>Total</th></tr></thead><tbody>
    {a.suppliers.map((s: any) => <tr key={s.supplier_id}><td className="l">{s.name}<div className="small-note mono">{s.code}</div></td>{a.buckets.map(([k]: any) => <td key={k} className={k !== "not_due" && Number(s[k]) ? "neg" : ""}>{Number(s[k]) ? n0(s[k]) : ""}</td>)}<td><b>{n0(s.total)}</b></td></tr>)}
    <tr className="total"><td className="l"><b>Total</b></td>{a.buckets.map(([k]: any) => <td key={k}><b>{n0(a.total[k])}</b></td>)}<td><b>{n0(a.total.total)}</b></td></tr></tbody></table></div>;
}

function Rules() {
  const { can } = useAuth();
  const act = useAct();
  const d = useApi<any>("/payables/settings");
  const [f, setF] = useState<any | null>(null);
  const s = f ?? d.data;
  if (!s) return <Loading />;
  const ed = can("payables", "edit");
  const num = (k: string, l: string) => <label className="f">{l}<input type="number" value={s[k]} disabled={!ed} onChange={(e) => setF({ ...s, [k]: e.target.value })} style={{ width: 110 }} /></label>;
  const chk = (k: string, l: string) => <label><input type="checkbox" checked={!!s[k]} disabled={!ed} onChange={(e) => setF({ ...s, [k]: e.target.checked })} /> {l}</label>;
  return <div className="card">
    <div className="filter-row">{num("whvat_rate", "Withholding VAT rate (%) — gazetted")}{num("vat_rate", "VAT rate (%)")}{chk("whvat_agent", "We are an appointed withholding VAT agent")}{chk("input_vat_recoverable", "Input VAT can be claimed back")}</div>
    <div className="filter-row">{num("qty_tolerance_pct", "Quantity tolerance (%)")}{num("price_tolerance_pct", "Price tolerance (%)")}{num("price_tolerance_abs", "Price tolerance (KES)")}{num("etims_total_tolerance", "eTIMS total tolerance (KES)")}</div>
    <div className="filter-row">{chk("etims_required", "Pay only invoices with a valid eTIMS number")}{chk("tcc_required", "Pay only suppliers with a valid TCC")}{num("check_days", "Reuse a KRA check for (days)")}</div>
    <h3>Withholding tax rates</h3><table><tbody>{(s.wht_classes ?? []).map((w: any) => <tr key={w.id}><td className="l">{w.label}</td><td>{w.resident ? "resident" : "non-resident"}</td><td>{w.rate}%</td><td>{Number(w.threshold) ? `from ${n0(w.threshold)} a month` : ""}</td><td className="small-note">{w.note}</td></tr>)}</tbody></table>
    {ed && f && <button style={{ marginTop: 10 }} onClick={() => { const { wht_classes, ...body } = f; void wht_classes; act(() => put("/payables/settings", body), "Saved", () => { setF(null); d.reload(); }); }}>Save the rules</button>}
  </div>;
}
