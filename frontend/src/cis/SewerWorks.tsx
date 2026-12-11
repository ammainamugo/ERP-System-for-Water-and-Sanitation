import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { get, put, qs } from "../api";
import { useAuth } from "../auth";
import { ErrorBox, Loading, PageHeader, Stat, useApi } from "../components/ui";
import { dateTime, n0 } from "../format";
import { useNotify } from "../notify";
import { MapBox, Modal, Photo, UserBox, shrink } from "./common";
import { PointPicker } from "./pickers";
import { SEWER_BASIS } from "./Connections";

const lower = (s?: string | null) => (s ?? "").replace(/_/g, " ").toLowerCase();
const TONE: Record<string, string> = { PENDING: "warn", ASSIGNED: "info", INSTALLED: "ok", CANCELLED: "bad" };

export default function SewerWorks() {
  const [status, setStatus] = useState("OPEN");
  const [q, setQ] = useState("");
  const d = useApi<any>(`/cis/sewer-works?${qs({ status, q })}`, [status, q]);
  const [open, setOpen] = useState<number | null>(null);
  const c = d.data?.counts ?? {};
  return (
    <>
      <PageHeader title="Sewer works" sub="Paid sewer connections: assign a crew, record the ground installation (connection point, pipe, chamber, test, photos, GPS). The account goes ON once every part is in." actions={<UserBox />} />
      <div className="grid g4" style={{ marginBottom: 14 }}>
        <Stat label="Waiting for a crew" value={n0(c.PENDING ?? 0)} tone={c.PENDING ? "warn" : undefined} onClick={() => setStatus("PENDING")} />
        <Stat label="With a crew" value={n0(c.ASSIGNED ?? 0)} onClick={() => setStatus("ASSIGNED")} />
        <Stat label="Installed" value={n0(c.INSTALLED ?? 0)} tone="ok" onClick={() => setStatus("INSTALLED")} />
        <Stat label="Sewer accounts by billing basis" value={n0((d.data?.by_basis ?? []).reduce((s: number, r: any) => s + r.n, 0))}
          hint={(d.data?.by_basis ?? []).map((r: any) => `${lower(r.b)} ${n0(r.n)}`).join(" · ")} />
      </div>
      <div className="toolbar">
        <div className="seg">{[["OPEN", "Open"], ["PENDING", "Waiting"], ["ASSIGNED", "With a crew"], ["INSTALLED", "Installed"], ["CANCELLED", "Cancelled"], ["", "All"]].map(([k, l]) => <button key={k} className={status === k ? "on" : ""} onClick={() => setStatus(k)}>{l}</button>)}</div>
        <label className="f">Search<input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Job, account, reference, name, plot" /></label>
      </div>
      <ErrorBox error={d.error} />
      <div className="card" style={{ padding: 0 }}><div className="tbl-wrap"><table>
        <thead><tr><th className="l">Job</th><th className="l">Customer</th><th className="l">Premises</th><th className="l">Billing basis</th><th>Drawings</th><th className="l">Survey</th><th className="l">Water meter</th><th className="l">Crew</th><th className="l">Status</th></tr></thead>
        <tbody>{!d.data ? <tr><td colSpan={9}><Loading /></td></tr> : !d.data.rows.length ? <tr><td colSpan={9} className="muted">Nothing here.</td></tr> : d.data.rows.map((j: any) => (
          <tr key={j.id} className="clickable" onClick={() => setOpen(j.id)}>
            <td className="l mono">{j.job_no}<div className="small-note">{j.app_no} · {j.acc_no}</div></td>
            <td className="l"><b>{j.name}</b><div className="small-note">{j.phone}</div></td>
            <td className="l">{j.plot_no} {j.landmark}<div className="small-note">{j.zone} / {j.route}</div></td>
            <td className="l small-note">{SEWER_BASIS[j.sewer_basis] ?? lower(j.sewer_basis) ?? "–"}</td>
            <td>{j.drawings ? j.drawings : <span className="bad-text">0</span>}</td>
            <td className="l small-note">{j.manhole_distance ? `manhole ${j.manhole_distance} m` : "–"}{j.invert_depth ? ` · invert ${j.invert_depth} m` : ""}</td>
            <td className="l small-note">{j.meter_job_id ? lower(j.meter_status) : "no water part"}</td>
            <td className="l">{j.crew ?? "–"}{j.due_date && <div className="small-note">due {j.due_date}</div>}</td>
            <td className="l"><span className={`badge ${TONE[j.status] ?? ""}`}>{lower(j.status)}</span></td></tr>))}</tbody>
      </table></div></div>
      {open !== null && <Job id={open} crews={d.data?.crews ?? []} onClose={() => setOpen(null)} onChanged={d.reload} />}
    </>
  );
}

function Job({ id, crews, onClose, onChanged }: { id: number; crews: any[]; onClose: () => void; onChanged: () => void }) {
  const notify = useNotify();
  const { can, me } = useAuth();
  const d = useApi<any>(`/cis/sewer-works/${id}`, [id]);
  const [mode, setMode] = useState<string | null>(null);
  const [f, setF] = useState<any>({});
  const [photos, setPhotos] = useState<string[]>([]);
  const j = d.data?.job;
  const a = d.data?.application;
  const act = async (fn: () => Promise<any>, msg: string) => { try { await fn(); notify({ tone: "success", title: msg }); setMode(null); d.reload(); onChanged(); } catch (e: any) { notify({ tone: "error", title: "Not done", text: e.message }); } };
  const openJob = j && ["PENDING", "ASSIGNED"].includes(j.status);
  const num = (k: string, l: string) => <label className="f">{l}<input inputMode="decimal" value={f[k] ?? ""} onChange={(e) => setF({ ...f, [k]: e.target.value })} /></label>;
  return (
    <Modal wide title={j ? <>{j.job_no} · {a?.name} <span className={`badge ${TONE[j.status] ?? ""}`}>{lower(j.status)}</span></> : "Sewer job"} onClose={onClose}>
      {!j ? <Loading /> : <div className="grid" style={{ gridTemplateColumns: "minmax(0,1.3fr) minmax(0,1fr)", gap: 16 }}>
        <div>
          <table><tbody>{[["Application", `${a?.app_no} · ${lower(a?.service)} · ${a?.category}`], ["Account", <Link key="a" to={`/cis/accounts/${j.acc_no}`}>{j.acc_no}</Link>],
            ["Premises", `${a?.plot_no ?? ""} ${a?.landmark ?? ""} · ${a?.zone} / ${a?.route}`], ["Customer", `${a?.name} · ${a?.phone ?? ""}`],
            ["Billing basis", `${SEWER_BASIS[a?.sewer_basis] ?? "–"}${a?.sewer_houses ? ` · ${a.sewer_houses} houses` : ""}${a?.sewer_source_acc ? ` · ${a.sewer_source_acc}` : ""}`],
            ["Survey", a?.survey ? `manhole ${a.survey.sewer_manhole_distance_m ?? "–"} m · invert ${a.survey.sewer_invert_depth_m ?? "–"} m · drawing ${a.survey.drawing_matches === false ? "does NOT match" : "matches"}` : "–"],
            ["Crew", j.crew ? `${j.crew}${j.assigned_at ? ` · assigned ${dateTime(j.assigned_at)} by ${j.assigned_by}` : ""}${j.due_date ? ` · due ${j.due_date}` : ""}` : "–"],
            ...(j.status === "INSTALLED" ? [["Installed", `${dateTime(j.installed_at)} by ${j.installed_by} · ${j.manhole_no ?? j.connection_point ?? ""} · ${j.pipe_size ?? ""} ${n0(j.pipe_length_m)} m · chamber ${j.inspection_chamber ? "yes" : "no"} · tested ${j.tested ? "yes" : "no"}`]] : []),
            ...(j.notes ? [["Notes", j.notes]] : [])].map(([k, v]: any) => <tr key={k}><td className="l muted" style={{ width: 110 }}>{k}</td><td className="l">{v}</td></tr>)}</tbody></table>
          {openJob && <div style={{ display: "flex", gap: 8, marginTop: 12 }}>
            {can("sewer_works", "edit") && <button onClick={() => { setMode("assign"); setF({ crew: j.crew ?? "", due_date: j.due_date ?? "", send_message: true }); }}>{j.crew ? "Re-assign crew" : "Assign crew"}</button>}
            {can("sewer_works", "edit") && <button className="secondary" onClick={() => { setMode("install"); setF({ manhole_no: "", connection_point: "", pipe_size: "150 mm uPVC", pipe_length_m: "", inspection_chamber: true, invert_depth_m: a?.survey?.sewer_invert_depth_m ?? "", tested: true, notes: "", latitude: a?.latitude, longitude: a?.longitude }); }}>Record installation</button>}
            {can("sewer_works", "edit") && <button className="ghost" onClick={() => { const r = window.prompt("Why cancel this sewer job?"); if (r) act(() => put(`/cis/sewer-works/${id}/cancel`, { reason: r }), "Cancelled"); }}>Cancel</button>}
          </div>}
          {mode === "assign" && <div className="card" style={{ margin: "10px 0 0" }}><b>Assign the crew</b><div style={{ display: "flex", gap: 8, marginTop: 8, alignItems: "end", flexWrap: "wrap" }}>
            <label className="f" style={{ flex: 1 }}>Crew leader<select value={f.crew} onChange={(e) => setF({ ...f, crew: e.target.value })}><option value="">Choose…</option>{crews.map((u) => <option key={u.username} value={u.username}>{u.full_name}{u.phone ? "" : " (no phone)"}</option>)}{me && !crews.some((u) => u.username === me.username) && <option value={me.username}>{me.full_name ?? me.username}</option>}</select></label>
            <label className="f">Due<input type="date" value={f.due_date} onChange={(e) => setF({ ...f, due_date: e.target.value })} /></label>
            <label className="check"><input type="checkbox" checked={f.send_message} onChange={(e) => setF({ ...f, send_message: e.target.checked })} /> SMS the crew</label>
            <button disabled={!f.crew} onClick={() => act(() => put(`/cis/sewer-works/${id}/assign`, f), `Assigned to ${f.crew}`)}>Assign</button></div></div>}
          {mode === "install" && <div className="card" style={{ margin: "10px 0 0" }}><b>Ground installation</b>
            <div className="form-grid two" style={{ marginTop: 8 }}>
              <label className="f">Manhole no<input value={f.manhole_no} onChange={(e) => setF({ ...f, manhole_no: e.target.value })} /></label>
              <label className="f">Connection point (if not a manhole)<input value={f.connection_point} onChange={(e) => setF({ ...f, connection_point: e.target.value })} /></label>
              <label className="f">Pipe<input value={f.pipe_size} onChange={(e) => setF({ ...f, pipe_size: e.target.value })} /></label>
              {num("pipe_length_m", "Pipe length laid (m) *")}{num("invert_depth_m", "Invert depth (m)")}
              <label className="f">Inspection chamber<select value={String(f.inspection_chamber)} onChange={(e) => setF({ ...f, inspection_chamber: e.target.value === "true" })}><option value="true">Built</option><option value="false">None</option></select></label>
              <label className="f">Tested (water / smoke) *<select value={String(f.tested)} onChange={(e) => setF({ ...f, tested: e.target.value === "true" })}><option value="true">Yes — no leaks</option><option value="false">No</option></select></label>
              <label className="f">Photos (up to 4) *<input type="file" accept="image/*" capture="environment" multiple onChange={async (e) => { const fs = Array.from(e.target.files ?? []).slice(0, 4); setPhotos(await Promise.all(fs.map(shrink))); }} />{photos.length > 0 && <span className="small-note">{photos.length} photo(s)</span>}</label>
              <label className="f" style={{ gridColumn: "1 / -1" }}>Notes<textarea rows={2} value={f.notes} onChange={(e) => setF({ ...f, notes: e.target.value })} /></label>
            </div>
            <PointPicker lat={f.latitude} lon={f.longitude} onChange={(la, lo) => setF({ ...f, latitude: la, longitude: lo })} height={200} />
            <button style={{ marginTop: 8 }} onClick={() => act(() => put(`/cis/sewer-works/${id}/install`, { ...f, photos }), "Installed — the account goes ON once every part is in")}>Save installation</button></div>}
          {(j.photos ?? []).length > 0 && <div style={{ marginTop: 10 }}>{j.photos.map((p: string) => <Photo key={p} src={p} label="installation" />)}</div>}
        </div>
        <div>
          <MapBox lat={j.latitude ?? a?.latitude} lon={j.longitude ?? a?.longitude} height={200} />
          <h3 style={{ marginBottom: 4 }}>Drawings and documents</h3>
          <ul className="trail">{d.data.documents.map((x: any) => <li key={x.id} style={{ fontWeight: x.kind === "DRAWING" ? 600 : 400 }}><a href={`/api/cis/documents/${x.id}`} target="_blank" rel="noreferrer">{lower(x.kind)}</a> · {x.filename}</li>)}
            {!d.data.documents.length && <li className="muted">none</li>}</ul>
          <h3 style={{ marginBottom: 4 }}>Trail</h3>
          <ul className="trail">{d.data.trail.map((t: any) => <li key={t.id}><b>{lower(t.action)}</b> by {t.by_user} · {dateTime(t.at)}</li>)}</ul>
        </div>
      </div>}
    </Modal>
  );
}

/** Sewer billing basis of an account (Customer lookup → Recurring bills). */
export function SewerBasisCard({ acc }: { acc: string }) {
  const notify = useNotify();
  const { can } = useAuth();
  const [d, setD] = useState<any>(null);
  const [f, setF] = useState<any>(null);
  useEffect(() => { get(`/cis/accounts/${acc}/sewer-basis`).then(setD).catch(() => setD({ has_sewer: false })); }, [acc]);
  if (!d?.has_sewer) return null;
  const save = async () => { try { setD(await put(`/cis/accounts/${acc}/sewer-basis`, f)); setF(null); notify({ tone: "success", title: "Sewer billing basis changed" }); } catch (e: any) { notify({ tone: "error", title: "Not changed", text: e.message }); } };
  const opts = Object.keys(d.options ?? {});
  return (
    <div className="card sewer-basis">
      <div style={{ display: "flex", alignItems: "center", gap: 10 }}><b>Sewer billing basis</b><span className="badge info">{SEWER_BASIS[d.basis] ?? d.basis ?? "not set"}</span><span className="spacer" style={{ flex: 1 }} />
        {can("recurring", "edit") && opts.length > 1 && !f && <button className="small secondary" onClick={() => setF({ basis: d.basis, houses: d.houses ?? "", assessed_m3: d.assessed_m3 ?? "", source: d.source ?? "", reason: "" })}>Change</button>}</div>
      <div className="small-note" style={{ marginTop: 4 }}>{d.basis === "WATER_METER" ? `${d.rates.sewer_percent}% of the water volume, at the water tariff` :
        d.basis === "HOUSES" ? `${n0(d.houses)} houses × KES ${n0(d.rates.per_house)} a month` : d.basis === "AVERAGE" ? `${n0(d.assessed_m3)} m³ a month (assessed)` :
        d.basis === "OWN_METER" || d.basis === "BOREHOLE" ? `Meter ${d.meter_no ?? "(to be installed)"} read monthly × ${d.rates.sewer_percent}%${d.source ? ` · ${d.source}` : ""}` : ""}
        {d.method_register && ` · billing method register: ${d.method_register.billing_method}`}</div>
      {f && <div className="form-grid two" style={{ marginTop: 8 }}>
        <label className="f">Basis<select value={f.basis} onChange={(e) => setF({ ...f, basis: e.target.value })}>{opts.map((k) => <option key={k} value={k}>{d.options[k]}</option>)}</select></label>
        {f.basis === "HOUSES" && <label className="f">Houses / units<input type="number" min={1} value={f.houses} onChange={(e) => setF({ ...f, houses: e.target.value })} /></label>}
        {f.basis === "AVERAGE" && <label className="f">Average m³ a month<input type="number" min={0} value={f.assessed_m3} onChange={(e) => setF({ ...f, assessed_m3: e.target.value })} /></label>}
        {(f.basis === "BOREHOLE" || f.basis === "OWN_METER") && <label className="f">{f.basis === "BOREHOLE" ? "Borehole permit / meter account" : "Meter details"}<input value={f.source} onChange={(e) => setF({ ...f, source: e.target.value })} /></label>}
        <label className="f" style={{ gridColumn: "1 / -1" }}>Reason *<input value={f.reason} onChange={(e) => setF({ ...f, reason: e.target.value })} /></label>
        <div style={{ display: "flex", gap: 8 }}><button className="small" onClick={save}>Save</button><button className="small ghost" onClick={() => setF(null)}>Cancel</button></div>
      </div>}
    </div>
  );
}
