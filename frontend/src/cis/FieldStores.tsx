/* v4.29: the stores on the staff app.
   Materials (everyone): ask the store for fittings for a job, see what was issued and the job's cost the moment it is issued.
   Stores (storekeepers): open a request, scan each bin label (QR "INV:<code>" or the item's barcode) and each meter serial,
   and issue — the job's cost updates at once. A stock take is counted here too, one scan at a time. */
import { useEffect, useState } from "react";
import { get, post } from "../api";
import { n0, n2 } from "../format";
import { Scanner } from "./FieldAssets";

const FORMATS = ["qr_code", "code_128", "ean_13", "ean_8", "code_39"];

export function FieldMaterials() {
  const [opt, setOpt] = useState<any>(null);
  const [mine, setMine] = useState<any[]>([]);
  const [f, setF] = useState<any>(null);
  const [err, setErr] = useState(""), [msg, setMsg] = useState("");
  const load = () => { get("/inventory/my/requests").then(setMine).catch((e) => setErr(e.message)); };
  useEffect(() => { get("/inventory/my/options").then(setOpt).catch((e) => setErr(e.message)); load(); }, []);
  const send = async () => {
    setErr("");
    try { const r = await post("/inventory/my/requests", { ...f, lines: f.lines.filter((l: any) => l.code && Number(l.qty) > 0) }); setMsg(`${r.req_no} sent to the store`); setF(null); load(); }
    catch (e: any) { setErr(e.message); }
  };
  return <>
    {msg && <div className="callout ok" onClick={() => setMsg("")}>{msg}</div>}
    {err && <div className="err">{err}</div>}
    {!f ? <button className="big" style={{ width: "100%" }} onClick={() => setF({ store: opt?.default_store ?? "MAIN", target_kind: "JOB", target: opt?.jobs?.[0]?.job_no ?? "", lines: [{ code: "", qty: 1 }] })}>Ask the store for materials</button>
      : <div className="card">
        <label>For<select value={f.target_kind} onChange={(e) => setF({ ...f, target_kind: e.target.value, target: "" })}>{Object.entries(opt?.targets ?? {}).map(([k, l]) => <option key={k} value={k}>{l as string}</option>)}</select></label>
        <label>{f.target_kind === "JOB" ? "My job" : "Reference"}{f.target_kind === "JOB" && opt?.jobs?.length
          ? <select value={f.target} onChange={(e) => setF({ ...f, target: e.target.value })}>{opt.jobs.map((j: any) => <option key={j.job_no} value={j.job_no}>{j.job_no} · {j.name ?? j.acc_no}</option>)}</select>
          : <input value={f.target} onChange={(e) => setF({ ...f, target: e.target.value })} placeholder="job, ticket, work order" />}</label>
        <label>Store<select value={f.store} onChange={(e) => setF({ ...f, store: e.target.value })}>{opt?.stores?.map((s: any) => <option key={s.code} value={s.code}>{s.code} {s.name}</option>)}</select></label>
        {f.lines.map((l: any, i: number) => <div key={i} style={{ display: "flex", gap: 6, marginTop: 6 }}>
          <select style={{ flex: 1 }} value={l.code} onChange={(e) => setF({ ...f, lines: f.lines.map((x: any, j: number) => j === i ? { ...x, code: e.target.value } : x) })}>
            <option value="">Item…</option>{opt?.items?.map((m: any) => <option key={m.code} value={m.code}>{m.name} ({m.unit})</option>)}</select>
          <input type="number" inputMode="decimal" style={{ width: 70 }} value={l.qty} onChange={(e) => setF({ ...f, lines: f.lines.map((x: any, j: number) => j === i ? { ...x, qty: e.target.value } : x) })} /></div>)}
        <button className="ghost small" onClick={() => setF({ ...f, lines: [...f.lines, { code: "", qty: 1 }] })}>+ another item</button>
        <div style={{ display: "flex", gap: 8, marginTop: 10 }}><button style={{ flex: 1 }} onClick={send}>Send to the store</button><button className="secondary" onClick={() => setF(null)}>Back</button></div>
      </div>}
    <h3>My requests</h3>
    {mine.map((r) => <div key={r.id} className="card" style={{ marginBottom: 8 }}>
      <div style={{ display: "flex", justifyContent: "space-between" }}><b className="mono">{r.req_no}</b><span className={`badge ${r.status === "ISSUED" ? "ok" : r.status === "REQUESTED" ? "warn" : ""}`}>{r.status.toLowerCase()}</span></div>
      <div className="small-note">{r.target_kind.toLowerCase()} {r.target} · {r.lines.map((l: any) => `${l.name ?? l.code} × ${n0(l.qty)}`).join(", ")}</div>
      {r.status === "ISSUED" && <div style={{ marginTop: 4 }}>Issued at cost <b>KES {n2(r.value)}</b> · {r.target_kind === "JOB" ? "job" : "its"} cost so far <b>KES {n2(r.cost)}</b></div>}
    </div>)}
  </>;
}

export function FieldStores() {
  const [list, setList] = useState<any[]>([]);
  const [r, setR] = useState<any>(null);
  const [got, setGot] = useState<Record<string, { qty: number; serials: string[] }>>({});
  const [cam, setCam] = useState(false);
  const [typed, setTyped] = useState("");
  const [err, setErr] = useState(""), [done, setDone] = useState<any>(null);
  const load = () => get<any[]>("/inventory/requests?status=REQUESTED").then(setList).catch((e) => setErr(e.message));
  useEffect(() => { load(); }, []);
  const open = async (id: number) => { setErr(""); setDone(null); setGot({}); setR(await get(`/inventory/requests/${id}`)); };
  const scanned = async (raw: string) => {
    setErr("");
    try {
      const s = await get<any>(`/inventory/scan/${encodeURIComponent(raw.trim())}?store=${r.store}`);
      const code = s.kind === "SERIAL" ? s.serial.item : s.item.code;
      const line = r.lines.find((l: any) => l.code === code);
      if (!line) { setErr(`${code ?? raw} is not on this request`); return; }
      const cur = got[code] ?? { qty: 0, serials: [] };
      if (s.kind === "SERIAL") {
        if (cur.serials.includes(s.serial.serial)) return;
        if (s.serial.status !== "IN_STORE") { setErr(`${s.serial.serial} is ${s.serial.status.toLowerCase()}`); return; }
        setGot({ ...got, [code]: { qty: cur.qty + 1, serials: [...cur.serials, s.serial.serial] } });
      } else if (line.serialised) { setErr(`${code} goes out by serial: scan the meter's serial`); }
      else setGot({ ...got, [code]: { ...cur, qty: Math.min(Number(line.qty), cur.qty + 1) } });
    } catch (e: any) { setErr(e.message); }
  };
  const issue = async () => {
    setErr("");
    try {
      const out = await post<any>(`/inventory/requests/${r.id}/issue`, { lines: r.lines.map((l: any) => ({ code: l.code, qty: got[l.code]?.qty ?? 0, serials: got[l.code]?.serials ?? [] })).filter((l: any) => l.qty > 0) });
      setDone(out); setR(null); load();
    } catch (e: any) { setErr(e.message); }
  };
  if (cam) return <Scanner formats={FORMATS} onCode={(c) => { setCam(false); scanned(c); }} onClose={() => setCam(false)} />;
  return <>
    {err && <div className="err">{err}</div>}
    {done && <div className="callout ok"><b>{done.issue.doc_no}</b>: KES {n2(done.issue.value)} issued to {done.target_kind.toLowerCase()} {done.target}.
      {done.cost && <> Its materials now cost <b>KES {n2(done.cost.total)}</b>.</>}</div>}
    {!r ? <>{list.length === 0 && <p className="small-note">No request is waiting.</p>}
      {list.map((x) => <div key={x.id} role="button" tabIndex={0} className="card" style={{ marginBottom: 8, cursor: "pointer" }} onClick={() => open(x.id)}>
        <div style={{ display: "flex", justifyContent: "space-between" }}><b className="mono">{x.req_no}</b><span className="small-note">{x.store}</span></div>
        <div>{x.target_kind.toLowerCase()} <b>{x.target}</b> · asked by {x.requested_by}</div>
        <div className="small-note">{x.lines.map((l: any) => `${l.name ?? l.code} × ${n0(l.qty)}`).join(", ")}</div></div>)}</>
      : <div className="card">
        <div className="small-note mono">{r.req_no} · store {r.store}</div><h2 style={{ margin: "2px 0" }}>{r.target_kind.toLowerCase()} {r.target}</h2>
        <div className="small-note">Asked by {r.requested_by}{r.purpose ? ` · ${r.purpose}` : ""}</div>
        <button className="big" style={{ width: "100%", margin: "10px 0" }} onClick={() => setCam(true)}>Scan a bin label or meter serial</button>
        <div style={{ display: "flex", gap: 6 }}><input value={typed} onChange={(e) => setTyped(e.target.value)} placeholder="or type the code / serial" style={{ flex: 1 }} />
          <button className="secondary" disabled={!typed} onClick={() => { scanned(typed); setTyped(""); }}>Add</button></div>
        <table style={{ marginTop: 10, width: "100%", tableLayout: "fixed" }}><colgroup><col /><col style={{ width: 64 }} /><col style={{ width: 44 }} /></colgroup><tbody>{r.lines.map((l: any) => { const g = got[l.code]?.qty ?? 0;
          return <tr key={l.code}><td className="l">{l.name}<div className="small-note mono">{l.code}{got[l.code]?.serials.length ? ` · ${got[l.code].serials.join(", ")}` : ""}</div></td>
            <td className={g >= Number(l.qty) ? "ok" : g ? "warn" : ""}><b>{n0(g)}</b> / {n0(l.qty)}</td>
            <td>{!l.serialised && <button className="ghost small" onClick={() => setGot({ ...got, [l.code]: { qty: Number(l.qty), serials: [] } })}>all</button>}</td></tr>; })}</tbody></table>
        <div style={{ display: "flex", gap: 8, marginTop: 10 }}><button style={{ flex: 1 }} disabled={!Object.values(got).some((g) => g.qty > 0)} onClick={issue}>Issue to {r.requested_by}</button>
          <button className="secondary" onClick={() => setR(null)}>Back</button></div>
      </div>}
  </>;
}
