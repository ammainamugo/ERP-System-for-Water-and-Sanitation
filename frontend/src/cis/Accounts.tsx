import { useEffect, useState } from "react";
import { RecordDocuments } from "../components/Documents";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { patch, post, qs } from "../api";
import { useAuth } from "../auth";
import { ErrorBox, Loading, PageHeader, Stat, Tabs, useApi } from "../components/ui";
import { dateTime, kes, month, n0, n2 } from "../format";
import { Icon } from "../icons";
import { useNotify } from "../notify";
import { ConsumptionChart, MapBox, Modal, UserBox } from "./common";
import { InvoiceView } from "./Invoices";
import { NewRequest, RequestView } from "./Requests";
import { AccountTickets } from "../crm/Tickets";
import { Att, DocPicker } from "./pickers";
import { statusGroup, useRefData } from "../refdata";
import { useDebounced } from "../components/table";
import { AuditTab, BillsTab, CommitmentsTab, DisconnectionsTab, DocMenu, LedgerTab, LocationTab, MaterialsTab, MessagesTab, PaymentsTab, ReadingsTab, RecurringTab, SendModal } from "./AccountTabs";

const FIELDS: [string, string, string?][] = [
  ["name", "Name"], ["status", "Account status", "status"], ["meter_role", "Meter role", "role"], ["service", "Service", "service"],
  ["category", "Category", "category"], ["sub_category", "Sub-category"], ["scheme", "Scheme", "scheme"], ["zone", "Zone", "zone"], ["route", "Route", "route"],
  ["id_type", "ID type", "idtype"], ["id_no", "ID / passport / reg. no"], ["kra_pin", "KRA PIN"],
  ["meter_no", "Meter serial"], ["meter_status", "Meter status"], ["meter_size", "Meter size"], ["meter_dials", "Meter dials"],
  ["households", "Households"], ["persons_per_hh", "Persons per household"], ["assessed_m3", "Assessed m³ (sewer only)"], ["meter_rent", "Meter rent (KES)"],
  ["parent_acc", "Parent account"], ["legacy_acc", "Old account no"], ["mobile", "Mobile"], ["mobile2", "Mobile 2"], ["email", "Email"],
  ["plot_no", "Plot no"], ["landmark", "Landmark"], ["latitude", "Latitude"], ["longitude", "Longitude"],
  ["water_disconnected", "Water disconnected", "bool"], ["sewer_disconnected", "Sewer disconnected", "bool"],
];

const LOC_SRC: Record<string, string> = { ACCOUNT: "the account record", READING: "the latest field reading with GPS", LISTING: "the latest billing listing", UPLOAD: "the uploaded coordinates report" };

export default function Accounts() {
  const { acc } = useParams();
  return acc ? <AccountDetail acc={acc} /> : <AccountList />;
}

function AccountList() {
  const notify = useNotify();
  const nav = useNavigate();
  const st = useApi<any>("/cis/status");
  const opts = useApi<any>(st.data?.migrated ? "/cis/accounts/options" : null, [st.data?.migrated]);
  const [f, setF] = useState({ q: "", zone: "", route: "", status: "", role: "", gps: "" });
  const [peek, setPeek] = useState<any>(null);
  const df = useDebounced(f, 300);
  const list = useApi<any>(st.data?.migrated ? `/cis/accounts?${qs(df)}` : null, [JSON.stringify(df), st.data?.migrated]);
  const [busy, setBusy] = useState(false);
  const migrate = async () => {
    setBusy(true);
    try { const r = await post("/cis/migrate", {}); notify({ tone: "success", title: `${n0(r.accounts)} accounts set up`, text: `${n0(r.history)} months of history loaded` }); st.reload(); }
    catch (e: any) { notify({ tone: "error", title: "Not set up", text: e.message }); }
    setBusy(false);
  };
  return (
    <>
      <PageHeader title="Customer lookup" sub="Find an account to see its details, balance, history, requests and documents." actions={<UserBox />} />
      <ErrorBox error={st.error || list.error} />
      {st.data && !st.data.migrated ? (
        <div className="card"><p>Set up the account register from the billing listings already loaded: the latest details of each account and every month's readings as consumption history (used for the moving averages).</p>
          <button disabled={busy} onClick={migrate}>{busy ? "Setting up…" : "Set up accounts from the listings"}</button></div>
      ) : (
        <>
          <div className="toolbar">
            <label className="f">Search<input value={f.q} onChange={(e) => setF({ ...f, q: e.target.value })} placeholder="Account, name, meter, mobile, plot, landmark" /></label>
            <label className="f">Zone<select value={f.zone} onChange={(e) => setF({ ...f, zone: e.target.value, route: "" })}><option value="">All</option>{(opts.data?.zones ?? []).map((z: string) => <option key={z}>{z}</option>)}</select></label>
            <label className="f">Route<select value={f.route} onChange={(e) => setF({ ...f, route: e.target.value })}><option value="">All</option>{(opts.data?.routes ?? []).filter((r: any) => !f.zone || r.zone === f.zone).map((r: any) => <option key={r.zone + r.route} value={r.route}>{r.route}</option>)}</select></label>
            <label className="f">Status<select value={f.status} onChange={(e) => setF({ ...f, status: e.target.value })}><option value="">All</option>{(opts.data?.statuses ?? []).map((s: string) => <option key={s}>{s}</option>)}</select></label>
            <label className="f">Meter role<select value={f.role} onChange={(e) => setF({ ...f, role: e.target.value })}><option value="">All</option><option value="NORMAL">Customer meter</option><option value="CHECK">Check meter</option><option value="MASTER">Master meter</option></select></label>
            <label className="f">Location<select value={f.gps} onChange={(e) => setF({ ...f, gps: e.target.value })}><option value="">All</option><option value="YES">Has GPS position</option><option value="NO">No GPS position</option></select></label>
            <span className="spacer" />{list.data && <span className="muted">{n0(list.data.total)} accounts</span>}
          </div>
          <div className="card" style={{ padding: 0 }}><div className="tbl-wrap"><table>
            <thead><tr><th className="l">Account</th><th className="l">Name</th><th className="l">Status</th><th className="l">Service</th><th className="l">Category</th><th className="l">Zone / route</th><th className="l">Meter</th><th className="l">Mobile</th><th>Location</th></tr></thead>
            <tbody>{!list.data ? <tr><td colSpan={9}><Loading /></td></tr> : list.data.rows.map((r: any) => (
              <tr key={r.acc_no} className="clickable" onClick={() => nav(`/cis/accounts/${r.acc_no}`)}>
                <td className="l mono">{r.acc_no}</td><td className="l">{r.name}</td><td className="l">{r.status}{r.meter_role !== "NORMAL" && <span className="badge warn" style={{ marginLeft: 6 }}>{r.meter_role.toLowerCase()} meter</span>}</td>
                <td className="l small-note">{r.service?.replace(/_/g, " ").toLowerCase()}</td><td className="l small-note">{r.category}</td><td className="l">{r.zone} / {r.route}</td>
                <td className="l mono">{r.meter_no}</td><td className="l">{r.mobile}</td><td onClick={(e) => e.stopPropagation()}>{r.latitude
                  ? <button className={`ghost small ${r.loc_mismatch ? "t-warn" : ""}`} title={`Show where this meter is${r.loc_src !== "ACCOUNT" ? ` (from ${LOC_SRC[r.loc_src]})` : ""}`} onClick={() => setPeek(r)}><Icon name="target" size={14} /> Map</button>
                  : <span className="muted small-note" title="No GPS position yet">{r.plot_no || r.landmark ? "plot only" : "–"}</span>}</td></tr>))}</tbody>
          </table></div></div>
          {peek && <Modal title={<>{peek.name} <span className="mono small-note">{peek.acc_no}</span></>} onClose={() => setPeek(null)}>
            <MapBox lat={peek.latitude} lon={peek.longitude} height={300} />
            <p style={{ margin: "10px 0 4px" }}>{[peek.plot_no && `Plot ${peek.plot_no}`, peek.landmark, `${peek.zone} / ${peek.route}`, peek.meter_no && `meter ${peek.meter_no}`].filter(Boolean).join(" · ")}</p>
            <p className="small-note">Position from {LOC_SRC[peek.loc_src]}{peek.loc_period ? ` (${month(peek.loc_period)})` : ""}.
              {peek.loc_mismatch ? <b className="t-warn"> The coordinates report listed a different meter number for this account: confirm on site.</b> : ""}</p>
            <div className="modal-actions"><button className="ghost" onClick={() => setPeek(null)}>Close</button>
              <button onClick={() => nav(`/cis/accounts/${peek.acc_no}?tab=loc`)}>All positions on record</button></div>
          </Modal>}
        </>
      )}
    </>
  );
}

const TONE_OF_GROUP: Record<string, string> = { ACTIVE: "ok", PENDING: "warn", CHECK: "info", DISCONNECTED: "bad", DORMANT: "", CLOSED: "", OTHER: "" };

function AccountDetail({ acc }: { acc: string }) {
  const notify = useNotify();
  const { can } = useAuth();
  const d = useApi<any>(`/cis/accounts/${acc}/overview`, [acc]);
  const opts = useApi<any>("/cis/accounts/options");
  const sendOpts = useApi<any>(`/cis/accounts/${acc}/send/options`, [acc]);
  const [sp] = useSearchParams();
  const [tab, setTab] = useState(sp.get("tab") || "overview");
  const [edit, setEdit] = useState<any>(null);
  const [reason, setReason] = useState("");
  const [inv, setInv] = useState<string | null>(null);
  const [sending, setSending] = useState(false);
  const [addSvc, setAddSvc] = useState(false);
  const [msgKey, setMsgKey] = useState(0);
  const a = d.data?.account;
  const c = d.data?.counts ?? {};
  useEffect(() => { setEdit(null); setTab(sp.get("tab") || "overview"); }, [acc]);   // eslint-disable-line react-hooks/exhaustive-deps
  const save = async () => {
    const changes: any = {};
    for (const [k] of FIELDS) if (String(edit[k] ?? "") !== String(a[k] ?? "")) changes[k] = edit[k] === "" ? null : edit[k];
    if (!Object.keys(changes).length) { setEdit(null); return; }
    try { await patch(`/cis/accounts/${acc}`, { changes, reason }); notify({ tone: "success", title: `${Object.keys(changes).length} change(s) saved` }); setEdit(null); setReason(""); d.reload(); }
    catch (e: any) { notify({ tone: "error", title: "Not saved", text: e.message }); }
  };
  const ref = useRefData();   // schemes, zones, routes, statuses from Settings
  const srows: any[] = ref?.routes ?? [];
  const choices = (kind?: string) => kind === "scheme" ? [...new Set(srows.map((r) => r.scheme))] as string[]
    : kind === "zone" ? [...new Set(srows.filter((r) => !edit?.scheme || r.scheme === edit.scheme).map((r) => r.zone))] as string[]
    : kind === "route" ? srows.filter((r) => (!edit?.scheme || r.scheme === edit.scheme) && (!edit?.zone || r.zone === edit.zone)).map((r) => r.route)
    : kind === "idtype" ? ["NATIONAL_ID", "PASSPORT", "ALIEN_ID", "COMPANY_REG", "GOVERNMENT"] : kind === "status" ? opts.data?.statuses : kind === "service" ? opts.data?.services : kind === "category" ? opts.data?.categories : kind === "role" ? ["NORMAL", "CHECK", "MASTER"] : null;
  const grp = statusGroup(ref, a?.status);
  const svc = (ref?.services ?? []).find((x: any) => x.code === a?.service);
  const b = d.data?.balance;
  const hist: any[] = d.data?.history ?? [];
  const acts = hist.filter((h) => h.kind === "ACTUAL").slice(-6);
  const avg = acts.length ? acts.reduce((s, h) => s + Number(h.consumption || 0), 0) / acts.length : null;
  const TABS: [string, string][] = [["overview", "Overview"], ["rdg", `Readings`], ["bills", `Bills & invoices`], ["pay", `Payments`], ["ledger", "Ledger"],
    ["rec", `Recurring bills${c.recurring ? ` (${c.recurring})` : ""}`], ["mat", "Materials"], ["commit", `Commitments${c.commitments ? ` (${c.commitments})` : ""}`],
    ["disc", `Disconnections${c.disconnections ? ` (${c.disconnections})` : ""}`], ["req", `Complaints & requests${c.requests ? ` (${c.requests})` : ""}`],
    ["msg", `Messages${c.messages ? ` (${c.messages})` : ""}`], ["loc", "Location"], ["docs", `Documents${c.documents ? ` (${c.documents})` : ""}`],
    ...(can("audit", "view") ? [["audit", "Audit trail"] as [string, string]] : [])];
  return (
    <>
      <div className="crumb-back"><Link to="/cis/accounts">← All accounts</Link></div>
      <ErrorBox error={d.error} />
      {!a ? <div className="skeleton-hero" /> : (
        <>
          <div className="acc-hero">
            <div className="hero-main">
              <div className="avatar">{(a.name ?? "?").split(" ").slice(0, 2).map((w: string) => w[0]).join("")}</div>
              <div style={{ minWidth: 0 }}>
                <h1>{a.name}</h1>
                <div className="hero-sub"><span className="mono">{a.acc_no}</span>{a.legacy_acc && <span>old {a.legacy_acc}</span>}
                  <span className={`badge dot ${TONE_OF_GROUP[grp] ?? ""}`}>{a.status}</span>
                  <span className="badge">{lower(a.service)}</span><span className="badge">{a.category}</span>
                  {a.meter_role !== "NORMAL" && <span className="badge warn">{lower(a.meter_role)} meter</span>}</div>
                <div className="hero-facts">
                  <button className="linkish" title="Show where this customer is (map, directions)" onClick={() => setTab("loc")}><Icon name="target" size={13} /> {a.scheme ? `${a.scheme} · ` : ""}{a.zone} / {a.route}{a.plot_no ? ` · plot ${a.plot_no}` : ""}{a.landmark ? ` · ${a.landmark}` : ""}</button>
                  <span><Icon name="drop" size={13} /> meter {a.meter_no ?? "–"}</span>
                  {a.mobile && <a href={`tel:${a.mobile}`}><Icon name="message" size={13} /> {a.mobile}</a>}
                  {a.email && <a href={`mailto:${a.email}`}><Icon name="mail" size={13} /> {a.email}</a>}
                </div>
              </div>
            </div>
            <div className="hero-actions">
              <DocMenu acc={acc} periods={sendOpts.data?.periods ?? []} />
              {can("messaging", "add") && <button className="secondary" onClick={() => setSending(true)}><Icon name="send" size={15} /> Send</button>}
              {can("adjustments", "add") && <Link className="btn secondary" to={`/cis/adjustments?new=1&acc=${acc}`}><Icon name="receipt" size={15} /> Adjust</Link>}
              {can("customers", "add") && <button className="secondary" disabled={!d.data.add_service} title={d.data.add_service ? `Add ${d.data.add_service.toLowerCase()} to this account` : d.data.add_service_why}
                onClick={() => setAddSvc(true)}><Icon name="plus" size={15} /> {d.data.add_service ? `Add ${d.data.add_service.toLowerCase()}` : "Add service"}</button>}
              {can("cis_accounts", "edit") && !edit && <button onClick={() => setEdit({ ...a })}><Icon name="edit" size={15} /> Edit</button>}
            </div>
          </div>
          {(d.data.open_disconnection || d.data.plan || d.data.promise || c.open_requests > 0) && <div className="alert-strip">
            {d.data.open_disconnection && <button className="pill bad" onClick={() => setTab("disc")}>Disconnection {d.data.open_disconnection.order_no}: {lower(d.data.open_disconnection.status)}</button>}
            {d.data.plan && <button className="pill info" onClick={() => setTab("commit")}>Payment plan {d.data.plan.plan_no}: {kes(d.data.plan.installment)} a month ({lower(d.data.plan.status)})</button>}
            {d.data.promise && <button className="pill warn" onClick={() => setTab("commit")}>Promise to pay {kes(d.data.promise.amount)} by {d.data.promise.due_date}</button>}
            {c.open_requests > 0 && <button className="pill warn" onClick={() => setTab("req")}>{c.open_requests} open request(s) / complaint(s)</button>}
          </div>}
          <div className="grid g4" style={{ marginBottom: 14 }}>
            <Stat click onClick={() => setTab("ledger")} label="Balance" value={kes(b.balance)} tone={b.balance > 0 ? "warn" : "ok"} hint={`paid ${kes(b.paid)}${b.last_paid ? ` · last ${b.last_paid}` : ""}`} />
            <Stat click onClick={() => setTab("rdg")} label="Average use" value={avg != null ? `${n0(avg)} m³` : "–"} hint={`last reading ${n0(a.last_reading)}${a.last_reading_date ? ` on ${a.last_reading_date}` : ""}`} />
            <Stat click onClick={() => setTab("rec")} label="Billed monthly" value={[...(svc?.water !== false ? ["Water"] : ["Sewer (assessed)"]), ...d.data.recurring.map((r: any) => r.code === "SEWER" ? `sewer ${n0(r.percent)}%` : r.description.toLowerCase())].join(" + ")} hint="click to see where each charge came from" />
            <Stat label="Customer since" value={a.created_on ? month(a.created_on) : "–"} hint={a.opening_date ? `opening balance ${kes(a.opening_balance)} on ${a.opening_date}` : undefined} />
          </div>
          {edit && (
            <div className="card">
              <b>Edit account</b>
              <div className="form-grid" style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(200px, 1fr))", gap: 10, marginTop: 10 }}>
                {FIELDS.map(([k, label, kind]) => {
                  const ch = choices(kind);
                  return <label key={k} className="f">{label}{kind === "bool" ? <select value={String(!!edit[k])} onChange={(e) => setEdit({ ...edit, [k]: e.target.value === "true" })}><option value="false">No</option><option value="true">Yes</option></select>
                    : ch ? <select value={edit[k] ?? ""} onChange={(e) => setEdit({ ...edit, [k]: e.target.value })}><option value="">–</option>{ch.map((c: string) => <option key={c}>{c}</option>)}</select>
                      : <input value={edit[k] ?? ""} onChange={(e) => setEdit({ ...edit, [k]: e.target.value })} />}</label>;
                })}
              </div>
              {edit.meter_role === "CHECK" && a.meter_role !== "CHECK" && <div className="callout info" style={{ marginTop: 10 }}>A check meter is read for water-balance purposes but never billed, and its volume is left out of the billed-volume reports.</div>}
              <div style={{ display: "flex", gap: 8, alignItems: "end", marginTop: 12 }}>
                <label className="f" style={{ flex: 1 }}>Reason for the change (kept with the change)<input value={reason} onChange={(e) => setReason(e.target.value)} placeholder="e.g. meter replaced; customer request form 123" /></label>
                <button className="secondary" onClick={() => setEdit(null)}>Cancel</button><button disabled={!reason.trim()} onClick={save}>Save changes</button>
              </div>
            </div>
          )}
          <div className="tabs-scroll"><Tabs value={tab} onChange={setTab} tabs={TABS} /></div>
          <div className="tab-body" key={tab}>
            {tab === "overview" && <div className="grid" style={{ gridTemplateColumns: "minmax(0,2fr) minmax(0,1fr)", gap: 14 }}>
              <div className="card"><b>Consumption</b><ConsumptionChart history={hist} rules={d.data.rules} height={260} />
                <p className="small-note">Bars: monthly consumption (grey = estimated). Line: moving average of the last {d.data.rules.window} actual readings; shaded: the range a new reading is accepted in without review.</p></div>
              <div className="card"><b>Account details</b>
                <dl className="kv-list">{[["ID", a.id_no ? `${a.id_no}${a.id_type ? ` (${lower(a.id_type)})` : ""}` : null], ["KRA PIN", a.kra_pin], ["Households", a.households], ["Meter size", a.meter_size],
                  ["Meter installed", a.meter_installed_on], ["Landmark", a.landmark], ["Mobile 2", a.mobile2], ["Parent account", a.parent_acc], ["Source", lower(a.source)], ["Updated", a.updated_at ? `${a.updated_by ?? ""} · ${dateTime(a.updated_at)}` : null]]
                  .filter(([, v]) => v != null && v !== "").map(([k, v]: any) => <div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}</dl></div>
            </div>}
            {tab === "rdg" && <ReadingsTab acc={acc} />}
            {tab === "bills" && <BillsTab acc={acc} onInvoice={setInv} />}
            {tab === "mat" && <MaterialsTab acc={acc} onInvoice={setInv} />}
            {tab === "pay" && <PaymentsTab acc={acc} />}
            {tab === "ledger" && <LedgerTab acc={acc} />}
            {tab === "rec" && <RecurringTab acc={acc} onChanged={d.reload} />}
            {tab === "commit" && <CommitmentsTab acc={acc} />}
            {tab === "disc" && <DisconnectionsTab acc={acc} />}
            {tab === "req" && <><AccountTickets acc={a.acc_no} /><AccountRequests acc={a.acc_no} /></>}
            {tab === "msg" && <MessagesTab acc={acc} reloadKey={msgKey} />}
            {tab === "loc" && <LocationTab acc={acc} />}
            {tab === "docs" && <AccountDocs acc={a.acc_no} />}
            {tab === "audit" && <AuditTab acc={acc} />}
          </div>
        </>
      )}
      {inv && <InvoiceView no={inv} onClose={() => setInv(null)} onChanged={() => d.reload()} />}
      {sending && <SendModal acc={acc} onClose={() => setSending(false)} onSent={() => setMsgKey((k) => k + 1)} />}
      {addSvc && <NewRequest acc={acc} kind="ADD_SERVICE" onClose={() => setAddSvc(false)} onDone={(r) => { setAddSvc(false); notify({ tone: "success", title: `${r}: add-service request raised`, text: "Once carried out on the ground, the sewer charge appears under Recurring bills." }); d.reload(); }} />}
    </>
  );
}

const lower = (s?: string | null) => (s ?? "").replace(/_/g, " ").toLowerCase();

function AccountRequests({ acc }: { acc: string }) {
  const { can } = useAuth();
  const d = useApi<any>(`/cis/requests?${qs({ acc_no: acc, status: "ALL" })}`, [acc]);
  const [open, setOpen] = useState<string | null>(null);
  const [nw, setNw] = useState(false);
  return (
    <div className="card" style={{ padding: 0 }}>
      <div className="drill-bar"><b>Account service requests (and complaints before v4.0)</b><span className="spacer" />{can("customers", "add") && <button className="small" onClick={() => setNw(true)}>New request</button>}</div>
      <table><tbody>{(d.data?.rows ?? []).map((r: any) => <tr key={r.id} className="clickable" onClick={() => setOpen(r.ref)}><td className="l mono">{r.ref}</td><td className="l">{d.data.kinds[r.kind]}{r.category ? ` · ${r.category.toLowerCase().replace(/_/g, " ")}` : ""}</td>
        <td className="l small-note">{dateTime(r.created_at)} · {r.channel.toLowerCase()}</td><td className="l"><span className="badge">{r.status.toLowerCase().replace("_", " ")}</span></td></tr>)}</tbody></table>
      {!d.data?.rows?.length && <p className="muted" style={{ padding: 12 }}>None.</p>}
      {open && <RequestView refNo={open} onClose={() => setOpen(null)} onChanged={d.reload} />}
      {nw && <NewRequest acc={acc} onClose={() => setNw(false)} onDone={(ref) => { setNw(false); d.reload(); setOpen(ref); }} />}
    </div>
  );
}

function AccountDocs({ acc }: { acc: string }) {
  return <div className="card"><RecordDocuments kind="ACCOUNT" refNo={acc} defaultType="ID" title="Documents on file" /></div>;
}

/** before v4.20 (kept for reference: the documents now live in the library) */
export function AccountDocsOld({ acc }: { acc: string }) {
  const notify = useNotify();
  const { can } = useAuth();
  const d = useApi<any[]>(`/cis/documents?${qs({ owner_type: "ACCOUNT", owner_ref: acc })}`, [acc]);
  const s = useApi<any>("/cis/requests/settings");
  const [docs, setDocs] = useState<Att[]>([]);
  const up = async () => { try { await post("/cis/documents", { owner_type: "ACCOUNT", owner_ref: acc, files: docs }); setDocs([]); d.reload(); notify({ tone: "success", title: "Uploaded" }); } catch (e: any) { notify({ tone: "error", title: "Not uploaded", text: e.message }); } };
  return (
    <div className="card">
      <ul className="trail">{(d.data ?? []).map((x) => <li key={x.id}><a href={`/api/cis/documents/${x.id}`} target="_blank" rel="noreferrer">{s.data?.document_kinds?.[x.kind] ?? x.kind}</a> · {x.filename} · {x.uploaded_by} · {dateTime(x.at)}</li>)}
        {!d.data?.length && <li className="muted">No documents on file.</li>}</ul>
      {can("cis_accounts", "edit") && s.data && <><DocPicker kinds={s.data.document_kinds} value={docs} onChange={setDocs} />{docs.length > 0 && <button onClick={up}>Upload</button>}</>}
    </div>
  );
}
