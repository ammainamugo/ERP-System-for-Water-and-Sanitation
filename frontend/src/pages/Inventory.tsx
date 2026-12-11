/** v4.29: inventory — the stores ledger and the GL agree every day, and nothing walks out unrecorded.
 * Deliveries against orders wait in receiving until an inspection committee accepts them; requests are issued by another
 * person at cost (FIFO, or weighted average from a year start), straight onto the job, project, asset or department; returns go
 * back at the cost they left at; transfers keep their costs; stock takes close the store until the variance is approved; meters
 * move by serial. The overview ties the stores to the GL inventory account. */
import { ReactNode, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { download, openTab, post, put } from "../api";
import { useAuth } from "../auth";
import { RecordDocuments } from "../components/Documents";
import { ErrorBox, Loading, PageHeader, Stat, Tabs, useApi } from "../components/ui";
import { dateTime, n0, n2 } from "../format";
import { Icon } from "../icons";
import { useNotify } from "../notify";

const TONE: Record<string, string> = { INSPECTION: "warn", ACCEPTED: "ok", REJECTED: "bad", CANCELLED: "", REVERSED: "bad", REQUESTED: "warn", ISSUED: "ok",
  IN_TRANSIT: "warn", RECEIVED: "ok", COUNTING: "warn", SUBMITTED: "info", APPROVED: "ok", PROPOSED: "warn", IN_STORE: "ok", INSTALLED: "info", FAULTY: "bad" };
const Badge = ({ s }: { s: string }) => <span className={`badge ${TONE[s] ?? ""}`}>{String(s).toLowerCase().replace(/_/g, " ")}</span>;
const KIND: Record<string, string> = { TAKE_ON: "Take-on", RECEIPT: "Received (GRN)", DIRECT: "Received, no order", ISSUE: "Issue", RETURN: "Return", TRANSFER_OUT: "Transfer out",
  TRANSFER_IN: "Transfer in", COUNT: "Stock take", REVALUE: "Revaluation", GRN_REVERSAL: "GRN reversed" };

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
const can = (me: any, a: string) => (me?.rights?.inventory ?? []).includes(a);

export default function Inventory() {
  const [sp, setSp] = useSearchParams();
  const tab = sp.get("tab") ?? "overview";
  const go = (t: string, extra: Record<string, string> = {}) => setSp({ tab: t, ...extra });
  return <>
    <PageHeader title="Inventory" sub="The stores ledger at cost: received against orders after inspection, issued by another person straight onto the job, counted, and equal to the GL inventory account every day." />
    <Tabs tabs={[["overview", "Overview"], ["items", "Items & stock"], ["receiving", "Receiving"], ["issues", "Requests & issues"], ["transfers", "Transfers"],
      ["counts", "Stock takes"], ["reorder", "Reorder"], ["meters", "Meters"], ["moves", "Movements"], ["valuation", "Valuation"], ["settings", "Stores & settings"]]} value={tab} onChange={(t) => go(t)} />
    {tab === "overview" && <Overview go={go} />}
    {tab === "items" && <Items />}
    {tab === "receiving" && <Receiving focus={sp.get("i")} />}
    {tab === "issues" && <Issues focus={sp.get("r")} />}
    {tab === "transfers" && <Transfers />}
    {tab === "counts" && <Counts focus={sp.get("c")} />}
    {tab === "reorder" && <Reorder />}
    {tab === "meters" && <Meters />}
    {tab === "moves" && <Moves />}
    {tab === "valuation" && <Valuation />}
    {tab === "settings" && <Settings />}
  </>;
}

// ------------------------------------------------------------------ overview
function Overview({ go }: { go: (t: string, e?: Record<string, string>) => void }) {
  const d = useApi<any>("/inventory");
  const act = useAct();
  if (!d.data) return <><ErrorBox error={d.error} /><Loading /></>;
  const t = d.data.tie_out, m = d.data.month, lg = d.data.legacy;
  return <>
    <div className="grid g4" style={{ marginBottom: 12 }}>
      <Stat label="Stock at cost" value={`KES ${n0(t.stores)}`} hint={`${d.data.stores.filter((s: any) => Number(s.items)).length} store(s) holding stock · ${d.data.method_label}`} onClick={() => go("valuation")} />
      <Stat label="Stores = GL inventory" value={t.agrees ? "Agrees" : `Differs by ${n2(t.difference)}`} tone={t.agrees ? "ok" : "bad"}
        hint={`GL ${n0(t.ledger)}${Number(t.in_transit) ? ` · in transit ${n0(t.in_transit)}` : ""}${d.data.out_of_line ? ` · ${d.data.out_of_line} item(s) out of line` : ""}`} onClick={() => go("valuation")} />
      <Stat label="Waiting" value={`${n0(d.data.requests)} request(s)`} tone={d.data.requests ? "warn" : undefined} hint={`${d.data.inspections} delivery(ies) in inspection · ${d.data.transit} transfer(s) in transit`} onClick={() => go("issues")} />
      <Stat label="To reorder" value={n0(d.data.reorder)} tone={d.data.reorder ? "warn" : "ok"} hint={`${d.data.counts} stock take(s) open`} onClick={() => go("reorder")} />
    </div>
    {Number(lg.n) > 0 && <div className="callout warn" style={{ marginBottom: 12 }}>
      <b>{lg.n} item(s)</b> still carry quantities counted before the stores ledger (about KES {n0(lg.v)} at catalogue prices). They cannot be issued until they are taken on at cost.
      {" "}<button className="small" onClick={() => { if (confirm("Take all of it on into the main store at catalogue prices? Dr inventory, Cr stores take-on.")) act(() => post("/inventory/take-on", {}), (r) => `${r.doc_no}: KES ${n0(r.value)} taken on`, d.reload); }}>Take on now</button></div>}
    <div className="grid g2" style={{ alignItems: "start" }}>
      <div className="card" style={{ padding: 0 }}><table><thead><tr><th className="l">Store</th><th className="l">Kind</th><th>Items</th><th>Value</th><th className="l">Keeper</th></tr></thead><tbody>
        {d.data.stores.map((s: any) => <tr key={s.code} className="click" onClick={() => go("items", { store: s.code })}><td className="l"><b>{s.code}</b> {s.name}{s.counting_id ? <> <Badge s="COUNTING" /></> : null}</td>
          <td className="l small-note">{s.kind.toLowerCase()}</td><td>{n0(s.items)}</td><td>{n0(s.value)}</td><td className="l small-note">{s.keeper ?? ""}</td></tr>)}
      </tbody></table></div>
      <div className="card"><h3 style={{ marginTop: 0 }}>This month</h3>
        <div className="grid g3" style={{ gap: 8 }}><Stat label="Received" value={n0(m.received)} /><Stat label="Issued (net of returns)" value={n0(m.issued)} /><Stat label="Count variance" value={n0(m.counted)} tone={Number(m.counted) < 0 ? "bad" : undefined} /></div>
        <h3>Largest holdings</h3>
        <table><tbody>{d.data.top.map((x: any) => <tr key={x.code}><td className="l mono">{x.code}</td><td className="l">{x.name}</td><td>{n0(x.qty)}</td><td><b>{n0(x.value)}</b></td></tr>)}</tbody></table>
      </div>
    </div>
  </>;
}

// ------------------------------------------------------------------ items & stock
function Items() {
  const { me } = useAuth();
  const [sp] = useSearchParams();
  const [q, setQ] = useState(""), [store, setStore] = useState(sp.get("store") ?? "");
  const items = useApi<any[]>(`/inventory/items?q=${encodeURIComponent(q)}`, [q]);
  const bal = useApi<any[]>(store ? `/inventory/balances?store=${store}&q=${encodeURIComponent(q)}` : null, [store, q]);
  const stores = useApi<any[]>("/inventory/stores");
  const [edit, setEdit] = useState<any>(null);
  const [sel, setSel] = useState<string[]>([]);
  const [rcv, setRcv] = useState(false);
  return <>
    <div className="toolbar" style={{ display: "flex", gap: 8, marginBottom: 10, flexWrap: "wrap" }}>
      <input placeholder="Search code, name or barcode" value={q} onChange={(e) => setQ(e.target.value)} style={{ minWidth: 260 }} />
      <select value={store} onChange={(e) => setStore(e.target.value)}><option value="">All stores (catalogue)</option>{stores.data?.map((s) => <option key={s.code} value={s.code}>{s.code} {s.name}</option>)}</select>
      <div style={{ flex: 1 }} />
      {sel.length > 0 && <button className="secondary" onClick={() => openTab(`/inventory/labels.pdf?codes=${sel.join(",")}&store=${store}`)}>Bin labels ({sel.length})</button>}
      {can(me, "add") && <button className="secondary" onClick={() => setRcv(true)}>Receive without an order</button>}
      {can(me, "add") && <button onClick={() => setEdit({ unit: "pc", active: true })}>New item</button>}
    </div>
    {store ? <div className="card" style={{ padding: 0 }}><table><thead><tr><th></th><th className="l">Item</th><th className="l">Bin</th><th>Quantity</th><th>Unit cost</th><th>Value</th><th>Reorder at</th></tr></thead><tbody>
      {bal.data?.map((b) => <tr key={b.code}><td><input type="checkbox" checked={sel.includes(b.code)} onChange={(e) => setSel(e.target.checked ? [...sel, b.code] : sel.filter((x) => x !== b.code))} /></td>
        <td className="l"><span className="mono">{b.code}</span> {b.name}{b.serialised ? <span className="badge info" style={{ marginLeft: 6 }}>by serial</span> : null}</td><td className="l small-note">{b.bin ?? ""}</td>
        <td className={Number(b.qty) <= Number(b.reorder_level) && Number(b.reorder_level) ? "bad" : ""}>{n2(b.qty)} {b.unit}</td><td>{b.unit_cost != null ? n2(b.unit_cost) : "—"}</td><td><b>{n2(b.value)}</b></td><td>{Number(b.reorder_level) ? n0(b.reorder_level) : ""}</td></tr>)}
    </tbody></table></div> :
      <div className="card" style={{ padding: 0 }}><table><thead><tr><th></th><th className="l">Item</th><th className="l">Category</th><th>On hand</th><th>Value</th><th>Last cost</th><th>Reorder at / qty</th><th className="l">Barcode</th><th></th></tr></thead><tbody>
        {items.data?.map((m) => <tr key={m.code} className={m.active ? "" : "muted"}><td><input type="checkbox" checked={sel.includes(m.code)} onChange={(e) => setSel(e.target.checked ? [...sel, m.code] : sel.filter((x) => x !== m.code))} /></td>
          <td className="l"><span className="mono">{m.code}</span> {m.name}{m.serialised ? <span className="badge info" style={{ marginLeft: 6 }}>by serial</span> : null}{Number(m.legacy_qty) ? <span className="badge warn" style={{ marginLeft: 6 }}>{n0(m.legacy_qty)} to take on</span> : null}</td>
          <td className="l small-note">{m.category ?? ""}</td><td>{n2(m.on_hand)} {m.unit}</td><td>{n0(m.value)}</td><td>{m.last_cost != null ? n2(m.last_cost) : n2(m.unit_price)}</td>
          <td>{Number(m.reorder_level) ? `${n0(m.reorder_level)} / ${n0(m.reorder_qty)}` : ""}</td><td className="l mono small-note">{m.barcode ?? ""}</td>
          <td>{can(me, "add") && <button className="ghost small" onClick={() => setEdit(m)}>Edit</button>}</td></tr>)}
      </tbody></table></div>}
    {edit && <ItemForm item={edit} onClose={() => setEdit(null)} onSaved={() => { setEdit(null); items.reload(); }} />}
    {rcv && <DirectReceipt stores={stores.data ?? []} onClose={() => setRcv(false)} onDone={() => { setRcv(false); items.reload(); bal.reload(); }} />}
  </>;
}

function ItemForm({ item, onClose, onSaved }: { item: any; onClose: () => void; onSaved: () => void }) {
  const [f, setF] = useState<any>({ ...item });
  const act = useAct();
  const set = (k: string, v: any) => setF({ ...f, [k]: v });
  return <Modal title={item.code ? `Item ${item.code}` : "New item"} sub="The catalogue the connection BOMs, requests and orders use." onClose={onClose}>
    <div className="grid g3" style={{ gap: 10 }}>
      <label>Code<input value={f.code ?? ""} disabled={!!item.code} onChange={(e) => set("code", e.target.value.toUpperCase())} /></label>
      <label style={{ gridColumn: "span 2" }}>Name<input value={f.name ?? ""} onChange={(e) => set("name", e.target.value)} /></label>
      <label>Unit<input value={f.unit ?? ""} onChange={(e) => set("unit", e.target.value)} /></label>
      <label>Category<input value={f.category ?? ""} onChange={(e) => set("category", e.target.value)} /></label>
      <label>Catalogue price<input type="number" value={f.unit_price ?? 0} onChange={(e) => set("unit_price", e.target.value)} /></label>
      <label>Reorder level<input type="number" value={f.reorder_level ?? 0} onChange={(e) => set("reorder_level", e.target.value)} /></label>
      <label>Reorder quantity<input type="number" value={f.reorder_qty ?? 0} onChange={(e) => set("reorder_qty", e.target.value)} /></label>
      <label>Maximum level<input type="number" value={f.max_level ?? 0} onChange={(e) => set("max_level", e.target.value)} /></label>
      <label>Barcode (EAN / Code 128)<input value={f.barcode ?? ""} onChange={(e) => set("barcode", e.target.value)} /></label>
      <label>Issue account (optional)<input value={f.issue_account ?? ""} placeholder="default by where it goes" onChange={(e) => set("issue_account", e.target.value)} /></label>
      <label className="check"><input type="checkbox" checked={!!f.serialised} onChange={(e) => set("serialised", e.target.checked)} /> Counted by serial (meters)</label>
      <label className="check"><input type="checkbox" checked={f.active !== false} onChange={(e) => set("active", e.target.checked)} /> Stocked</label>
    </div>
    <div style={{ marginTop: 12, display: "flex", gap: 8 }}><button onClick={() => act(() => post("/inventory/items", f), "Saved", onSaved)}>Save</button></div>
  </Modal>;
}

function LinesEditor({ lines, setLines, extra }: { lines: any[]; setLines: (l: any[]) => void; extra?: (l: any, i: number) => ReactNode }) {
  const items = useApi<any[]>("/inventory/items?active=true");
  return <>
    <table><thead><tr><th className="l">Item</th><th>Quantity</th>{extra && <th className="l"></th>}<th></th></tr></thead><tbody>
      {lines.map((l, i) => <tr key={i}><td className="l"><select value={l.code} onChange={(e) => setLines(lines.map((x, j) => j === i ? { ...x, code: e.target.value } : x))}>
        <option value="">—</option>{items.data?.map((m) => <option key={m.code} value={m.code}>{m.code} {m.name} ({n0(m.on_hand)} held)</option>)}</select></td>
        <td><input type="number" style={{ width: 90 }} value={l.qty} onChange={(e) => setLines(lines.map((x, j) => j === i ? { ...x, qty: e.target.value } : x))} /></td>
        {extra && <td className="l">{extra(l, i)}</td>}
        <td><button className="ghost small" onClick={() => setLines(lines.filter((_, j) => j !== i))}>×</button></td></tr>)}
    </tbody></table>
    <button className="ghost small" onClick={() => setLines([...lines, { code: "", qty: 1 }])}>+ line</button>
  </>;
}

function DirectReceipt({ stores, onClose, onDone }: { stores: any[]; onClose: () => void; onDone: () => void }) {
  const [f, setF] = useState<any>({ store: "MAIN", reason: "", lines: [{ code: "", qty: 1, unit_cost: "" }] });
  const act = useAct();
  return <Modal title="Receive without an order" sub="A donation, a contractor's surplus, stock found. Dr inventory, Cr stores take-on. Goods bought are received against their order, with inspection." onClose={onClose}>
    <div className="grid g2" style={{ gap: 10 }}><label>Store<select value={f.store} onChange={(e) => setF({ ...f, store: e.target.value })}>{stores.map((s) => <option key={s.code}>{s.code}</option>)}</select></label>
      <label>Where it came from<input value={f.reason} onChange={(e) => setF({ ...f, reason: e.target.value })} /></label></div>
    <LinesEditor lines={f.lines} setLines={(lines) => setF({ ...f, lines })} extra={(l, i) => <input type="number" placeholder="unit cost" style={{ width: 110 }} value={l.unit_cost}
      onChange={(e) => setF({ ...f, lines: f.lines.map((x: any, j: number) => j === i ? { ...x, unit_cost: e.target.value } : x) })} />} />
    <div style={{ marginTop: 12 }}><button onClick={() => act(() => post("/inventory/receipts", f), (r) => `${r.doc_no}: KES ${n0(r.value)} into ${f.store}`, onDone)}>Receive</button></div>
  </Modal>;
}

// ------------------------------------------------------------------ receiving
function Receiving({ focus }: { focus: string | null }) {
  const { me } = useAuth();
  const due = useApi<any[]>("/inventory/receiving/due");
  const list = useApi<any[]>("/inventory/inspections");
  const [open, setOpen] = useState<any>(focus ? { id: focus } : null);
  const [rec, setRec] = useState<any>(null);
  return <>
    <h3 style={{ marginTop: 0 }}>Orders with stores goods to come</h3>
    <div className="card" style={{ padding: 0, marginBottom: 14 }}><table><thead><tr><th className="l">Order</th><th className="l">Supplier</th><th className="l">Lines due</th><th></th></tr></thead><tbody>
      {due.data?.map((o) => <tr key={o.id}><td className="l mono">{o.po_no}</td><td className="l">{o.supplier_name}</td>
        <td className="l small-note">{o.lines.map((l: any) => `${l.item ?? "?"} × ${n0(l.due)}`).join(" · ")}</td>
        <td>{can(me, "add") && <button className="small" onClick={() => setRec(o)}>Record delivery</button>}</td></tr>)}
      {due.data?.length === 0 && <tr><td colSpan={4} className="l small-note">No approved order has stores lines still to arrive.</td></tr>}
    </tbody></table></div>
    <h3>Deliveries and their inspection</h3>
    <div className="card" style={{ padding: 0 }}><table><thead><tr><th className="l">Inspection</th><th className="l">Order</th><th className="l">Store</th><th className="l">Received</th><th className="l">Committee</th><th>Value</th><th className="l">GRN</th><th className="l">Status</th></tr></thead><tbody>
      {list.data?.map((r) => <tr key={r.id} className="click" onClick={() => setOpen(r)}><td className="l mono">{r.ins_no}</td><td className="l mono">{r.po_no}</td><td className="l">{r.store}</td>
        <td className="l">{r.received_on} · {r.received_by}</td><td className="l small-note">{r.committee.join(", ")}</td><td>{r.value != null ? n0(r.value) : ""}</td><td className="l mono small-note">{r.grn_no ?? ""}</td><td className="l"><Badge s={r.status} /></td></tr>)}
    </tbody></table></div>
    {rec && <RecordDelivery order={rec} onClose={() => setRec(null)} onDone={(r) => { setRec(null); due.reload(); list.reload(); setOpen(r); }} />}
    {open && <InspectionView id={open.id} onClose={() => { setOpen(null); list.reload(); due.reload(); }} />}
  </>;
}

function RecordDelivery({ order, onClose, onDone }: { order: any; onClose: () => void; onDone: (r: any) => void }) {
  const stores = useApi<any[]>("/inventory/stores");
  const st = useApi<any>("/inventory/settings");
  const [f, setF] = useState<any>({ store: "MAIN", delivery_note: "", committee: "", lines: order.lines.map((l: any) => ({ n: l.n, qty: l.due, code: l.item ?? "", serials: "" })) });
  const act = useAct();
  return <Modal title={`Delivery against ${order.po_no}`} sub={`${order.supplier_name}. The goods wait in receiving until the inspection and acceptance committee signs (at least ${st.data?.committee_min ?? 3}, never you).`} onClose={onClose}>
    <div className="grid g3" style={{ gap: 10 }}>
      <label>Into store<select value={f.store} onChange={(e) => setF({ ...f, store: e.target.value })}>{stores.data?.map((s) => <option key={s.code}>{s.code}</option>)}</select></label>
      <label>Delivery note<input value={f.delivery_note} onChange={(e) => setF({ ...f, delivery_note: e.target.value })} /></label>
      <label>Committee (usernames, comma separated)<input value={f.committee} onChange={(e) => setF({ ...f, committee: e.target.value })} /></label>
    </div>
    <table style={{ marginTop: 10 }}><thead><tr><th>Line</th><th className="l">Ordered</th><th className="l">Item</th><th>Delivered</th><th className="l">Serials (meters)</th></tr></thead><tbody>
      {order.lines.map((l: any, i: number) => <tr key={l.n}><td>{l.n}</td><td className="l">{l.description} <span className="small-note">({n0(l.due)} due @ {n2(l.unit_price)})</span></td>
        <td className="l"><input value={f.lines[i].code} style={{ width: 130 }} onChange={(e) => setF({ ...f, lines: f.lines.map((x: any, j: number) => j === i ? { ...x, code: e.target.value.toUpperCase() } : x) })} /></td>
        <td><input type="number" style={{ width: 80 }} value={f.lines[i].qty} onChange={(e) => setF({ ...f, lines: f.lines.map((x: any, j: number) => j === i ? { ...x, qty: e.target.value } : x) })} /></td>
        <td className="l"><input value={f.lines[i].serials} placeholder="one per line or comma" style={{ width: 220 }} onChange={(e) => setF({ ...f, lines: f.lines.map((x: any, j: number) => j === i ? { ...x, serials: e.target.value } : x) })} /></td></tr>)}
    </tbody></table>
    <div style={{ marginTop: 12 }}><button onClick={() => act(() => post("/inventory/inspections", {
      ...f, po_id: order.id, committee: f.committee.split(/[,\s]+/).filter(Boolean),
      lines: f.lines.map((l: any) => ({ ...l, serials: String(l.serials).split(/[\s,]+/).filter(Boolean) })) }), (r) => `${r.ins_no} waiting for the committee`, onDone)}>Record for inspection</button></div>
  </Modal>;
}

function InspectionView({ id, onClose }: { id: any; onClose: () => void }) {
  const { me } = useAuth();
  const d = useApi<any>(`/inventory/inspections/${id}`);
  const act = useAct();
  const r = d.data;
  return <Modal title={r ? `Inspection ${r.ins_no}` : "Inspection"} sub={r ? `${r.po_no} · ${r.supplier ?? ""} · delivery note ${r.delivery_note ?? "—"} · into ${r.store}` : ""} onClose={onClose}>
    {!r ? <Loading /> : <>
      <div style={{ display: "flex", gap: 8, alignItems: "center", marginBottom: 8 }}><Badge s={r.status} />{r.grn_no && <span className="small-note">GRN <b className="mono">{r.grn_no}</b> · KES {n2(r.value)}</span>}
        <div style={{ flex: 1 }} /><button className="secondary small" onClick={() => openTab(`/inventory/inspections/${r.id}/certificate.pdf`)}>Certificate</button>
        {r.status === "INSPECTION" && me?.username === r.received_by && <button className="ghost small" onClick={() => { const why = prompt("Why cancel this delivery?"); if (why) act(() => post(`/inventory/inspections/${r.id}/cancel`, { reason: why }), "Cancelled", d.reload); }}>Cancel</button>}</div>
      <table><thead><tr><th>Line</th><th className="l">Item</th><th>Delivered</th><th>Accepted</th></tr></thead><tbody>
        {r.lines.map((l: any) => <tr key={l.n}><td>{l.n}</td><td className="l"><span className="mono">{l.code}</span> {l.name}{l.serials?.length ? <div className="small-note mono">{l.serials.join(", ")}</div> : null}</td>
          <td>{n0(l.qty)}</td><td>{r.accepted ? n0(r.accepted.find((a: any) => a.n === l.n)?.qty ?? 0) : "—"}</td></tr>)}
      </tbody></table>
      <h3>Committee</h3>
      <table><tbody>{r.committee.map((u: string) => { const s = r.signoffs.find((x: any) => x.member.toLowerCase() === u.toLowerCase());
        return <tr key={u}><td className="l"><b>{u}</b></td><td className="l">{s ? <span className={`badge ${s.verdict === "REJECT" ? "bad" : s.verdict === "PART" ? "warn" : "ok"}`}>{s.verdict === "REJECT" ? "rejected" : s.verdict === "PART" ? "accepted part" : "accepted"}</span> : <span className="small-note">to sign</span>}</td>
          <td className="l small-note">{s?.note ?? ""}</td><td className="l small-note">{s ? dateTime(s.at) : ""}</td></tr>; })}</tbody></table>
      {r.status === "INSPECTION" && r.waiting_for.some((u: string) => u.toLowerCase() === me?.username?.toLowerCase()) && <SignBox r={r} onDone={d.reload} />}
      <RecordDocuments kind="INV_INSPECTION" refNo={r.ins_no} defaultType="INV_INSPECTION" readOnly compact />
    </>}
  </Modal>;
}

export function SignBox({ r, onDone, base = "/inventory" }: { r: any; onDone: () => void; base?: string }) {
  const [v, setV] = useState("ACCEPT"), [note, setNote] = useState("");
  const [qty, setQty] = useState<Record<number, any>>(Object.fromEntries(r.lines.map((l: any) => [l.n, l.qty])));
  const act = useAct();
  return <div className="card" style={{ marginTop: 10 }}><h3 style={{ marginTop: 0 }}>Your verdict</h3>
    <div style={{ display: "flex", gap: 12, marginBottom: 8 }}>{[["ACCEPT", "Accept all"], ["PART", "Accept part"], ["REJECT", "Reject"]].map(([k, l]) =>
      <label key={k} className="check"><input type="radio" checked={v === k} onChange={() => setV(k)} /> {l}</label>)}</div>
    {v === "PART" && <table><tbody>{r.lines.map((l: any) => <tr key={l.n}><td className="l">{l.code} {l.name}</td><td>of {n0(l.qty)}</td>
      <td><input type="number" style={{ width: 80 }} value={qty[l.n]} onChange={(e) => setQty({ ...qty, [l.n]: e.target.value })} /></td></tr>)}</tbody></table>}
    <label>Remarks<input value={note} onChange={(e) => setNote(e.target.value)} placeholder={v === "ACCEPT" ? "optional" : "what is wrong with the goods"} /></label>
    <button style={{ marginTop: 8 }} onClick={() => act(() => post(`${base}/inspections/${r.id}/sign`, { verdict: v, note, lines: Object.entries(qty).map(([n, q]) => ({ n: Number(n), qty: q })) }),
      (x) => x.status === "INSPECTION" ? "Signed: waiting for the other members" : `Inspection complete: ${x.status.toLowerCase()}`, onDone)}>Sign</button></div>;
}

// ------------------------------------------------------------------ requests & issues
function Issues({ focus }: { focus: string | null }) {
  const { me } = useAuth();
  const [status, setStatus] = useState("REQUESTED");
  const list = useApi<any[]>(`/inventory/requests?status=${status}`, [status]);
  const [open, setOpen] = useState<any>(focus ? { id: focus } : null);
  const [counter, setCounter] = useState(false);
  const [ret, setRet] = useState("");
  return <>
    <div style={{ display: "flex", gap: 8, marginBottom: 10 }}>
      <select value={status} onChange={(e) => setStatus(e.target.value)}><option value="REQUESTED">Waiting to be issued</option><option value="ISSUED">Issued</option><option value="CANCELLED">Cancelled</option><option value="">All</option></select>
      <div style={{ flex: 1 }} />
      {can(me, "add") && <><input placeholder="Issue no. for a return (ISS-…)" value={ret} onChange={(e) => setRet(e.target.value.toUpperCase())} />
        <button className="secondary" disabled={!ret} onClick={() => setOpen({ ret })}>Return</button>
        <button onClick={() => setCounter(true)}>Issue over the counter</button></>}
    </div>
    <div className="card" style={{ padding: 0 }}><table><thead><tr><th className="l">Request</th><th className="l">For</th><th className="l">Asked by</th><th className="l">Store</th><th className="l">Lines</th><th>Cost</th><th className="l">Issue</th><th className="l">Status</th></tr></thead><tbody>
      {list.data?.map((r) => <tr key={r.id} className="click" onClick={() => setOpen(r)}><td className="l mono">{r.req_no}</td><td className="l">{r.target_kind.toLowerCase()} <b>{r.target}</b></td>
        <td className="l">{r.requested_by} <span className="small-note">{dateTime(r.requested_at)}</span></td><td className="l">{r.store}</td>
        <td className="l small-note">{r.lines.map((l: any) => `${l.code} × ${n0(l.qty)}`).join(" · ")}</td><td>{r.value != null ? n2(r.value) : ""}</td>
        <td className="l mono small-note">{r.doc_no ?? ""}</td><td className="l"><Badge s={r.status} /></td></tr>)}
    </tbody></table></div>
    {open?.ret ? <ReturnForm doc={open.ret} onClose={() => { setOpen(null); setRet(""); }} /> : open && <RequestView id={open.id} onClose={() => { setOpen(null); list.reload(); }} />}
    {counter && <CounterIssue onClose={() => { setCounter(false); list.reload(); }} />}
  </>;
}

function RequestView({ id, onClose }: { id: any; onClose: () => void }) {
  const { me } = useAuth();
  const d = useApi<any>(`/inventory/requests/${id}`);
  const act = useAct();
  const r = d.data;
  const [lines, setLines] = useState<Record<string, any>>({});
  const q = (l: any) => lines[l.code]?.qty ?? l.qty;
  return <Modal title={r ? `Request ${r.req_no}` : "Request"} sub={r ? `For ${r.target_kind.toLowerCase()} ${r.target} · asked by ${r.requested_by} · store ${r.store}${r.purpose ? ` · ${r.purpose}` : ""}` : ""} onClose={onClose}>
    {!r ? <Loading /> : <>
      <table><thead><tr><th className="l">Item</th><th>Asked</th><th>In store</th><th>Unit cost</th>{r.status === "REQUESTED" ? <><th>Issue</th><th className="l">Serials</th></> : <th>Issued</th>}</tr></thead><tbody>
        {r.lines.map((l: any) => <tr key={l.code}><td className="l"><span className="mono">{l.code}</span> {l.name}</td><td>{n2(l.qty)} {l.unit}</td>
          <td className={l.in_store < l.qty ? "bad" : ""}>{n2(l.in_store)}</td><td>{l.unit_cost != null ? n2(l.unit_cost) : "—"}</td>
          {r.status === "REQUESTED" ? <><td><input type="number" style={{ width: 80 }} value={q(l)} onChange={(e) => setLines({ ...lines, [l.code]: { ...lines[l.code], qty: e.target.value } })} /></td>
            <td className="l">{l.serialised && <input placeholder="scan / type serials" value={lines[l.code]?.serials ?? ""} onChange={(e) => setLines({ ...lines, [l.code]: { ...lines[l.code], serials: e.target.value } })} />}</td></>
            : <td>{n2(l.issued)}</td>}</tr>)}
      </tbody></table>
      {r.status === "REQUESTED" && can(me, "add") && <div style={{ display: "flex", gap: 8, marginTop: 10 }}>
        <button disabled={me?.username?.toLowerCase() === r.requested_by.toLowerCase()} title={me?.username?.toLowerCase() === r.requested_by.toLowerCase() ? "You asked for these: another person issues them" : ""}
          onClick={() => act(() => post(`/inventory/requests/${r.id}/issue`, { lines: r.lines.map((l: any) => ({ code: l.code, qty: q(l), serials: String(lines[l.code]?.serials ?? "").split(/[\s,]+/).filter(Boolean) })) }),
            (x) => `${x.issue.doc_no}: KES ${n2(x.issue.value)} charged to ${r.target}`, d.reload)}>Issue</button>
        <button className="ghost" onClick={() => { const why = prompt("Why cancel?"); if (why) act(() => post(`/inventory/requests/${r.id}/cancel`, { reason: why }), "Cancelled", d.reload); }}>Cancel the request</button></div>}
      {r.cost && <div className="card" style={{ marginTop: 10 }}><h3 style={{ marginTop: 0 }}>{r.target_kind.toLowerCase()} {r.target}: materials at cost KES {n2(r.cost.total)}</h3>
        <table><tbody>{r.cost.lines.map((x: any) => <tr key={x.code}><td className="l mono">{x.code}</td><td className="l">{x.name}</td><td>{n2(x.qty)}</td><td>{n2(x.value)}</td></tr>)}</tbody></table></div>}
      {r.moves.length > 0 && <div className="small-note" style={{ marginTop: 8 }}>Issue {r.doc_no} by {r.issued_by} to {r.issued_to}, {dateTime(r.issued_at)} · method {r.moves[0].method} · posting {r.moves[0].posting_id}</div>}
    </>}
  </Modal>;
}

function CounterIssue({ onClose }: { onClose: () => void }) {
  const t = useApi<any>("/inventory");
  const stores = useApi<any[]>("/inventory/stores");
  const [f, setF] = useState<any>({ store: "MAIN", target_kind: "WORK", target: "", department: "", issued_to: "", lines: [{ code: "", qty: 1 }] });
  const act = useAct();
  return <Modal title="Issue over the counter" sub="The request and the issue in one go, to the person collecting (never yourself)." onClose={onClose}>
    <div className="grid g3" style={{ gap: 10 }}>
      <label>Store<select value={f.store} onChange={(e) => setF({ ...f, store: e.target.value })}>{stores.data?.map((s) => <option key={s.code}>{s.code}</option>)}</select></label>
      <label>Charged to<select value={f.target_kind} onChange={(e) => setF({ ...f, target_kind: e.target.value })}>{Object.entries(t.data?.targets ?? {}).map(([k, l]) => <option key={k} value={k}>{l as string}</option>)}</select></label>
      <label>{f.target_kind === "JOB" ? "Job no." : f.target_kind === "PROJECT" ? "Project code" : f.target_kind === "ASSET" ? "Asset no." : f.target_kind === "DEPT" ? "Department" : "Work order / ticket"}<input value={f.target} onChange={(e) => setF({ ...f, target: e.target.value })} /></label>
      {f.target_kind === "DEPT" && <label>Department code<input value={f.department} onChange={(e) => setF({ ...f, department: e.target.value })} /></label>}
      <label>Collected by (username)<input value={f.issued_to} onChange={(e) => setF({ ...f, issued_to: e.target.value })} /></label>
    </div>
    <LinesEditor lines={f.lines} setLines={(lines) => setF({ ...f, lines })} />
    <div style={{ marginTop: 12 }}><button onClick={() => act(() => post("/inventory/issue-now", f), (r) => `${r.issue.doc_no}: KES ${n2(r.issue.value)}`, onClose)}>Issue</button></div>
  </Modal>;
}

function ReturnForm({ doc, onClose }: { doc: string; onClose: () => void }) {
  const d = useApi<any[]>(`/inventory/issues/${doc}`);
  const [q, setQ] = useState<Record<string, any>>({}), [reason, setReason] = useState("");
  const act = useAct();
  return <Modal title={`Return against ${doc}`} sub="What comes back goes into the store it left, at the cost it went out at; the job is credited." onClose={onClose}>
    {!d.data ? <><ErrorBox error={d.error} /><Loading /></> : <>
      <table><thead><tr><th className="l">Item</th><th>Issued</th><th>Back already</th><th>Coming back</th></tr></thead><tbody>
        {d.data.map((l) => <tr key={l.id}><td className="l"><span className="mono">{l.code}</span> {l.name}</td><td>{n2(l.qty)}</td><td>{n2(l.back_qty)}</td>
          <td><input type="number" style={{ width: 80 }} value={q[l.code] ?? ""} onChange={(e) => setQ({ ...q, [l.code]: e.target.value })} /></td></tr>)}
      </tbody></table>
      <label>Why<input value={reason} onChange={(e) => setReason(e.target.value)} /></label>
      <button style={{ marginTop: 8 }} onClick={() => act(() => post(`/inventory/issues/${doc}/returns`, { reason, lines: Object.entries(q).map(([code, qty]) => ({ code, qty })) }),
        (r) => `${r.doc_no}: KES ${n2(r.value)} back`, onClose)}>Record the return</button></>}
  </Modal>;
}

// ------------------------------------------------------------------ transfers
function Transfers() {
  const { me } = useAuth();
  const list = useApi<any[]>("/inventory/transfers");
  const stores = useApi<any[]>("/inventory/stores");
  const [f, setF] = useState<any>(null);
  const act = useAct();
  return <>
    <div style={{ display: "flex", marginBottom: 10 }}><div style={{ flex: 1 }} />{can(me, "add") && <button onClick={() => setF({ from_store: "MAIN", to_store: "", lines: [{ code: "", qty: 1 }] })}>Send to another store</button>}</div>
    <div className="card" style={{ padding: 0 }}><table><thead><tr><th className="l">Transfer</th><th className="l">From → to</th><th className="l">Lines</th><th>Value</th><th className="l">Sent</th><th className="l">Received</th><th className="l">Status</th><th></th></tr></thead><tbody>
      {list.data?.map((t) => <tr key={t.id}><td className="l mono">{t.tr_no}</td><td className="l">{t.from_store} → {t.to_store}</td><td className="l small-note">{t.lines.map((l: any) => `${l.code} × ${n0(l.qty)}`).join(" · ")}</td>
        <td>{n2(t.value)}</td><td className="l small-note">{t.sent_by} {dateTime(t.sent_at)}</td><td className="l small-note">{t.received_by ? `${t.received_by} ${dateTime(t.received_at)}` : ""}</td><td className="l"><Badge s={t.status} /></td>
        <td>{t.status === "IN_TRANSIT" && can(me, "add") && t.sent_by !== me?.username && <button className="small" onClick={() => act(() => post(`/inventory/transfers/${t.id}/receive`, {}), "Received", list.reload)}>Receive</button>}</td></tr>)}
    </tbody></table></div>
    {f && <Modal title="Send to another store" sub="Out at cost now, in transit until the other store confirms what arrived (another person). The receipt keeps each layer's cost and date." onClose={() => setF(null)}>
      <div className="grid g2" style={{ gap: 10 }}>{(["from_store", "to_store"] as const).map((k) => <label key={k}>{k === "from_store" ? "From" : "To"}<select value={f[k]} onChange={(e) => setF({ ...f, [k]: e.target.value })}>
        <option value="">—</option>{stores.data?.map((s) => <option key={s.code}>{s.code}</option>)}</select></label>)}</div>
      <LinesEditor lines={f.lines} setLines={(lines) => setF({ ...f, lines })} />
      <button style={{ marginTop: 12 }} onClick={() => act(() => post("/inventory/transfers", f), (r) => `${r.tr_no} sent: KES ${n2(r.value)} in transit`, () => { setF(null); list.reload(); })}>Send</button>
    </Modal>}
  </>;
}

// ------------------------------------------------------------------ stock takes
function Counts({ focus }: { focus: string | null }) {
  const { me } = useAuth();
  const list = useApi<any[]>("/inventory/counts");
  const stores = useApi<any[]>("/inventory/stores");
  const [open, setOpen] = useState<any>(focus);
  const [st, setSt] = useState("");
  const act = useAct();
  return <>
    <div style={{ display: "flex", gap: 8, marginBottom: 10 }}><div style={{ flex: 1 }} />
      {can(me, "add") && <><select value={st} onChange={(e) => setSt(e.target.value)}><option value="">Store to count…</option>{stores.data?.filter((s) => !s.counting_id).map((s) => <option key={s.code}>{s.code}</option>)}</select>
        <button disabled={!st} onClick={() => { if (confirm(`Close ${st} for counting? Nothing moves in or out until the count is decided.`)) act(() => post("/inventory/counts", { store: st, blind: true }), (r) => `${r.count_no} started`, (r) => { list.reload(); setOpen(r.id); }); }}>Start a stock take</button></>}</div>
    <div className="card" style={{ padding: 0 }}><table><thead><tr><th className="l">Count</th><th className="l">Store</th><th>Counted</th><th>Surplus</th><th>Shortage</th><th className="l">Started</th><th className="l">Decided</th><th className="l">Status</th></tr></thead><tbody>
      {list.data?.map((c) => <tr key={c.id} className="click" onClick={() => setOpen(c.id)}><td className="l mono">{c.count_no}</td><td className="l">{c.store}</td><td>{c.counted}/{c.items}</td>
        <td>{c.gain != null ? n2(c.gain) : ""}</td><td className={Number(c.loss) ? "bad" : ""}>{c.loss != null ? n2(c.loss) : ""}</td><td className="l small-note">{c.started_by} {dateTime(c.started_at)}</td>
        <td className="l small-note">{c.decided_by ?? ""}</td><td className="l"><Badge s={c.status} /></td></tr>)}
    </tbody></table></div>
    {open && <CountView id={open} onClose={() => { setOpen(null); list.reload(); }} />}
  </>;
}

function CountView({ id, onClose }: { id: any; onClose: () => void }) {
  const { me } = useAuth();
  const d = useApi<any>(`/inventory/counts/${id}`);
  const act = useAct();
  const [vals, setVals] = useState<Record<string, any>>({});
  const c = d.data;
  return <Modal title={c ? `Stock take ${c.count_no} — ${c.store}` : "Stock take"} sub={c ? `${c.blind ? "Blind count" : "Open count"} · started by ${c.started_by} ${dateTime(c.started_at)}${c.note ? ` · ${c.note}` : ""}` : ""} onClose={onClose}>
    {!c ? <Loading /> : <>
      <div style={{ display: "flex", gap: 8, alignItems: "center", marginBottom: 8 }}><Badge s={c.status} /><span className="small-note">{c.counted} of {c.lines.length} counted</span><div style={{ flex: 1 }} />
        <button className="secondary small" onClick={() => openTab(`/inventory/counts/${c.id}/sheet.pdf`)}>{c.status === "COUNTING" ? "Count sheet" : "Variance report"}</button></div>
      {c.status === "COUNTING" ? <table><thead><tr><th className="l">Bin</th><th className="l">Item</th>{!c.blind || can(me, "approve") ? <th>System</th> : null}<th>Counted</th></tr></thead><tbody>
        {c.lines.map((l: any) => <tr key={l.code}><td className="l small-note">{l.bin ?? ""}</td><td className="l"><span className="mono">{l.code}</span> {l.name}</td>
          {!c.blind || can(me, "approve") ? <td className="small-note">{l.system ?? "—"}</td> : null}
          <td><input type="number" style={{ width: 90 }} value={vals[l.code] ?? l.counted ?? ""} onChange={(e) => setVals({ ...vals, [l.code]: e.target.value })} /></td></tr>)}
      </tbody></table> : <table><thead><tr><th className="l">Item</th><th>System</th><th>Counted</th><th>Variance</th><th>Value</th></tr></thead><tbody>
        {(c.variance ?? []).map((v: any) => <tr key={v.code}><td className="l"><span className="mono">{v.code}</span> {v.name}</td><td>{n2(v.system)}</td><td>{n2(v.counted)}</td>
          <td className={v.qty < 0 ? "bad" : "ok"}>{v.qty > 0 ? "+" : ""}{n2(v.qty)}</td><td>{n2(v.value)}</td></tr>)}
        {(c.variance ?? []).length === 0 && <tr><td colSpan={5} className="l">No variance: the count agrees with the stores ledger.</td></tr>}
        <tr className="total"><td className="l" colSpan={4}><b>Surplus {n2(c.gain)} · shortage {n2(c.loss)}</b></td><td></td></tr></tbody></table>}
      <div style={{ display: "flex", gap: 8, marginTop: 10, flexWrap: "wrap" }}>
        {c.status === "COUNTING" && can(me, "add") && <>
          <button className="secondary" onClick={() => act(() => post(`/inventory/counts/${c.id}/lines`, { lines: Object.entries(vals).filter(([, v]) => v !== "").map(([code, counted]) => ({ code, counted })) }), "Counts saved", () => { setVals({}); d.reload(); })}>Save counts</button>
          <button onClick={() => act(() => post(`/inventory/counts/${c.id}/submit`, {}), "Submitted for approval", d.reload)}>Submit the count</button></>}
        {c.status === "SUBMITTED" && can(me, "approve") && <>
          <button onClick={() => act(() => post(`/inventory/counts/${c.id}/approve`, {}), (r) => r.status === "APPROVED" ? "Variance booked; the store is open again" : r.message, d.reload)}>Approve the variance</button>
          <button className="secondary" onClick={() => { const n = prompt("What should be counted again?"); if (n) act(() => post(`/inventory/counts/${c.id}/reject`, { note: n }), "Sent back for a recount", d.reload); }}>Send back</button></>}
        {["COUNTING", "SUBMITTED"].includes(c.status) && can(me, "add") && <button className="ghost" onClick={() => { const w = prompt("Why cancel the count? (nothing is booked)"); if (w) act(() => post(`/inventory/counts/${c.id}/cancel`, { reason: w }), "Cancelled", d.reload); }}>Cancel</button>}
      </div>
    </>}
  </Modal>;
}

// ------------------------------------------------------------------ reorder
function Reorder() {
  const { me } = useAuth();
  const d = useApi<any[]>("/inventory/reorder");
  const [pick, setPick] = useState<Record<string, any>>({});
  const act = useAct();
  return <>
    <p className="small-note" style={{ marginTop: 0 }}>Items at or under their reorder level, counting what is already on order. Tick them to raise one draft purchase requisition on the stores vote; the requester sends it on for approval and procurement orders it.</p>
    <div className="card" style={{ padding: 0 }}><table><thead><tr><th></th><th className="l">Item</th><th>On hand</th><th>On order</th><th>Reorder at</th><th>Suggested</th><th>Unit cost</th><th>Value</th></tr></thead><tbody>
      {d.data?.map((x) => <tr key={x.code}><td><input type="checkbox" checked={!!pick[x.code]} onChange={(e) => setPick(e.target.checked ? { ...pick, [x.code]: x.suggest } : Object.fromEntries(Object.entries(pick).filter(([k]) => k !== x.code)))} /></td>
        <td className="l"><span className="mono">{x.code}</span> {x.name}</td><td className="bad">{n2(x.on_hand)}</td><td>{n2(x.on_order)}</td><td>{n2(x.reorder_level)}</td>
        <td>{pick[x.code] != null ? <input type="number" style={{ width: 80 }} value={pick[x.code]} onChange={(e) => setPick({ ...pick, [x.code]: e.target.value })} /> : n2(x.suggest)}</td><td>{n2(x.unit_cost)}</td><td>{n0(x.value)}</td></tr>)}
      {d.data?.length === 0 && <tr><td colSpan={8} className="l small-note">Nothing under its reorder level.</td></tr>}
    </tbody></table></div>
    {can(me, "view") && <button style={{ marginTop: 10 }} disabled={!Object.keys(pick).length} onClick={() => act(() => post("/inventory/reorder/requisition", { lines: Object.entries(pick).map(([code, qty]) => ({ code, qty })) }),
      (r) => `Requisition ${r.req_no} drafted (Budget → Requisitions)`, () => setPick({}))}>Raise a requisition ({Object.keys(pick).length})</button>}
  </>;
}

// ------------------------------------------------------------------ meters
function Meters() {
  const d = useApi<any>("/inventory/meters");
  const [f, setF] = useState({ item: "", store: "", status: "IN_STORE" });
  const s = useApi<any[]>(`/inventory/meters/serials?item=${f.item}&store=${f.store}&status=${f.status}`, [f]);
  if (!d.data) return <Loading />;
  return <>
    <div className="grid g2" style={{ alignItems: "start" }}>
      <div className="card" style={{ padding: 0 }}><h3 style={{ margin: 12 }}>Serials in the stores against the stores ledger</h3><table><thead><tr><th className="l">Item</th><th className="l">Store</th><th>Ledger</th><th>Serials in store</th><th></th></tr></thead><tbody>
        {d.data.check.map((c: any) => <tr key={c.code + c.store} className="click" onClick={() => setF({ ...f, item: c.code, store: c.store })}><td className="l mono">{c.code}</td><td className="l">{c.store}</td><td>{n0(c.ledger)}</td><td>{n0(c.serials)}</td>
          <td>{c.agrees ? <span className="badge ok">agrees</span> : <span className="badge bad">differs</span>}</td></tr>)}
      </tbody></table>{d.data.unvalued > 0 && <div className="small-note" style={{ margin: 12 }}>{n0(d.data.unvalued)} meter(s) in the store were registered before the stores ledger (by serial only, not valued).</div>}</div>
      <div className="card" style={{ padding: 0 }}><h3 style={{ margin: 12 }}>By status</h3><table><tbody>
        {d.data.counts.map((c: any, i: number) => <tr key={i} className="click" onClick={() => setF({ item: c.item, store: c.store, status: c.status })}><td className="l mono">{c.item || "(no item)"}</td><td className="l">{c.store}</td><td className="l"><Badge s={c.status} /></td><td>{n0(c.n)}</td></tr>)}
      </tbody></table></div>
    </div>
    <h3>Serials {f.item && `· ${f.item}`} {f.store && `· ${f.store}`} · {f.status.toLowerCase().replace("_", " ")}</h3>
    <div className="card" style={{ padding: 0 }}><table><thead><tr><th className="l">Serial</th><th className="l">Item</th><th className="l">Store</th><th className="l">Status</th><th className="l">Reference</th><th className="l">Account</th><th className="l">Received</th></tr></thead><tbody>
      {s.data?.slice(0, 300).map((m) => <tr key={m.serial}><td className="l mono">{m.serial}</td><td className="l">{m.item ?? ""}</td><td className="l">{m.store ?? ""}</td><td className="l"><Badge s={m.status} /></td>
        <td className="l small-note">{m.ref ?? m.batch ?? ""}</td><td className="l mono small-note">{m.acc_no ?? ""}</td><td className="l small-note">{m.received_on}</td></tr>)}
    </tbody></table></div>
  </>;
}

// ------------------------------------------------------------------ movements
function Moves() {
  const [f, setF] = useState({ store: "", code: "", kind: "", target: "", since: "", until: "" });
  const d = useApi<any[]>(`/inventory/moves?${new URLSearchParams(f as any).toString()}`, [f]);
  const set = (k: string, v: string) => setF({ ...f, [k]: v });
  return <>
    <div className="toolbar" style={{ display: "flex", gap: 8, marginBottom: 10, flexWrap: "wrap" }}>
      <input placeholder="Store" value={f.store} onChange={(e) => set("store", e.target.value.toUpperCase())} style={{ width: 90 }} />
      <input placeholder="Item" value={f.code} onChange={(e) => set("code", e.target.value.toUpperCase())} style={{ width: 130 }} />
      <select value={f.kind} onChange={(e) => set("kind", e.target.value)}><option value="">Every kind</option>{Object.entries(KIND).map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select>
      <input placeholder="Job / project / asset" value={f.target} onChange={(e) => set("target", e.target.value)} />
      <input type="date" value={f.since} onChange={(e) => set("since", e.target.value)} /><input type="date" value={f.until} onChange={(e) => set("until", e.target.value)} />
      <div style={{ flex: 1 }} /><button className="secondary" onClick={() => download(`/inventory/export/moves?date_from=${f.since}&date_to=${f.until}`)}>Excel</button>
      <button className="secondary" onClick={() => download(`/inventory/export/movement?date_from=${f.since}&date_to=${f.until}`)}>Movement summary</button>
    </div>
    <div className="card" style={{ padding: 0 }}><table><thead><tr><th className="l">Date</th><th className="l">Document</th><th className="l">Kind</th><th className="l">Store</th><th className="l">Item</th><th>Qty</th><th>Value</th><th className="l">Method</th><th className="l">To / from</th><th className="l">By</th><th>Posting</th></tr></thead><tbody>
      {d.data?.map((m) => <tr key={m.id}><td className="l">{m.on_date}</td><td className="l mono small-note">{m.doc_no}</td><td className="l">{KIND[m.kind] ?? m.kind}</td><td className="l">{m.store}</td>
        <td className="l"><span className="mono">{m.code}</span> <span className="small-note">{m.name}</span>{m.serial ? <div className="small-note mono">{m.serial}</div> : null}</td>
        <td className={Number(m.qty) < 0 ? "bad" : ""}>{n2(m.qty)}</td><td>{n2(m.value)}</td><td className="l small-note">{m.method ?? ""}</td>
        <td className="l small-note">{m.target_kind ? `${m.target_kind.toLowerCase()} ${m.target}` : ""}</td><td className="l small-note">{m.by_user}</td><td className="small-note">{m.posting_id ?? ""}</td></tr>)}
    </tbody></table></div>
  </>;
}

// ------------------------------------------------------------------ valuation
function Valuation() {
  const { me } = useAuth();
  const d = useApi<any>("/inventory/valuation");
  const age = useApi<any[]>("/inventory/reports/ageing");
  const [prop, setProp] = useState<any>(null);
  const [prev, setPrev] = useState<any>(null);
  const act = useAct();
  if (!d.data) return <Loading />;
  const p = d.data.policy, t = d.data.tie_out;
  return <>
    <div className="grid g4" style={{ marginBottom: 12 }}>
      <Stat label="Method in force" value={p.method === "FIFO" ? "FIFO" : "Weighted average"} hint={`FY ${p.fy}/${String(p.fy + 1).slice(-2)} · ${p.label}`} />
      <Stat label="Stores" value={`KES ${n0(t.stores)}`} hint={Number(t.in_transit) ? `+ ${n0(t.in_transit)} in transit` : "nothing in transit"} />
      <Stat label="GL inventory account" value={`KES ${n0(t.ledger)}`} tone={t.agrees ? "ok" : "bad"} hint={t.agrees ? "agrees to the cent" : `differs by ${n2(t.difference)}`} />
      <Stat label="Items out of line" value={n0(t.items_out_of_line.length)} tone={t.items_out_of_line.length ? "bad" : "ok"} hint="balance = movements = layers, item by item" />
    </div>
    <div className="grid g2" style={{ alignItems: "start" }}>
      <div className="card"><h3 style={{ marginTop: 0 }}>The cost formula</h3>
        <p className="small-note">FIFO by default; weighted average may be chosen. A change is a change of accounting policy (IPSAS 3): only from the first day of a financial year that has not moved stock yet, approved by another person, applied retrospectively — a revaluation journal against accumulated surplus and a policy note for the financial statements.</p>
        <table><thead><tr><th className="l">From</th><th className="l">Change</th><th>Revaluation</th><th className="l">Status</th><th></th></tr></thead><tbody>
          {p.history.map((h: any) => <tr key={h.fy}><td className="l">{h.effective_from}</td><td className="l">{h.previous} → <b>{h.method}</b><div className="small-note">{h.reason}</div></td><td>{h.revaluation != null ? n2(h.revaluation) : ""}</td><td className="l"><Badge s={h.status} /></td>
            <td>{h.status === "PROPOSED" && can(me, "approve") && <button className="small" onClick={() => act(() => post(`/inventory/policy/${h.fy}/approve`, {}), (r) => r.status === "APPROVED" ? `Approved: KES ${n2(r.revaluation)} revaluation` : r.message, d.reload)}>Approve</button>}
              {h.status === "APPROVED" && <button className="ghost small" onClick={() => openTab(`/inventory/policy/${h.fy}/note.pdf`)}>Note</button>}</td></tr>)}
          {p.history.length === 0 && <tr><td colSpan={5} className="l small-note">No change of method: {p.default} since the stores ledger began.</td></tr>}
        </tbody></table>
        {can(me, "approve") && <button className="secondary" style={{ marginTop: 10 }} onClick={() => setProp({ fy: p.fy + 1, method: p.method === "FIFO" ? "WAC" : "FIFO", reason: "", note: "" })}>Propose a change of method…</button>}
      </div>
      <div className="card" style={{ padding: 0 }}><h3 style={{ margin: 12 }}>Ageing (open receipt layers)</h3><table><thead><tr><th className="l">Item</th><th>&lt; 90 d</th><th>90–180</th><th>180–365</th><th>&gt; 1 yr</th><th className="l"></th></tr></thead><tbody>
        {age.data?.slice(0, 15).map((a) => <tr key={a.code}><td className="l mono">{a.code}</td><td>{n0(a.b0)}</td><td>{n0(a.b90)}</td><td>{n0(a.b180)}</td><td className={a.b365 ? "bad" : ""}>{n0(a.b365)}</td>
          <td className="l">{a.slow && <span className="badge warn">slow-moving</span>}</td></tr>)}</tbody></table></div>
    </div>
    <div style={{ display: "flex", margin: "14px 0 6px" }}><h3 style={{ margin: 0, flex: 1 }}>Valuation by store and item</h3><button className="secondary" onClick={() => download("/inventory/export/valuation")}>Excel</button></div>
    <div className="card" style={{ padding: 0 }}><table><thead><tr><th className="l">Store</th><th className="l">Item</th><th>Quantity</th><th>Unit cost</th><th>Value</th></tr></thead><tbody>
      {d.data.balances.map((b: any) => <tr key={b.store + b.code}><td className="l">{b.store}</td><td className="l"><span className="mono">{b.code}</span> {b.name}</td><td>{n2(b.qty)} {b.unit}</td><td>{n2(b.unit_cost)}</td><td><b>{n2(b.value)}</b></td></tr>)}
    </tbody></table></div>
    {prop && <Modal title="Propose a change of the cost formula" sub="From the first day of a financial year with no movements yet. Another person approves it." onClose={() => { setProp(null); setPrev(null); }}>
      <div className="grid g2" style={{ gap: 10 }}>
        <label>Financial year starting<input type="number" value={prop.fy} onChange={(e) => setProp({ ...prop, fy: Number(e.target.value) })} /></label>
        <label>New method<select value={prop.method} onChange={(e) => setProp({ ...prop, method: e.target.value })}><option value="FIFO">FIFO</option><option value="WAC">Weighted average</option></select></label>
      </div>
      <label>Reason<input value={prop.reason} onChange={(e) => setProp({ ...prop, reason: e.target.value })} placeholder="why the new method gives more relevant or reliable information" /></label>
      <label>Policy note for the financial statements<textarea rows={4} value={prop.note} onChange={(e) => setProp({ ...prop, note: e.target.value })} /></label>
      {prev && <div className="callout info">Revaluing every store and item as if {prev.method} had always applied: <b>KES {n2(prev.difference)}</b> on {prev.items} store-item(s); journal dated {prev.effective_from}.</div>}
      <div style={{ display: "flex", gap: 8, marginTop: 10 }}>
        <button className="secondary" onClick={() => act(() => post("/inventory/policy/preview", prop), undefined, setPrev)}>Preview the revaluation</button>
        <button onClick={() => act(() => post("/inventory/policy", prop), "Proposed: waiting for another person's approval", () => { setProp(null); d.reload(); })}>Propose</button></div>
    </Modal>}
  </>;
}

// ------------------------------------------------------------------ stores & settings
function Settings() {
  const { me } = useAuth();
  const s = useApi<any>("/inventory/settings");
  const stores = useApi<any[]>("/inventory/stores");
  const [f, setF] = useState<any>(null);
  const [st, setSt] = useState<any>(null);
  const act = useAct();
  const v = f ?? s.data;
  if (!v) return <Loading />;
  const LABEL: Record<string, string> = { method: "Cost formula (until the first movement; later only from a year start)", inventory_account: "Inventory account", takeon_account: "Take-on / receipts without an order",
    job_account: "Issues to meter and connection jobs", work_account: "Issues to repairs and asset maintenance", dept_account: "General issues to a department", project_account: "Issues to capital projects (work in progress)",
    variance_account: "Stock take gains and losses", surplus_account: "Accumulated surplus (change of method)", default_store: "Store the connection requisitions issue from",
    committee_min: "Inspection committee: at least", stock_vote: "Budget line for store purchases (reorder requisitions)", count_tolerance_pct: "Count tolerance %" };
  return <div className="grid g2" style={{ alignItems: "start" }}>
    <div className="card"><h3 style={{ marginTop: 0 }}>Settings</h3>
      {Object.keys(LABEL).map((k) => <label key={k}>{LABEL[k]}{k === "method" ? <select value={v[k]} onChange={(e) => setF({ ...v, [k]: e.target.value })}><option value="FIFO">FIFO</option><option value="WAC">Weighted average</option></select>
        : <input value={v[k] ?? ""} onChange={(e) => setF({ ...v, [k]: e.target.value })} />}</label>)}
      {can(me, "edit") && <button style={{ marginTop: 10 }} disabled={!f} onClick={() => act(() => put("/inventory/settings", Object.fromEntries(Object.entries(f).filter(([k, x]) => x !== s.data[k]))), "Saved", () => { setF(null); s.reload(); })}>Save</button>}
    </div>
    <div className="card" style={{ padding: 0 }}><div style={{ display: "flex", margin: 12 }}><h3 style={{ margin: 0, flex: 1 }}>Stores</h3>{can(me, "add") && <button className="small" onClick={() => setSt({ kind: "SUB", active: true })}>New store</button>}</div>
      <table><thead><tr><th className="l">Code</th><th className="l">Name</th><th className="l">Kind</th><th className="l">Keeper</th><th>Value</th><th></th></tr></thead><tbody>
        {stores.data?.map((x) => <tr key={x.code} className={x.active ? "" : "muted"}><td className="l mono">{x.code}</td><td className="l">{x.name}<div className="small-note">{x.location ?? ""}</div></td><td className="l small-note">{x.kind.toLowerCase()}</td>
          <td className="l small-note">{x.keeper ?? ""}</td><td>{n0(x.value)}</td><td>{can(me, "add") && <button className="ghost small" onClick={() => setSt(x)}>Edit</button>}</td></tr>)}
      </tbody></table></div>
    {st && <Modal title={st.code ? `Store ${st.code}` : "New store"} onClose={() => setSt(null)}>
      <div className="grid g2" style={{ gap: 10 }}>
        <label>Code<input value={st.code ?? ""} onChange={(e) => setSt({ ...st, code: e.target.value.toUpperCase() })} /></label>
        <label>Name<input value={st.name ?? ""} onChange={(e) => setSt({ ...st, name: e.target.value })} /></label>
        <label>Kind<select value={st.kind} onChange={(e) => setSt({ ...st, kind: e.target.value })}><option value="STORE">Store</option><option value="SUB">Sub-store</option><option value="VAN">Van</option><option value="SITE">Site store</option></select></label>
        <label>Location<input value={st.location ?? ""} onChange={(e) => setSt({ ...st, location: e.target.value })} /></label>
        <label>Storekeeper (username)<input value={st.keeper ?? ""} onChange={(e) => setSt({ ...st, keeper: e.target.value })} /></label>
        <label className="check"><input type="checkbox" checked={st.active !== false} onChange={(e) => setSt({ ...st, active: e.target.checked })} /> Open</label>
      </div>
      <button style={{ marginTop: 10 }} onClick={() => act(() => post("/inventory/stores", st), "Saved", () => { setSt(null); stores.reload(); })}>Save</button>
    </Modal>}
  </div>;
}

// ------------------------------------------------------------------ my materials (any member of staff)
export function MyMaterials() {
  const mine = useApi<any[]>("/inventory/my/requests");
  const ins = useApi<any[]>("/inventory/my/inspections");
  const opt = useApi<any>("/inventory/my/options");
  const [f, setF] = useState<any>(null);
  const [open, setOpen] = useState<any>(null);
  const act = useAct();
  return <>
    <PageHeader title="My materials" sub="Ask the store for what a job needs; see what was issued and what it cost the job. Deliveries you inspect are here too." />
    <div style={{ display: "flex", marginBottom: 10 }}><div style={{ flex: 1 }} /><button onClick={() => setF({ store: opt.data?.default_store ?? "MAIN", target_kind: "JOB", target: "", purpose: "", lines: [{ code: "", qty: 1 }] })}>Ask the store</button></div>
    <div className="card" style={{ padding: 0 }}><table><thead><tr><th className="l">Request</th><th className="l">For</th><th className="l">Lines</th><th className="l">Status</th><th>Issued at cost</th><th>Job cost so far</th></tr></thead><tbody>
      {mine.data?.map((r) => <tr key={r.id}><td className="l mono">{r.req_no}</td><td className="l">{r.target_kind.toLowerCase()} {r.target}</td><td className="l small-note">{r.lines.map((l: any) => `${l.code} × ${n0(l.qty)}`).join(" · ")}</td>
        <td className="l"><Badge s={r.status} /></td><td>{r.value != null ? n2(r.value) : ""}</td><td>{r.cost != null ? <b>{n2(r.cost)}</b> : ""}</td></tr>)}
      {mine.data?.length === 0 && <tr><td colSpan={6} className="l small-note">You have not asked the store for anything yet.</td></tr>}
    </tbody></table></div>
    <h3>Inspections I sit on</h3>
    <div className="card" style={{ padding: 0 }}><table><tbody>
      {ins.data?.map((r) => <tr key={r.id} className="click" onClick={() => setOpen(r)}><td className="l mono">{r.ins_no}</td><td className="l">{r.po_no} · {r.supplier}</td><td className="l small-note">{r.received_on}</td><td className="l"><Badge s={r.status} /></td></tr>)}
      {ins.data?.length === 0 && <tr><td className="l small-note">No deliveries waiting for you.</td></tr>}
    </tbody></table></div>
    {open && <MyInspection id={open.id} onClose={() => { setOpen(null); ins.reload(); }} />}
    {f && <Modal title="Ask the store" sub="The storekeeper issues it (never you); the cost goes straight onto the job." onClose={() => setF(null)}>
      <div className="grid g3" style={{ gap: 10 }}>
        <label>Store<select value={f.store} onChange={(e) => setF({ ...f, store: e.target.value })}>{opt.data?.stores.map((s: any) => <option key={s.code}>{s.code}</option>)}</select></label>
        <label>For<select value={f.target_kind} onChange={(e) => setF({ ...f, target_kind: e.target.value })}>{Object.entries(opt.data?.targets ?? {}).map(([k, l]) => <option key={k} value={k}>{l as string}</option>)}</select></label>
        <label>Reference{f.target_kind === "JOB" && opt.data?.jobs.length ? <select value={f.target} onChange={(e) => setF({ ...f, target: e.target.value })}><option value="">—</option>
          {opt.data.jobs.map((j: any) => <option key={j.job_no} value={j.job_no}>{j.job_no} {j.name ?? ""}</option>)}</select> : <input value={f.target} onChange={(e) => setF({ ...f, target: e.target.value })} />}</label>
      </div>
      <label>Purpose<input value={f.purpose} onChange={(e) => setF({ ...f, purpose: e.target.value })} /></label>
      <table><tbody>{f.lines.map((l: any, i: number) => <tr key={i}><td className="l"><select value={l.code} onChange={(e) => setF({ ...f, lines: f.lines.map((x: any, j: number) => j === i ? { ...x, code: e.target.value } : x) })}>
        <option value="">—</option>{opt.data?.items.map((m: any) => <option key={m.code} value={m.code}>{m.code} {m.name}</option>)}</select></td>
        <td><input type="number" style={{ width: 80 }} value={l.qty} onChange={(e) => setF({ ...f, lines: f.lines.map((x: any, j: number) => j === i ? { ...x, qty: e.target.value } : x) })} /></td></tr>)}</tbody></table>
      <button className="ghost small" onClick={() => setF({ ...f, lines: [...f.lines, { code: "", qty: 1 }] })}>+ line</button>
      <div style={{ marginTop: 10 }}><button onClick={() => act(() => post("/inventory/my/requests", f), (r) => `${r.req_no} sent to the store`, () => { setF(null); mine.reload(); })}>Send to the store</button></div>
    </Modal>}
  </>;
}

function MyInspection({ id, onClose }: { id: any; onClose: () => void }) {
  const { me } = useAuth();
  const d = useApi<any>(`/inventory/my/inspections/${id}`);
  const r = d.data;
  return <Modal title={r ? `Inspection ${r.ins_no}` : "Inspection"} sub={r ? `${r.po_no} · ${r.supplier ?? ""} · delivered ${r.received_on}` : ""} onClose={onClose}>
    {!r ? <Loading /> : <>
      <table><tbody>{r.lines.map((l: any) => <tr key={l.n}><td className="l"><span className="mono">{l.code}</span> {l.name}</td><td>{n0(l.qty)} {l.unit}</td></tr>)}</tbody></table>
      {r.status === "INSPECTION" && r.waiting_for.some((u: string) => u.toLowerCase() === me?.username?.toLowerCase()) ? <SignBox r={r} onDone={d.reload} base="/inventory/my" /> : <p><Badge s={r.status} /></p>}
    </>}
  </Modal>;
}
