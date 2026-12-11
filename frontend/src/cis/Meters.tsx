import { useState } from "react";
import { Link } from "react-router-dom";
import { get, post, put, qs } from "../api";
import { useAuth } from "../auth";
import { ErrorBox, Loading, PageHeader, Tabs, useApi } from "../components/ui";
import { dateTime, n0 } from "../format";
import { Icon } from "../icons";
import { useNotify } from "../notify";
import { MapBox, Modal, Photo, PhotoInput, Status, UserBox, position } from "./common";

const FLOW: [string, string][] = [["REQUESTED", "Requisition"], ["APPROVED", "Approved"], ["ISSUED", "Meter issued"], ["ASSIGNED", "With technician"], ["INSTALLED", "Installed"]];

export default function Meters() {
  const [tab, setTab] = useState("jobs");
  const [status, setStatus] = useState("OPEN");
  const [q, setQ] = useState("");
  const jobs = useApi<any>(`/cis/meters/jobs?${qs({ status, q })}`, [status, q]);
  const [open, setOpen] = useState<number | null>(null);
  const [req, setReq] = useState(false);
  const { can } = useAuth();
  const c = jobs.data?.counts ?? {};
  return (
    <>
      <PageHeader title="Meters & store"
        sub="Requisition, approval, store issue, installation and meter serial swaps."
        actions={<><UserBox />{can("meters", "add") && <button onClick={() => setReq(true)}><Icon name="plus" size={15} /> New requisition</button>}</>} />
      <Tabs value={tab} onChange={setTab} tabs={[["jobs", "Jobs"], ["store", "Store requisitions"], ["mat", "Materials & fittings"], ["stock", "Meter stock"]]} />
      {tab === "jobs" && <>
        <div className="pipeline">
          <button className={status === "OPEN" ? "on" : ""} onClick={() => setStatus("OPEN")}>All open<b>{n0(FLOW.slice(0, 4).reduce((s, [k]) => s + (c[k] ?? 0), 0))}</b></button>
          {FLOW.map(([k, l], i) => <span key={k} style={{ display: "contents" }}>{i > 0 && <span className="arrow">→</span>}
            <button className={status === k ? "on" : ""} onClick={() => setStatus(k)}>{l}<b>{n0(c[k] ?? 0)}</b></button></span>)}
          <button className={status === "" ? "on" : ""} onClick={() => setStatus("")} style={{ marginLeft: "auto" }}>Everything<b>{n0(Object.values(c).reduce((s: number, v: any) => s + v, 0))}</b></button>
        </div>
        <div className="toolbar"><label className="f">Search<input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Job, account, name, meter" /></label></div>
        <ErrorBox error={jobs.error} />
        <div className="card" style={{ padding: 0 }}><div className="tbl-wrap"><table>
          <thead><tr><th className="l">Job</th><th className="l">Kind</th><th className="l">Account</th><th className="l">Zone / route</th><th className="l">Reason</th><th className="l">Old → new meter</th><th className="l">Technician</th><th className="l">Status</th><th className="l">Requested</th></tr></thead>
          <tbody>{!jobs.data ? <tr><td colSpan={9}><Loading /></td></tr> : !jobs.data.rows.length ? <tr><td colSpan={9} className="muted">No jobs.</td></tr> : jobs.data.rows.map((j: any) => (
            <tr key={j.id} className="clickable" onClick={() => setOpen(j.id)}>
              <td className="l mono">{j.job_no}</td><td className="l small-note">{j.kind.replace("_", " ").toLowerCase()}</td>
              <td className="l">{j.acc_no ?? "–"}<div className="small-note">{j.name}</div></td><td className="l">{j.zone} / {j.route}</td>
              <td className="l small-note" style={{ maxWidth: 240 }}>{j.reason}</td><td className="l mono">{j.old_meter_no ?? "–"} → {j.new_meter_no ?? "…"}</td>
              <td className="l">{j.technician ?? "–"}{j.scheduled_for ? <div className="small-note">{j.scheduled_for}</div> : null}</td>
              <td className="l"><Status s={j.status} /></td><td className="l small-note">{dateTime(j.requested_at)}<br />{j.requested_by}</td></tr>))}</tbody>
        </table></div></div>
      </>}
      {tab === "stock" && <Stock />}
      {tab === "store" && <StoreRequisitions />}
      {tab === "mat" && <MaterialsTab />}
      {open !== null && <JobView id={open} onClose={() => setOpen(null)} onChanged={() => jobs.reload()} />}
      {req && <Requisition onClose={() => setReq(false)} onDone={() => { setReq(false); jobs.reload(); }} />}
    </>
  );
}

function Requisition({ onClose, onDone }: { onClose: () => void; onDone: () => void }) {
  const notify = useNotify();
  const svc = useApi<any[]>("/cis/services");
  const [f, setF] = useState<any>({ acc_no: "", reason: "", priority: "NORMAL", service_request_id: null });
  const [acc, setAcc] = useState<any>(null);
  const look = async (a: string) => { try { setAcc((await get(`/cis/accounts/${a}`)).account); } catch { setAcc(null); } };
  const save = async () => {
    try { const r = await post("/cis/meters/jobs", f); notify({ tone: "success", title: `${r.job_no} raised`, text: "Another person must approve it." }); onDone(); }
    catch (e: any) { notify({ tone: "error", title: "Not raised", text: e.message }); }
  };
  const replace = (svc.data ?? []).filter((s) => s.status === "REPLACE" || s.status === "QUEUED" || s.status === "ASSIGNED");
  return (
    <Modal title="Meter replacement requisition" onClose={onClose}>
      {replace.length > 0 && <><div className="small-note">From the servicing queue (meters found unrepairable first):</div>
        <div className="chips" style={{ margin: "6px 0 12px" }}>{replace.sort((a, b) => (a.status === "REPLACE" ? -1 : 1) - (b.status === "REPLACE" ? -1 : 1)).slice(0, 12).map((s) => (
          <button key={s.id} className={`chip ${f.service_request_id === s.id ? "on" : ""}`} onClick={() => { setF({ ...f, acc_no: s.acc_no, service_request_id: s.id, reason: `${s.reason.replace(/_/g, " ").toLowerCase()}${s.outcome ? ": " + s.outcome : ""}` }); look(s.acc_no); }}>
            {s.acc_no} · {s.reason.replace(/_/g, " ").toLowerCase()}{s.status === "REPLACE" ? " · unrepairable" : ""}</button>))}</div></>}
      <div className="form-grid" style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
        <label className="f">Account<input value={f.acc_no} onChange={(e) => setF({ ...f, acc_no: e.target.value })} onBlur={(e) => look(e.target.value)} /></label>
        <label className="f">Priority<select value={f.priority} onChange={(e) => setF({ ...f, priority: e.target.value })}><option>NORMAL</option><option>HIGH</option><option>URGENT</option></select></label>
        <label className="f" style={{ gridColumn: "1 / -1" }}>Reason<input value={f.reason} onChange={(e) => setF({ ...f, reason: e.target.value })} placeholder="e.g. meter stuck and cannot be repaired; glass broken; stolen" /></label>
      </div>
      {acc && <p className="small-note">{acc.name} · meter {acc.meter_no ?? "–"} · {acc.zone} / {acc.route} · last reading {n0(acc.last_reading)}</p>}
      <div style={{ display: "flex", gap: 8, justifyContent: "flex-end" }}><button className="secondary" onClick={onClose}>Cancel</button><button disabled={!f.acc_no || !f.reason} onClick={save}>Raise requisition</button></div>
    </Modal>
  );
}

function JobView({ id, onClose, onChanged }: { id: number; onClose: () => void; onChanged: () => void }) {
  const notify = useNotify();
  const { can } = useAuth();
  const d = useApi<any>(`/cis/meters/jobs/${id}`, [id]);
  const stock = useApi<any>("/cis/meters/stock?status=IN_STORE");
  const techs = useApi<any[]>("/cis/meters/technicians");
  const [f, setF] = useState<any>({ serial: "", technician: "", scheduled_for: "", note: "" });
  const [inst, setInst] = useState<any>(null);
  const j = d.data?.job;
  const act = async (fn: () => Promise<any>, msg: string) => {
    try { await fn(); notify({ tone: "success", title: msg }); d.reload(); onChanged(); } catch (e: any) { notify({ tone: "error", title: "Not done", text: e.message }); }
  };
  const startInstall = async () => {
    const p = await position();
    setInst({ initial_reading: "", old_final_reading: "", old_unreadable: false, photo_install: null, photo_marking: null, photo_old: null,
      latitude: p?.coords.latitude ?? d.data?.account?.latitude ?? "", longitude: p?.coords.longitude ?? d.data?.account?.longitude ?? "", gps_accuracy: p?.coords.accuracy ?? null, note: "" });
  };
  return (
    <Modal wide title={j ? <>{j.job_no} · {j.kind.replace("_", " ").toLowerCase()} <Status s={j.status} /></> : "Job"} onClose={onClose}>
      <ErrorBox error={d.error} />
      {!j ? <Loading /> : (
        <div className="grid" style={{ gridTemplateColumns: "minmax(0,1.3fr) minmax(0,1fr)", gap: 16 }}>
          <div>
            <table><tbody>{[
              ["Account", d.data.account ? <Link to={`/cis/accounts/${j.acc_no}`}>{j.acc_no} · {d.data.account.name}</Link> : j.acc_no ?? "–"],
              ["Location", d.data.account ? `${d.data.account.zone} / ${d.data.account.route} · ${d.data.account.plot_no ?? ""} ${d.data.account.landmark ?? ""}` : d.data.application ? `${d.data.application.zone} · ${d.data.application.plot_no ?? ""}` : ""],
              ["Reason", j.reason], ["Old meter", j.old_meter_no ? `${j.old_meter_no} (last billed reading ${n0(j.old_last_reading)})` : "–"],
              ["New meter", j.new_meter_no ?? "not issued yet"], ["Technician", j.technician ? `${j.technician}${j.scheduled_for ? " · " + j.scheduled_for : ""}` : "–"],
              ...(j.status === "INSTALLED" ? [["Old final reading", j.old_final_reading ?? "could not be read"], ["New starting reading", j.initial_reading], ["GPS", `${j.latitude}, ${j.longitude} (±${n0(j.gps_accuracy)} m)`]] : []),
            ].map(([k, v]: any) => <tr key={k}><td className="l muted" style={{ width: 150 }}>{k}</td><td className="l">{v}</td></tr>)}</tbody></table>

            {j.status === "REQUESTED" && can("meters", "approve") && <div className="card" style={{ margin: "12px 0 0" }}><b>Approval</b>
              <label className="f" style={{ marginTop: 8 }}>Note<input value={f.note} onChange={(e) => setF({ ...f, note: e.target.value })} /></label>
              <div style={{ display: "flex", gap: 8, marginTop: 8 }}><button onClick={() => act(() => post(`/cis/meters/jobs/${id}/approve`, { note: f.note }), "Approved")}>Approve</button>
                <button className="secondary" onClick={() => act(() => post(`/cis/meters/jobs/${id}/reject`, { note: f.note }), "Rejected")}>Reject</button></div></div>}
            {j.status === "APPROVED" && j.kind === "NEW_CONNECTION" && <div className="callout info" style={{ marginTop: 10 }}>The meter and materials for this connection are issued from the store requisition (Store requisitions tab).</div>}
            {j.status === "APPROVED" && j.kind !== "NEW_CONNECTION" && can("meters", "edit") && <div className="card" style={{ margin: "12px 0 0" }}><b>Issue a meter from the store</b>
              <div style={{ display: "flex", gap: 8, marginTop: 8, alignItems: "end" }}>
                <label className="f" style={{ flex: 1 }}>Meter serial<input list="instore" value={f.serial} onChange={(e) => setF({ ...f, serial: e.target.value.toUpperCase() })} /></label>
                <datalist id="instore">{(stock.data?.rows ?? []).map((m: any) => <option key={m.serial} value={m.serial}>{m.size} {m.make}</option>)}</datalist>
                <label className="f">To technician (optional)<select value={f.technician} onChange={(e) => setF({ ...f, technician: e.target.value })}><option value="">–</option>{(techs.data ?? []).map((t) => <option key={t.username} value={t.username}>{t.full_name}</option>)}</select></label>
                <button disabled={!f.serial} onClick={() => act(() => put(`/cis/meters/jobs/${id}/issue`, f), "Meter issued")}>Issue</button></div>
              <div className="small-note">{n0(stock.data?.rows?.length ?? 0)} meter(s) in store.</div></div>}
            {(j.status === "ISSUED" || j.status === "ASSIGNED") && can("meters", "edit") && <div className="card" style={{ margin: "12px 0 0" }}><b>{j.status === "ASSIGNED" ? "Re-assign" : "Assign the installation"}</b>
              <div style={{ display: "flex", gap: 8, marginTop: 8, alignItems: "end" }}>
                <label className="f" style={{ flex: 1 }}>Technician<select value={f.technician} onChange={(e) => setF({ ...f, technician: e.target.value })}><option value="">Choose…</option>{(techs.data ?? []).map((t) => <option key={t.username} value={t.username}>{t.full_name} ({t.profile})</option>)}</select></label>
                <label className="f">Date<input type="date" value={f.scheduled_for} onChange={(e) => setF({ ...f, scheduled_for: e.target.value })} /></label>
                <button disabled={!f.technician} onClick={() => act(() => put(`/cis/meters/jobs/${id}/assign`, f), "Assigned")}>Assign</button></div>
              {j.status === "ASSIGNED" && !inst && <button className="ghost small" style={{ marginTop: 8 }} onClick={startInstall}>Record the installation from the office…</button>}</div>}
            {inst && <div className="card" style={{ margin: "12px 0 0" }}><b>Installation of {j.new_meter_no}</b>
              <div className="form-grid" style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10, marginTop: 8 }}>
                {j.kind === "REPLACEMENT" && <label className="f">Old meter final reading<input type="number" value={inst.old_final_reading} disabled={inst.old_unreadable} onChange={(e) => setInst({ ...inst, old_final_reading: e.target.value })} /></label>}
                {j.kind === "REPLACEMENT" && <label className="check"><input type="checkbox" checked={inst.old_unreadable} onChange={(e) => setInst({ ...inst, old_unreadable: e.target.checked, old_final_reading: "" })} /> old meter could not be read</label>}
                <label className="f">New meter starting reading<input type="number" value={inst.initial_reading} onChange={(e) => setInst({ ...inst, initial_reading: e.target.value })} /></label>
                <label className="f">GPS latitude, longitude<input value={`${inst.latitude}${inst.longitude !== "" ? ", " + inst.longitude : ""}`} onChange={(e) => { const [a, b] = e.target.value.split(",").map((x) => x.trim()); setInst({ ...inst, latitude: a, longitude: b ?? "" }); }} /></label>
                <PhotoInput label="Photo 1: meter installed on the ground" value={inst.photo_install} onChange={(v) => setInst({ ...inst, photo_install: v })} />
                <PhotoInput label="Photo 2: account number marked at the premises" value={inst.photo_marking} onChange={(v) => setInst({ ...inst, photo_marking: v })} />
                {j.kind === "REPLACEMENT" && <PhotoInput label="Old meter (optional)" value={inst.photo_old} onChange={(v) => setInst({ ...inst, photo_old: v })} />}
                <label className="f">Note<input value={inst.note} onChange={(e) => setInst({ ...inst, note: e.target.value })} /></label>
              </div>
              <div style={{ display: "flex", gap: 8, marginTop: 10 }}><button onClick={() => act(() => put(`/cis/meters/jobs/${id}/install`, { ...inst, serial: j.new_meter_no }), "Installation recorded — account updated")}>Save installation</button>
                <button className="secondary" onClick={() => setInst(null)}>Cancel</button></div></div>}
            {["ISSUED", "ASSIGNED", "INSTALLED"].includes(j.status) && can("meters", "approve") && j.new_meter_no && <button className="ghost small" style={{ marginTop: 10 }}
              onClick={() => { const sn = window.prompt(`Correct meter serial (now ${j.new_meter_no}). The wrong serial goes back to the store.`); if (!sn) return; const why = window.prompt("Reason for the swap"); if (why) act(() => post(`/cis/meters/jobs/${id}/swap/approve`, { serial: sn, reason: why }), "Serial swapped"); }}>Swap meter serial</button>}
            {["REQUESTED", "APPROVED", "ISSUED", "ASSIGNED"].includes(j.status) && can("meters", "edit") && <button className="ghost small" style={{ marginTop: 10 }}
              onClick={() => { const r = window.prompt("Why cancel this job?"); if (r) act(() => put(`/cis/meters/jobs/${id}/cancel`, { reason: r }), "Cancelled"); }}>Cancel job</button>}
          </div>
          <div>
            {j.status === "INSTALLED" ? <><Photo src={j.photo_install} label="Installed on the ground" /><Photo src={j.photo_marking} label="Account marked at the premises" />{j.photo_old && <Photo src={j.photo_old} label="Old meter" />}
              <MapBox lat={j.latitude} lon={j.longitude} height={200} /></> : <MapBox lat={d.data.account?.latitude ?? d.data.application?.latitude} lon={d.data.account?.longitude ?? d.data.application?.longitude} height={200} />}
            <h3 style={{ marginBottom: 4 }}>Trail</h3>
            <ul className="trail">{d.data.trail.map((t: any) => <li key={t.id}><b>{t.action.toLowerCase()}</b> by {t.by_user} · {dateTime(t.at)}{t.detail?.note ? ` — ${t.detail.note}` : ""}{t.detail?.serial ? ` — ${t.detail.serial}` : ""}{t.detail?.technician ? ` → ${t.detail.technician}` : ""}</li>)}</ul>
          </div>
        </div>
      )}
    </Modal>
  );
}

function Stock() {
  const notify = useNotify();
  const { can } = useAuth();
  const [status, setStatus] = useState("");
  const [q, setQ] = useState("");
  const s = useApi<any>(`/cis/meters/stock?${qs({ status, q })}`, [status, q]);
  const [rec, setRec] = useState<any>(null);
  const totals: Record<string, number> = {};
  (s.data?.counts ?? []).forEach((c: any) => { totals[c.status] = (totals[c.status] ?? 0) + c.n; });
  const save = async () => {
    try { const r = await post("/cis/meters/stock", rec); notify({ tone: "success", title: `${r.received} meter(s) received`, text: r.duplicates ? `${r.duplicates} already registered` : undefined }); setRec(null); s.reload(); }
    catch (e: any) { notify({ tone: "error", title: "Not received", text: e.message }); }
  };
  return (
    <>
      <div className="pipeline">{["IN_STORE", "ISSUED", "INSTALLED", "FAULTY", "RETIRED"].map((k) => <button key={k} className={status === k ? "on" : ""} onClick={() => setStatus(status === k ? "" : k)}>{k.replace("_", " ").toLowerCase()}<b>{n0(totals[k] ?? 0)}</b></button>)}</div>
      <div className="toolbar"><label className="f">Search<input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Serial, account, batch" /></label><span className="spacer" />
        {can("meters", "add") && <button onClick={() => setRec({ serials: "", from: "", to: "", size: '1/2"', make: "", model: "", dials: 6, batch: "" })}><Icon name="plus" size={15} /> Receive meters</button>}</div>
      <div className="card" style={{ padding: 0 }}><div className="tbl-wrap"><table>
        <thead><tr><th className="l">Serial</th><th className="l">Size</th><th className="l">Make / model</th><th className="l">Batch</th><th className="l">Status</th><th className="l">Account</th><th className="l">Note</th><th></th></tr></thead>
        <tbody>{(s.data?.rows ?? []).map((m: any) => <tr key={m.serial}><td className="l mono">{m.serial}</td><td className="l">{m.size}</td><td className="l">{m.make} {m.model}</td><td className="l">{m.batch}</td>
          <td className="l"><span className="badge">{m.status.replace("_", " ").toLowerCase()}</span></td><td className="l">{m.acc_no ?? ""}</td><td className="l small-note">{m.note}</td>
          <td>{can("meters", "edit") && m.status === "IN_STORE" && <button className="ghost small" onClick={async () => { const n = window.prompt("What is wrong with this meter?"); if (n) { await put(`/cis/meters/stock/${m.serial}`, { status: "FAULTY", note: n }); s.reload(); } }}>Faulty</button>}</td></tr>)}</tbody>
      </table></div></div>
      {rec && <Modal title="Receive meters into the store" onClose={() => setRec(null)}>
        <div className="form-grid" style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
          <label className="f">First serial of a range<input value={rec.from} onChange={(e) => setRec({ ...rec, from: e.target.value.toUpperCase() })} placeholder="NW26-0001" /></label>
          <label className="f">Last serial<input value={rec.to} onChange={(e) => setRec({ ...rec, to: e.target.value.toUpperCase() })} placeholder="NW26-0200" /></label>
          <label className="f" style={{ gridColumn: "1 / -1" }}>…or serials one per line<textarea rows={4} value={rec.serials} onChange={(e) => setRec({ ...rec, serials: e.target.value })} /></label>
          <label className="f">Size<input value={rec.size} onChange={(e) => setRec({ ...rec, size: e.target.value })} /></label>
          <label className="f">Dials<input type="number" value={rec.dials} onChange={(e) => setRec({ ...rec, dials: Number(e.target.value) })} /></label>
          <label className="f">Make<input value={rec.make} onChange={(e) => setRec({ ...rec, make: e.target.value })} /></label>
          <label className="f">Model<input value={rec.model} onChange={(e) => setRec({ ...rec, model: e.target.value })} /></label>
          <label className="f">Batch / delivery note<input value={rec.batch} onChange={(e) => setRec({ ...rec, batch: e.target.value })} /></label>
        </div>
        <div style={{ display: "flex", gap: 8, justifyContent: "flex-end", marginTop: 10 }}><button className="secondary" onClick={() => setRec(null)}>Cancel</button><button onClick={save}>Receive</button></div>
      </Modal>}
    </>
  );
}


function StoreRequisitions() {
  const notify = useNotify();
  const { can } = useAuth();
  const [status, setStatus] = useState("RAISED");
  const d = useApi<any[]>(`/cis/meters/requisitions?${qs({ status })}`, [status]);
  const techs = useApi<any[]>("/cis/meters/technicians");
  const stock = useApi<any>("/cis/meters/stock?status=IN_STORE");
  const [open, setOpen] = useState<number | null>(null);
  const det = useApi<any>(open ? `/cis/meters/requisitions/${open}` : null, [open]);
  const [f, setF] = useState<any>({ serial: "", technician: "" });
  const issue = async () => {
    try { await put(`/cis/meters/requisitions/${open}/issue`, f); notify({ tone: "success", title: "Issued", text: f.technician ? `Job assigned to ${f.technician}` : undefined }); setOpen(null); d.reload(); }
    catch (e: any) { notify({ tone: "error", title: "Not issued", text: e.message }); }
  };
  return (
    <>
      <p className="small-note">Raised automatically when a new connection is paid (meter + the surveyed materials). Issuing takes the materials out of stock, puts the meter serial on the job and hands it to the plumber.</p>
      <div className="pipeline">{[["RAISED", "To issue"], ["ISSUED", "Issued"], ["", "All"]].map(([k, l]) => <button key={k} className={status === k ? "on" : ""} onClick={() => setStatus(k)}>{l}</button>)}</div>
      <div className="card" style={{ padding: 0 }}><table>
        <thead><tr><th className="l">Requisition</th><th className="l">For</th><th className="l">Job</th><th>Lines</th><th className="l">Raised</th><th className="l">Status</th></tr></thead>
        <tbody>{(d.data ?? []).map((r) => <tr key={r.id} className="clickable" onClick={() => { setOpen(r.id); setF({ serial: "", technician: "" }); }}><td className="l mono">{r.req_no}</td>
          <td className="l">{r.acc_no} {r.name}<div className="small-note">{r.app_no ?? ""} · {r.zone} / {r.route}</div></td><td className="l">{r.job_no} · {(r.job_status ?? "").toLowerCase()}</td><td>{r.lines}</td>
          <td className="l small-note">{dateTime(r.raised_at)}</td><td className="l"><span className="badge">{r.status.toLowerCase()}</span>{r.issued_to ? <div className="small-note">to {r.issued_to}</div> : null}</td></tr>)}</tbody>
      </table></div>
      {open && <Modal title={det.data ? `${det.data.requisition.req_no}` : "Requisition"} onClose={() => setOpen(null)}>
        {!det.data ? <Loading /> : <>
          <table><thead><tr><th className="l">Item</th><th>Qty</th><th>In stock</th><th>Issued</th></tr></thead>
            <tbody>{det.data.lines.map((l: any) => <tr key={l.line}><td className="l">{l.description ?? l.item}{l.serial ? ` · ${l.serial}` : ""}</td><td>{n0(l.qty)} {l.unit}</td>
              <td style={{ color: l.item !== "METER" && Number(l.stock_qty) < Number(l.qty) ? "var(--bad)" : undefined }}>{l.item === "METER" ? n0(stock.data?.rows?.length) : n0(l.stock_qty)}</td><td>{n0(l.issued_qty)}</td></tr>)}</tbody></table>
          {det.data.requisition.status === "RAISED" && can("meters", "edit") && <div style={{ display: "flex", gap: 8, alignItems: "end", marginTop: 10, flexWrap: "wrap" }}>
            <label className="f">Meter serial<input list="instore2" value={f.serial} onChange={(e) => setF({ ...f, serial: e.target.value.toUpperCase() })} /></label>
            <datalist id="instore2">{(stock.data?.rows ?? []).map((m: any) => <option key={m.serial} value={m.serial}>{m.size} {m.make}</option>)}</datalist>
            <label className="f">Plumber<select value={f.technician} onChange={(e) => setF({ ...f, technician: e.target.value })}><option value="">–</option>{(techs.data ?? []).map((t) => <option key={t.username} value={t.username}>{t.full_name}</option>)}</select></label>
            <button disabled={!f.serial} onClick={issue}>Issue meter and materials</button></div>}
        </>}
      </Modal>}
    </>
  );
}

function MaterialsTab() {
  const notify = useNotify();
  const { can } = useAuth();
  const d = useApi<any[]>("/cis/meters/materials");
  const [f, setF] = useState<any>(null);
  const [rcv, setRcv] = useState<any>(null);
  const save = async () => { try { await post("/cis/meters/materials", f); notify({ tone: "success", title: "Saved" }); setF(null); d.reload(); } catch (e: any) { notify({ tone: "error", title: "Not saved", text: e.message }); } };
  const receive = async () => { try { await post("/cis/meters/materials/receive", { ref: rcv.ref, lines: Object.entries(rcv.q).filter(([, v]) => Number(v) > 0).map(([code, qty]) => ({ code, qty: Number(qty) })) }); notify({ tone: "success", title: "Stock received" }); setRcv(null); d.reload(); } catch (e: any) { notify({ tone: "error", title: "Not received", text: e.message }); } };
  return (
    <>
      <div className="toolbar"><span className="spacer" />
        {can("meters", "add") && <><button className="secondary" onClick={() => setRcv({ ref: "", q: {} })}>Receive stock</button><button onClick={() => setF({ code: "", name: "", unit: "pc", unit_price: 0, reorder_level: 0, active: true })}><Icon name="plus" size={15} /> New item</button></>}</div>
      <p className="small-note">Prices are used in connection quotations (bill of quantities). The starting list and prices are examples: set your own.</p>
      <div className="card" style={{ padding: 0 }}><div className="tbl-wrap"><table>
        <thead><tr><th className="l">Code</th><th className="l">Item</th><th className="l">Unit</th><th>Price</th><th>In stock</th><th>Re-order at</th><th></th></tr></thead>
        <tbody>{(d.data ?? []).map((m) => <tr key={m.code} style={{ opacity: m.active ? 1 : 0.5 }}><td className="l mono">{m.code}</td><td className="l">{m.name}</td><td className="l">{m.unit}</td><td>{n0(m.unit_price)}</td>
          <td style={{ color: Number(m.stock_qty) <= Number(m.reorder_level) ? "var(--bad)" : undefined }}>{n0(m.stock_qty)}</td><td>{n0(m.reorder_level)}</td>
          <td>{can("meters", "add") && <button className="ghost small" onClick={() => setF({ ...m })}>Edit</button>}</td></tr>)}</tbody>
      </table></div></div>
      {f && <Modal title={f.code ? `Item ${f.code}` : "New item"} onClose={() => setF(null)}>
        <div className="form-grid" style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
          {[["code", "Code"], ["name", "Name"], ["unit", "Unit"], ["unit_price", "Price (KES)"], ["reorder_level", "Re-order level"]].map(([k, l]) => <label key={k} className="f">{l}<input value={f[k] ?? ""} onChange={(e) => setF({ ...f, [k]: e.target.value })} /></label>)}
          <label className="check"><input type="checkbox" checked={f.active} onChange={(e) => setF({ ...f, active: e.target.checked })} /> active</label></div>
        <div style={{ display: "flex", gap: 8, justifyContent: "flex-end", marginTop: 10 }}><button className="secondary" onClick={() => setF(null)}>Cancel</button><button onClick={save}>Save</button></div></Modal>}
      {rcv && <Modal title="Receive stock" onClose={() => setRcv(null)}>
        <label className="f">Delivery note / GRN<input value={rcv.ref} onChange={(e) => setRcv({ ...rcv, ref: e.target.value })} /></label>
        <div className="tbl-wrap" style={{ maxHeight: 380, marginTop: 8 }}><table><tbody>{(d.data ?? []).filter((m) => m.active).map((m) => <tr key={m.code}><td className="l">{m.name}</td>
          <td><input type="number" value={rcv.q[m.code] ?? ""} onChange={(e) => setRcv({ ...rcv, q: { ...rcv.q, [m.code]: e.target.value } })} style={{ width: 90 }} /> {m.unit}</td></tr>)}</tbody></table></div>
        <div style={{ display: "flex", gap: 8, justifyContent: "flex-end", marginTop: 10 }}><button className="secondary" onClick={() => setRcv(null)}>Cancel</button><button onClick={receive}>Receive</button></div></Modal>}
    </>
  );
}
