/* v4.6 customer account hub (web portal and customer app): everything about one account registered to the customer, read live
   from the same ledger staff use — balance and what is due, bills with a plain-language explanation, statement, payments with
   receipts, invoices, adjustments, readings (send your own with a photo), tickets, agreements and alert settings — and paying
   from any of them with live status until the receipt exists. */
import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { Bar, CartesianGrid, Cell, ComposedChart, Line, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { get, post, put } from "../api";
import { dateTime, kes, month, monthShort, n0 } from "../format";

const bal$ = (b: number) => (b < 0 ? `${kes(-b)} in credit` : kes(b));
const openPdf = (path: string) => window.open(`/api/portal${path}`, "_blank");
const lower = (s?: string | null) => (s ?? "").replace(/_/g, " ").toLowerCase();
const TABS: [string, string][] = [["overview", "Overview"], ["bills", "Bills"], ["statement", "Statement"], ["payments", "Payments"], ["readings", "Meter readings"],
  ["invoices", "Invoices & adjustments"], ["tickets", "Help & tickets"], ["plans", "Payment plans"], ["settings", "Alerts & settings"]];

function useLoad<T = any>(path: string | null, deps: any[] = []) {
  const [d, setD] = useState<T | null>(null);
  const [err, setErr] = useState("");
  const load = () => { if (!path) return; setErr(""); get<T>(path).then(setD).catch((e) => setErr(e.message)); };
  useEffect(load, [path, ...deps]); // eslint-disable-line react-hooks/exhaustive-deps
  return { d, err, reload: load };
}

export default function AccountHub({ phone, plansSlot }: { phone: string; plansSlot: (acc: string, onDone: (m: string) => void) => React.ReactNode }) {
  const { acc } = useParams();
  const [sp, setSp] = useSearchParams();
  const tab = sp.get("tab") || "overview";
  const setTab = (t: string) => setSp((p) => { const n = new URLSearchParams(p); n.set("tab", t); return n; }, { replace: true });
  const ov = useLoad<any>(`/portal/accounts/${acc}/overview`, [acc]);
  const [pay, setPay] = useState<number | null>(null);
  const wantPay = sp.get("pay") === "1";
  const [explain, setExplain] = useState<string | null>(null);
  const [note, setNote] = useState("");
  if (ov.err) return <div className="err">{ov.err} <Link to="/portal">Back to my accounts</Link></div>;
  if (!ov.d) return <p className="hub-loading">Loading your account…</p>;
  const o = ov.d, a = o.account, bal = Number(o.balance);
  if (wantPay && pay === null && bal > 0) { setPay(Math.round(bal)); setSp((p) => { const n = new URLSearchParams(p); n.delete("pay"); return n; }, { replace: true }); }
  const refresh = () => ov.reload();
  return <div className="hub">
    <Link to="/portal" className="small-note">← My accounts</Link>
    <div className="hub-head">
      <div><h1>{a.name}</h1>
        <div className="small-note">Account <b>{a.acc_no}</b> · meter {a.meter_no ?? "none"} · {a.plot_no ? `${a.plot_no} · ` : ""}{a.zone} · {lower(a.service)}</div></div>
    </div>

    {o.access === "READONLY" && <div className="callout warn hub-closed"><b>This account is closed{o.closure?.closed_on ? ` (since ${o.closure.closed_on})` : ""}.</b>{" "}
      You can still see its final bill, statement and receipts{o.closure?.visible_until ? ` until ${o.closure.visible_until}` : " while it is being settled"}; it can no longer be read or changed.
      {o.closure?.refund_mode === "CASH" && <> Deposit refund {o.closure.refund_no}: <b>{o.closure.refund_status === "PAID" ? "paid" : "being processed"}</b>.</>}
      {o.closure?.refund_mode === "TRANSFER" && <> Your deposit balance was moved to account <b>{o.closure.transfer_acc}</b>.</>}
      {bal > 0 && <> KES {Math.round(bal).toLocaleString()} is still owed.</>}</div>}
    <section className={`hub-balance ${bal > 0 ? "due" : "clear"}`}>
      <div className="hub-bal-main">
        <span>{bal > 0 ? "Amount due" : bal < 0 ? "In credit" : "All paid up"}</span>
        <b>{kes(Math.abs(bal))}</b>
        <small>{o.due_date && bal > 0 ? <>Pay by <b>{o.due_date}</b> · </> : null}{o.last_payment ? `last paid ${kes(o.last_payment.amount)} on ${o.last_payment.date}` : "no payments yet"}</small>
      </div>
      <div className="hub-actions">
        {(o.access === "FULL" || bal > 0) && <button className="hub-btn primary" onClick={() => setPay(Math.max(0, Math.round(bal)))}>Pay now</button>}
        {o.reading?.open && <button className="hub-btn" onClick={() => setTab("readings")}>Read my meter</button>}
        <button className="hub-btn" onClick={() => setTab("statement")}>Statement</button>
        <Link className="hub-btn" to={`/portal/complaints/new?acc=${a.acc_no}`}>Report a problem</Link>
      </div>
      <div className="small-note hub-paybill">Or pay any time: M-Pesa → Paybill <b>{o.paybill}</b> → Account <b>{a.acc_no}</b></div>
    </section>
    {o.pending_payment && <div className="callout info">A payment of {kes(o.pending_payment.amount)} is waiting for your M-Pesa PIN ({dateTime(o.pending_payment.created_at)}).</div>}
    {note && <div className="callout ok" onClick={() => setNote("")}>{note}</div>}

    <nav className="hub-tabs" role="tablist">{TABS.map(([k, l]) => <button key={k} role="tab" aria-selected={tab === k} className={tab === k ? "on" : ""} onClick={() => setTab(k)}>
      {l}{k === "tickets" && o.open_tickets ? <span className="dotn">{o.open_tickets}</span> : null}</button>)}</nav>

    {tab === "overview" && <Overview o={o} onExplain={setExplain} onRead={() => setTab("readings")} onPay={setPay} />}
    {tab === "bills" && <Bills acc={acc!} onExplain={setExplain} />}
    {tab === "statement" && <Statement acc={acc!} />}
    {tab === "payments" && <Payments acc={acc!} />}
    {tab === "readings" && <Readings acc={acc!} onPay={setPay} onDone={refresh} />}
    {tab === "invoices" && <InvoicesAdjustments acc={acc!} />}
    {tab === "tickets" && <Tickets acc={acc!} />}
    {tab === "plans" && plansSlot(acc!, (m) => { setNote(m); refresh(); })}
    {tab === "settings" && <Settings acc={acc!} />}

    {pay !== null && <PayFlow acc={acc!} amount={pay} phone={phone} onClose={(paid) => { setPay(null); if (paid) refresh(); }} />}
    {explain && <Explain acc={acc!} period={explain} onClose={() => setExplain(null)} onPay={(x) => { setExplain(null); setPay(x); }} />}
  </div>;
}

// ------------------------------------------------------------------ overview
function Overview({ o, onExplain, onRead, onPay }: { o: any; onExplain: (p: string) => void; onRead: () => void; onPay: (n: number) => void }) {
  const chart = (o.usage ?? []).map((h: any) => ({ p: monthShort(h.period), m3: h.m3 != null ? Number(h.m3) : null, actual: h.kind === "ACTUAL" }));
  const avg = chart.length ? chart.reduce((s: number, x: any) => s + (x.m3 ?? 0), 0) / chart.length : 0;
  return <>
    {(o.insights ?? []).map((i: any, k: number) => <div key={k} className={`hub-insight ${i.tone}`}><b>{i.title}</b><p>{i.text}</p>
      {i.action === "read" && o.reading?.open && <button className="link" onClick={onRead}>Send a meter reading →</button>}
      {i.action === "leak" && <Link className="link" to={`/portal/complaints/new?acc=${o.account.acc_no}`}>Report a leak →</Link>}</div>)}
    <div className="hub-grid">
      <div className="hub-card">
        <h3>Last bill</h3>
        {o.last_bill ? <>
          <div className="hub-big">{kes(o.last_bill.amount)}</div>
          <p className="small-note">{month(o.last_bill.period)} · {n0(o.last_bill.m3)} m³ · {o.last_bill.basis === "ACTUAL" ? "actual reading" : lower(o.last_bill.basis) || "—"}</p>
          <div className="btn-row"><button className="ghost" onClick={() => onExplain(o.last_bill.period)}>Why this amount?</button>
            <button className="ghost" onClick={() => openPdf(`/accounts/${o.account.acc_no}/bill.pdf?period=${o.last_bill.period}`)}>Bill PDF</button></div>
        </> : <p className="muted">No bill yet.</p>}
      </div>
      <div className="hub-card">
        <h3>Meter</h3>
        <div className="hub-big">{o.last_reading?.value != null ? n0(o.last_reading.value) : "—"}<small> m³</small></div>
        <p className="small-note">Last reading {o.last_reading?.date ?? "—"}</p>
        {o.reading?.open ? <button className="ghost" onClick={onRead}>Send this month's reading</button>
          : <p className="small-note">{o.reading?.why}</p>}
        {o.reading?.latest && <p className="small-note">This month: {n0(o.reading.latest.cur_rdg)} ({lower(o.reading.latest.status)})</p>}
      </div>
      {o.plan && <div className="hub-card"><h3>Payment plan</h3><div className="hub-big">{kes(o.plan.installment)}</div>
        <p className="small-note">next instalment due {o.plan.next_due ?? "—"} · {o.plan.plan_no}</p>
        <button className="ghost" onClick={() => onPay(Math.round(Number(o.plan.installment)))}>Pay instalment</button></div>}
    </div>
    <div className="hub-card">
      <h3>Water used per month</h3>
      {!chart.length ? <p className="muted">No readings yet.</p> : <div style={{ height: 230 }}><ResponsiveContainer>
        <ComposedChart data={chart} margin={{ top: 8, right: 8, left: -18, bottom: 0 }}>
          <CartesianGrid stroke="#eef1f5" vertical={false} /><XAxis dataKey="p" tick={{ fontSize: 11 }} /><YAxis tick={{ fontSize: 11 }} />
          <Tooltip formatter={(v: any, _n: any, p: any) => [`${v} m³${p.payload.actual ? "" : " (estimated)"}`, "used"]} />
          <Bar dataKey="m3" radius={[4, 4, 0, 0]}>{chart.map((c: any, i: number) => <Cell key={i} fill={c.actual ? "#0f5c8a" : "#9cc3dc"} />)}</Bar>
          <Line dataKey={() => avg} stroke="#b4540a" strokeDasharray="4 4" dot={false} name="your average" />
        </ComposedChart></ResponsiveContainer></div>}
      <p className="small-note">Dark bars: actual readings · light bars: estimated · dashed line: your average ({n0(avg)} m³)</p>
    </div>
  </>;
}

// ------------------------------------------------------------------ bills + explanation
function Bills({ acc, onExplain }: { acc: string; onExplain: (p: string) => void }) {
  const b = useLoad<any[]>(`/portal/accounts/${acc}/bills`, [acc]);
  if (!b.d) return <p>{b.err || "Loading…"}</p>;
  return <div className="hub-list">{!b.d.length ? <p className="muted">No bills yet.</p> : b.d.map((x) => <div key={x.period} className="hub-row">
    <div><b>{month(x.period)}</b><small>{n0(x.m3)} m³ · {x.basis === "ACTUAL" ? "actual reading" : lower(x.basis) || "—"}{x.invoice_no ? ` · ${x.invoice_no}` : ""}</small></div>
    <div className="hub-amt">{kes(x.amount)}</div>
    <div className="hub-row-act"><button className="ghost small" onClick={() => onExplain(x.period)}>Why?</button>
      <button className="ghost small" onClick={() => openPdf(`/accounts/${acc}/bill.pdf?period=${x.period}`)}>PDF</button></div></div>)}</div>;
}

function Explain({ acc, period, onClose, onPay }: { acc: string; period: string; onClose: () => void; onPay: (n: number) => void }) {
  const e = useLoad<any>(`/portal/accounts/${acc}/bills/${period}/explain`, [acc, period]);
  return <div className="hub-modal" role="dialog" onClick={onClose}><div className="hub-sheet" onClick={(ev) => ev.stopPropagation()}>
    <button className="hub-x" onClick={onClose} aria-label="Close">×</button>
    <h2>Your {month(period)} bill</h2>
    {!e.d ? <p>{e.err || "Loading…"}</p> : <>
      <div className="hub-big">{kes(e.d.total)}</div>
      <ul className="hub-why">{e.d.why.map((w: string, i: number) => <li key={i}>{w}</li>)}</ul>
      <table className="hub-table"><tbody>{e.d.lines.map((l: any, i: number) => <tr key={i}><td>{l.name}</td><td className="r">{kes(l.amount)}</td></tr>)}
        <tr className="tot"><td>Total</td><td className="r">{kes(e.d.total)}</td></tr></tbody></table>
      {e.d.average_m3 != null && <p className="small-note">Your average over the 6 months before: {n0(e.d.average_m3)} m³ · this bill: {n0(e.d.m3)} m³</p>}
      <div className="btn-row"><Link className="btn ghost" to={`/portal/complaints/new?acc=${acc}`}>Query this bill</Link><button onClick={() => onPay(Math.round(e.d.total))}>Pay this bill</button></div>
    </>}
  </div></div>;
}

// ------------------------------------------------------------------ statement
function Statement({ acc }: { acc: string }) {
  const today = new Date().toISOString().slice(0, 10);
  const yearAgo = new Date(Date.now() - 365 * 864e5).toISOString().slice(0, 10);
  const [f, setF] = useState({ from: yearAgo, to: today });
  const s = useLoad<any>(`/portal/accounts/${acc}/statement?date_from=${f.from}&date_to=${f.to}`, [acc, f.from, f.to]);
  return <div className="hub-card">
    <div className="hub-filter"><label>From<input type="date" value={f.from} onChange={(e) => setF({ ...f, from: e.target.value })} /></label>
      <label>To<input type="date" value={f.to} onChange={(e) => setF({ ...f, to: e.target.value })} /></label>
      <button className="ghost" onClick={() => openPdf(`/accounts/${acc}/statement.pdf?months=12`)}>Download PDF</button></div>
    {!s.d ? <p>{s.err || "Loading…"}</p> : <>
      <div className="hub-tot"><span>Opening <b>{kes(s.d.opening_balance)}</b></span><span>Billed <b>{kes(s.d.totals.billed)}</b></span>
        <span>Paid <b>{kes(s.d.totals.paid)}</b></span><span>Closing <b>{kes(s.d.closing_balance)}</b></span></div>
      <div className="hub-scroll"><table className="hub-table">
        <thead><tr><th>Date</th><th>Details</th><th className="r">Charges</th><th className="r">Payments</th><th className="r">Balance</th></tr></thead>
        <tbody>{!s.d.rows.length ? <tr><td colSpan={5} className="muted">Nothing in this period.</td></tr> : s.d.rows.map((r: any, i: number) => <tr key={i}>
          <td>{r.date}</td><td>{r.text}<div className="small-note">{r.ref}</div></td><td className="r">{r.debit ? kes(r.debit) : ""}</td>
          <td className="r">{r.credit ? kes(r.credit) : ""}</td><td className="r"><b>{kes(r.balance)}</b></td></tr>)}</tbody></table></div>
    </>}
  </div>;
}

function Payments({ acc }: { acc: string }) {
  const p = useLoad<any[]>(`/portal/accounts/${acc}/payments`, [acc]);
  if (!p.d) return <p>{p.err || "Loading…"}</p>;
  return <div className="hub-list">{!p.d.length ? <p className="muted">No payments yet.</p> : p.d.map((x, i) => <div key={i} className={`hub-row ${x.status === "REVERSED" ? "dim" : ""}`}>
    <div><b>{x.date}</b><small>{x.method?.toLowerCase()} · {x.reference || x.ref}{x.status === "REVERSED" ? " · reversed" : ""}</small></div>
    <div className="hub-amt">{kes(x.amount)}</div>
    <div className="hub-row-act">{x.pdf ? <button className="ghost small" onClick={() => openPdf(`/receipts/${x.ref}.pdf`)}>Receipt</button> : <span className="small-note">{x.ref}</span>}</div></div>)}</div>;
}

function InvoicesAdjustments({ acc }: { acc: string }) {
  const i = useLoad<any[]>(`/portal/accounts/${acc}/invoices`, [acc]);
  const a = useLoad<any[]>(`/portal/accounts/${acc}/adjustments`, [acc]);
  return <>
    <h3>Invoices</h3>
    <div className="hub-list">{!i.d ? <p>Loading…</p> : !i.d.length ? <p className="muted">No invoices.</p> : i.d.map((x) => <div key={x.ref} className={`hub-row ${x.status === "CANCELLED" ? "dim" : ""}`}>
      <div><b>{x.ref}</b><small>{x.date} · {x.kind === "PERIODIC" ? `monthly bill ${month(x.period)}` : x.items || "charge"}{x.status === "CANCELLED" ? " · cancelled" : ""}</small></div>
      <div className="hub-amt">{kes(x.amount)}</div>
      <div className="hub-row-act">{x.origin === "SYSTEM" && <button className="ghost small" onClick={() => openPdf(`/invoices/${x.ref}.pdf`)}>PDF</button>}</div></div>)}</div>
    <h3>Adjustments (credit and debit notes)</h3>
    <div className="hub-list">{!a.d ? <p>Loading…</p> : !a.d.length ? <p className="muted">No adjustments on this account.</p> : a.d.map((x) => <div key={x.ref} className="hub-row">
      <div><b>{Number(x.amount) < 0 ? "Credit note" : "Debit note"}</b><small>{x.date} · {x.particulars}</small></div>
      <div className={`hub-amt ${Number(x.amount) < 0 ? "credit" : ""}`}>{kes(x.amount)}</div><div className="hub-row-act small-note">{x.ref}</div></div>)}</div>
  </>;
}

function Tickets({ acc }: { acc: string }) {
  const t = useLoad<any[]>(`/portal/accounts/${acc}/tickets`, [acc]);
  return <>
    <div className="btn-row"><Link className="btn" to={`/portal/complaints/new?acc=${acc}`}>Report a problem or ask a question</Link>
      <Link className="btn ghost" to={`/portal/requests/new?acc=${acc}`}>Request a service</Link></div>
    <div className="hub-list">{!t.d ? <p>Loading…</p> : !t.d.length ? <p className="muted">Nothing reported on this account.</p> : t.d.map((x) => <Link key={x.ref} to={`/portal/complaints/${x.ref}`} className="hub-row link-row">
      <div><b>{x.category}</b><small>{x.ref} · {dateTime(x.created_at)} · {x.short_message}</small></div>
      <div><span className={`hub-chip ${["Resolved", "Closed"].includes(x.status_public) ? "ok" : ""}`}>{x.status_public}</span></div>
      <div className="hub-row-act small-note">{x.resolution_due && !x.resolved_at ? `target ${dateTime(x.resolution_due)}` : ""}</div></Link>)}</div>
  </>;
}

function Settings({ acc }: { acc: string }) {
  const p = useLoad<any>(`/portal/accounts/${acc}/preferences`, [acc]);
  const [saved, setSaved] = useState("");
  if (!p.d) return <p>Loading…</p>;
  const save = async (patch: any) => { const r = await put(`/portal/accounts/${acc}/preferences`, patch); p.reload(); setSaved(r ? "Saved" : ""); setTimeout(() => setSaved(""), 1500); };
  const T = ({ k, label, hint }: { k: string; label: string; hint: string }) => <label className="hub-toggle">
    <input type="checkbox" checked={!!p.d[k]} onChange={(e) => save({ [k]: e.target.checked })} /><span><b>{label}</b><small>{hint}</small></span></label>;
  return <div className="hub-card">
    <T k="paperless" label="Paperless bill" hint="Get your bill by SMS and in the app instead of on paper." />
    <T k="reminders" label="Payment reminders" hint={`A reminder ${p.d.remind_days} day(s) before the due date if the bill is not paid.`} />
    <T k="high_usage_alert" label="High-usage alert" hint={`Tell me when a bill's water use is ${p.d.high_usage_pct}% above my usual — it is often a leak.`} />
    {p.d.high_usage_alert && <label className="hub-inline">Alert above my usual by<select value={p.d.high_usage_pct} onChange={(e) => save({ high_usage_pct: Number(e.target.value) })}>
      {[25, 40, 50, 75, 100].map((x) => <option key={x} value={x}>{x}%</option>)}</select></label>}
    {saved && <p className="small-note">{saved}</p>}
  </div>;
}

// ------------------------------------------------------------------ send a meter reading: photo → figure → result → pay
async function shrink(file: File): Promise<string> {
  const img = await new Promise<HTMLImageElement>((res, rej) => { const i = new Image(); i.onload = () => res(i); i.onerror = rej; i.src = URL.createObjectURL(file); });
  const k = Math.min(1, 1280 / Math.max(img.width, img.height));
  const c = document.createElement("canvas"); c.width = Math.round(img.width * k); c.height = Math.round(img.height * k);
  c.getContext("2d")!.drawImage(img, 0, 0, c.width, c.height);
  return c.toDataURL("image/jpeg", 0.8);
}

function Readings({ acc, onPay, onDone }: { acc: string; onPay: (n: number) => void; onDone: () => void }) {
  const r = useLoad<any>(`/portal/accounts/${acc}/readings`, [acc]);
  const [photo, setPhoto] = useState<string | null>(null);
  const [val, setVal] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [res, setRes] = useState<any>(null);
  const file = useRef<HTMLInputElement>(null);
  const chart = useMemo(() => (r.d?.history ?? []).slice(-12), [r.d]);
  if (!r.d) return <p>{r.err || "Loading…"}</p>;
  const w = r.d.window, last = r.d.last?.value;
  const m3 = val && last != null ? Number(val) - Number(last) : null;
  const send = async () => {
    setErr(""); setBusy(true);
    let pos: any = {};
    try { pos = await new Promise((ok) => navigator.geolocation ? navigator.geolocation.getCurrentPosition((p) => ok({ latitude: p.coords.latitude, longitude: p.coords.longitude }), () => ok({}), { timeout: 4000 }) : ok({})); } catch { /* optional */ }
    try { const x = await post(`/portal/accounts/${acc}/readings`, { reading: val, photo, client_uuid: crypto.randomUUID?.(), ...pos }); setRes(x); setPhoto(null); setVal(""); r.reload(); onDone(); }
    catch (e: any) { setErr(e.message); }
    setBusy(false);
  };
  return <>
    {res ? <div className={`hub-card hub-result ${res.accepted ? "ok" : "check"}`}>
      <div className="hub-tick">{res.accepted ? "✓" : "…"}</div>
      <h3>{res.accepted ? "Reading accepted" : "Reading received — we will check it"}</h3>
      <p>{res.message}</p>
      <div className="hub-tot"><span>Used since last reading <b>{n0(res.m3)} m³</b></span>{res.estimated_bill != null && <span>Estimated bill <b>{kes(res.estimated_bill)}</b></span>}
        <span>Balance now <b>{bal$(res.balance)}</b></span></div>
      <div className="btn-row">{res.pay_suggestion > 0 && <button onClick={() => onPay(res.pay_suggestion)}>Pay {kes(res.pay_suggestion)} now</button>}
        <button className="ghost" onClick={() => setRes(null)}>Done</button></div>
      <p className="small-note">The estimate uses today's tariff; your bill is issued at the end of the month.</p>
    </div> : w.open ? <div className="hub-card hub-read">
      <h3>Send this month's reading</h3>
      <ol className="hub-steps">
        <li className={photo ? "done" : ""}><b>Take a photo of the meter</b><small>Close enough to read the numbers; include the meter number ({r.d.meter_no}).</small>
          <input ref={file} type="file" accept="image/*" capture="environment" hidden onChange={async (e) => { const f = e.target.files?.[0]; if (f) setPhoto(await shrink(f)); e.target.value = ""; }} />
          <button className="ghost" onClick={() => file.current?.click()}>{photo ? "Retake photo" : "Open camera"}</button>
          {photo && <img src={photo} alt="Your meter" className="hub-photo" />}</li>
        <li className={val ? "done" : ""}><b>Type the black numbers</b><small>Whole cubic metres only — ignore the red digits.{last != null ? ` Last reading: ${n0(last)}.` : ""}</small>
          <input inputMode="numeric" className="hub-reading" value={val} onChange={(e) => setVal(e.target.value.replace(/[^\d]/g, ""))} placeholder="e.g. 01234" />
          {m3 != null && val && <small className={m3 < 0 ? "bad" : ""}>{m3 < 0 ? "Lower than the last reading — check the figure." : `${n0(m3)} m³ since the last reading`}</small>}</li>
      </ol>
      {err && <div className="err">{err}</div>}
      <button disabled={busy || !photo || !val || (m3 != null && m3 < 0)} onClick={send}>{busy ? "Sending…" : "Send reading"}</button>
      <p className="small-note">Readings open for {month(w.period)}. You can send up to {w.limit} this month ({w.sent} sent).</p>
    </div> : <div className="callout info">{w.why}</div>}
    <div className="hub-card"><h3>Reading history</h3>
      {!chart.length ? <p className="muted">No readings yet.</p> : <table className="hub-table"><thead><tr><th>Month</th><th className="r">Previous</th><th className="r">Current</th><th className="r">m³</th><th>Type</th></tr></thead>
        <tbody>{[...chart].reverse().map((h: any) => <tr key={h.period}><td>{month(h.period)}</td><td className="r">{h.prev_rdg != null ? n0(h.prev_rdg) : "—"}</td><td className="r">{h.cur_rdg != null ? n0(h.cur_rdg) : "—"}</td>
          <td className="r">{n0(h.m3)}</td><td className="small-note">{h.kind === "ACTUAL" ? "read" : lower(h.kind)}</td></tr>)}</tbody></table>}
      {r.d.mine?.length > 0 && <><h4>Readings you sent</h4><ul className="hub-sent">{r.d.mine.map((m: any) => <li key={m.id}><b>{n0(m.cur_rdg)}</b> · {month(m.period)} · {dateTime(m.received_at)} · <span className="hub-chip">{m.state}</span></li>)}</ul></>}
    </div>
  </>;
}

// ------------------------------------------------------------------ pay: amount → M-Pesa PIN on the phone → live status → receipt
function PayFlow({ acc, amount, phone, onClose }: { acc: string; amount: number; phone: string; onClose: (paid: boolean) => void }) {
  const [amt, setAmt] = useState(String(amount || ""));
  const [ph, setPh] = useState(phone.startsWith("254") ? "0" + phone.slice(3) : phone);
  const [step, setStep] = useState<"form" | "wait" | "done" | "fail">("form");
  const [st, setSt] = useState<any>(null);
  const [err, setErr] = useState("");
  const nav = useNavigate();
  useEffect(() => {
    if (step !== "wait" || !st?.id) return;
    let n = 0;
    const t = setInterval(async () => {
      n++;
      try {
        const s = await get(`/portal/payments/${st.id}`);
        if (s.status === "PAID") { setSt(s); setStep("done"); clearInterval(t); }
        else if (["FAILED", "TIMEOUT", "CANCELLED"].includes(s.status) || n > 90) { setSt(s); setStep("fail"); clearInterval(t); }
      } catch { /* keep trying */ }
    }, 2000);
    return () => clearInterval(t);
  }, [step, st?.id]);
  const start = async () => {
    setErr("");
    try { const r = await post(`/portal/accounts/${acc}/pay`, { amount: Number(amt), phone: ph }); setSt(r);
      setStep(r.status === "SENT" ? "wait" : "fail"); if (r.status !== "SENT") setErr(r.message || r.detail || "The prompt could not be sent"); }
    catch (e: any) { setErr(e.message); }
  };
  return <div className="hub-modal" role="dialog"><div className="hub-sheet">
    <button className="hub-x" onClick={() => onClose(step === "done")} aria-label="Close">×</button>
    {step === "form" && <>
      <h2>Pay with M-Pesa</h2>
      <div className="hub-chips">{amount > 0 && <button className={Number(amt) === amount ? "on" : ""} onClick={() => setAmt(String(amount))}>Full {kes(amount)}</button>}
        {[500, 1000, 2000].map((x) => <button key={x} className={Number(amt) === x ? "on" : ""} onClick={() => setAmt(String(x))}>{kes(x)}</button>)}</div>
      <label className="f">Amount (KES)<input inputMode="numeric" value={amt} onChange={(e) => setAmt(e.target.value.replace(/[^\d.]/g, ""))} /></label>
      <label className="f">M-Pesa phone number<input inputMode="tel" value={ph} onChange={(e) => setPh(e.target.value)} /></label>
      {err && <div className="err">{err}</div>}
      <button className="hub-wide" disabled={!Number(amt)} onClick={start}>Send prompt to my phone</button>
      <p className="small-note">You will get an M-Pesa PIN request on this phone. Account {acc} is filled in for you.</p>
    </>}
    {step === "wait" && <div className="hub-wait"><div className="hub-spinner" /><h2>Check your phone</h2>
      <p>Enter your M-Pesa PIN to pay <b>{kes(Number(amt))}</b>. This page updates on its own as soon as the money arrives.</p></div>}
    {step === "done" && <div className="hub-wait ok"><div className="hub-tick">✓</div><h2>Payment received</h2>
      <p><b>{kes(st.amount)}</b> · M-Pesa {st.mpesa_code}</p>
      {st.receipt && <p>Receipt <b>{st.receipt.receipt_no}</b> · verification code {st.receipt.verify_code}</p>}
      <p>Balance now <b>{bal$(st.balance)}</b></p>
      <div className="btn-row">{st.receipt && <button onClick={() => openPdf(`/receipts/${st.receipt.receipt_no}.pdf`)}>Download receipt</button>}
        <button className="ghost" onClick={() => { onClose(true); nav(`/portal/account/${acc}?tab=payments`); }}>Done</button></div></div>}
    {step === "fail" && <div className="hub-wait"><h2>{st?.status === "TIMEOUT" ? "We did not hear back from M-Pesa" : "The payment did not go through"}</h2>
      {err && <p>{err}</p>}{st?.detail && <p className="small-note">{st.detail}</p>}
      <p>You can pay directly: <b>M-Pesa → Lipa na M-Pesa → Paybill</b>, account <b>{acc}</b>. It reaches your account within a minute.</p>
      <div className="btn-row"><button onClick={() => { setStep("form"); setErr(""); }}>Try again</button><button className="ghost" onClick={() => onClose(false)}>Close</button></div></div>}
  </div></div>;
}
