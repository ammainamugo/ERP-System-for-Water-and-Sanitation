import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { del, download, get, post, put, qs } from "../api";
import { JobRow, useUploadEvents, useUploads } from "../uploadQueue";
import { ErrorBox, Loading, PageHeader, Tabs, useApi } from "../components/ui";
import { dateTime, month, n0, n2 } from "../format";

type Field = { name: string; label: string; type: "text" | "number" | "date"; required: boolean };
type Meta = Record<string, { label: string; amount_label: string; list: string[]; file_hint: string; fields: Field[] }>;

const DS: [string, string][] = [["listing", "Billing listing"], ["sales", "Sales summary"],
  ["collections", "Collections"], ["adjustments", "Adjustments"]];

const ym = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
const STATUS_TONE: Record<string, string> = { OK: "ok", MISMATCH: "bad", EDITED: "warn", "NO TOTAL": "", LOADED: "" };

export default function MonthlyData() {
  const meta = useApi<Meta>("/monthly/meta");
  const [ds, setDs] = useState("sales");
  const now = new Date();
  const [from, setFrom] = useState(ym(new Date(now.getFullYear() - 1, now.getMonth(), 1)));
  const [to, setTo] = useState(ym(now));
  const [period, setPeriod] = useState<string | null>(null);
  const months = useApi<any[]>(`/monthly/${ds}/months?${qs({ start: from + "-01", end: to + "-01" })}`, [ds, from, to]);
  const [upMonth, setUpMonth] = useState(ym(new Date(now.getFullYear(), now.getMonth() - 1, 1)));
  const [replace, setReplace] = useState(false);
  const { jobs, enqueue, cancel } = useUploads();
  const [msg, setMsg] = useState<{ tone: string; text: string } | null>(null);
  const file = useRef<HTMLInputElement>(null);

  useEffect(() => { setPeriod(null); setMsg(null); }, [ds]);
  useUploadEvents((d) => {
    if (d.dataset !== ds) return;
    months.reload();
    if (d.status === "done" && d.period) setPeriod(d.period);
  });
  if (meta.error) return <ErrorBox error={meta.error} />;
  if (!meta.data) return <Loading />;
  const m = meta.data[ds];

  const upload = async () => {
    const f = file.current?.files?.[0];
    if (!f) { setMsg({ tone: "err", text: "Choose a file first." }); return; }
    const p = upMonth + "-01";
    let rep = replace;
    if (!rep) {
      // check before sending, so a large file is not sent only to be refused
      try {
        const { records } = await get(`/monthly/${ds}/${p}/count`);
        if (records > 0) {
          if (!window.confirm(`${month(p)} already has ${n0(records)} ${m.label.toLowerCase()} records.\n\nReplace them with ${f.name}?`)) return;
          rep = true;
        }
      } catch (e: any) { setMsg({ tone: "err", text: e.message }); return; }
    }
    setMsg(null);
    enqueue({ file: f, url: `/monthly/${ds}/${p}/upload`, fields: { replace: String(rep) },
              label: `${m.label} · ${month(p)}`, dataset: ds, period: p });
    if (file.current) file.current.value = "";
  };
  const myJobs = jobs.filter((j) => j.dataset === ds && j.url.startsWith("/monthly/"));

  const deleteMonth = async (p: string) => {
    if (!window.confirm(`Delete ALL ${m.label.toLowerCase()} records for ${month(p)}? This cannot be undone.`)) return;
    const r = await del(`/monthly/${ds}/${p}`);
    setMsg({ tone: "info", text: `Deleted ${n0(r.deleted)} records for ${month(p)}.` });
    if (period === p) setPeriod(null);
    months.reload();
  };

  return (
    <>
      <PageHeader title="Monthly data"
        sub="Load a month's file, then view or correct individual records." />
      <Tabs value={ds} onChange={setDs} tabs={DS} />

      <div className="card">
        <h2>Load a month</h2>
        <div className="toolbar">
          <label className="f">Month<input type="month" value={upMonth} onChange={(e) => setUpMonth(e.target.value)} /></label>
          <label className="f">{m.label} file (.csv / .xlsx)<input ref={file} type="file" accept=".csv,.xlsx,.xlsm,.xls" /></label>
          <label className="f" style={{ flexDirection: "row", alignItems: "center", gap: 6, paddingBottom: 8 }}>
            <input type="checkbox" checked={replace} onChange={(e) => setReplace(e.target.checked)} /> Replace the month if it already has data
          </label>
          <button onClick={upload}>Upload month</button>
        </div>
        <div className="muted">{m.file_hint} The file's own total row is checked against what was loaded.</div>
        {msg && <div className={msg.tone === "err" ? "err" : "info"} style={{ marginTop: 12, marginBottom: 0 }}>{msg.text}</div>}
        {myJobs.length > 0 && <div className="jobs-grid" style={{ marginTop: 14 }}>
          {[...myJobs].reverse().slice(0, 4).map((j) => <JobRow key={j.key} j={j} onCancel={() => cancel(j.key)} />)}</div>}
      </div>

      <div className="card">
        <div className="toolbar">
          <h2 style={{ margin: 0, flex: 1 }}>{m.label} by month</h2>
          <label className="f">From<input type="month" value={from} onChange={(e) => setFrom(e.target.value)} /></label>
          <label className="f">To<input type="month" value={to} onChange={(e) => setTo(e.target.value)} /></label>
        </div>
        <ErrorBox error={months.error} />
        {!months.data ? <Loading /> : months.data.length === 0 ? <div className="muted">No {m.label.toLowerCase()} loaded in this range.</div> : (
          <div className="tbl-wrap month-grid" style={{ maxHeight: 420 }}>
            <table>
              <thead><tr><th className="l">Month</th><th>Records</th><th>{m.amount_label}</th><th>File total</th>
                <th className="l">Check</th><th className="l">Source file</th><th className="l">Loaded</th><th className="l"></th></tr></thead>
              <tbody>
                {[...months.data].reverse().map((r) => (
                  <tr key={r.period} className={period === r.period ? "selected" : ""}>
                    <td className="l"><a href="#" onClick={(e) => { e.preventDefault(); setPeriod(r.period); }}>{month(r.period)}</a></td>
                    <td>{n0(r.rows)}</td><td>{n2(r.amount)}</td><td>{r.report_total === null ? "–" : n2(r.report_total)}</td>
                    <td className="l"><span className={`badge ${STATUS_TONE[r.status] ?? ""}`} title={r.notes ?? ""}>{r.status.toLowerCase()}</span></td>
                    <td className="l" title={r.filename ?? ""}>{(r.filename ?? "–").slice(0, 34)}</td>
                    <td className="l">{dateTime(r.loaded_at)}</td>
                    <td className="l">
                      <button className="small secondary" onClick={() => setPeriod(r.period)}>Open</button>{" "}
                      <button className="small secondary" onClick={() => download(`/monthly/${ds}/${r.period}/export`)}>CSV</button>{" "}
                      <button className="small danger secondary" onClick={() => deleteMonth(r.period)}>Delete month</button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {period && <Records ds={ds} meta={m} period={period} onChange={months.reload} />}
    </>
  );
}

function Records({ ds, meta, period, onChange }: { ds: string; meta: Meta[string]; period: string; onChange: () => void }) {
  const [q, setQ] = useState("");
  const [qDeb, setQDeb] = useState("");
  const [page, setPage] = useState(1);
  const [sort, setSort] = useState<[string, boolean]>(["", false]);
  const [edit, setEdit] = useState<any | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  useEffect(() => { const t = setTimeout(() => setQDeb(q), 350); return () => clearTimeout(t); }, [q]);
  useEffect(() => setPage(1), [qDeb, period, sort]);
  const res = useApi<any>(`/monthly/${ds}/${period}/records?${qs({ q: qDeb, page, size: 50, sort: sort[0], desc: sort[1] })}`,
    [ds, period, qDeb, page, sort]);
  const labels = Object.fromEntries(meta.fields.map((f) => [f.name, f]));
  const fmt = (name: string, v: any) => (labels[name]?.type === "number" ? n2(v) : v ?? "");

  const remove = async (r: any) => {
    if (!window.confirm(`Delete this record (${r.acc_no ?? ""} ${r.invoice_code ?? r.rcpt_code ?? ""})?`)) return;
    await del(`/monthly/${ds}/records/${r.id}`);
    setNotice("Record deleted."); res.reload(); onChange();
  };
  const saved = (text: string) => { setEdit(null); setNotice(text); res.reload(); onChange(); };

  return (
    <div className="card">
      <div className="toolbar">
        <h2 style={{ margin: 0, flex: 1 }}>{meta.label} · {month(period)}</h2>
        <label className="f">Search<input type="search" value={q} placeholder="Account, name, code…" onChange={(e) => setQ(e.target.value)} /></label>
        <button onClick={() => setEdit({})}>Add record</button>
      </div>
      {res.data && <div className="kpi-inline"><span>Records <b>{n0(res.data.total)}</b></span><span>{meta.amount_label} <b>{n2(res.data.amount)}</b></span>
        {qDeb && <span>(filtered)</span>}</div>}
      {notice && <div className="info">{notice}</div>}
      <ErrorBox error={res.error} />
      {!res.data ? <Loading /> : (
        <>
          <div className="tbl-wrap">
            <table>
              <thead><tr>
                {meta.list.map((c) => (
                  <th key={c} className={`sortable ${labels[c]?.type === "number" ? "" : "l"}`}
                      onClick={() => setSort([c, sort[0] === c ? !sort[1] : false])}>
                    {labels[c]?.label ?? c}{sort[0] === c ? (sort[1] ? " ▼" : " ▲") : ""}</th>
                ))}
                <th className="l"></th>
              </tr></thead>
              <tbody>
                {res.data.rows.map((r: any) => (
                  <tr key={r.id}>
                    {meta.list.map((c) => (
                      <td key={c} className={labels[c]?.type === "number" ? "" : "l"}>
                        {c === "acc_no" ? <Link to={`/account/${r.acc_no}`}>{r.acc_no}</Link> : String(fmt(c, r[c])).slice(0, 40)}
                      </td>
                    ))}
                    <td className="l">
                      <button className="small secondary" onClick={() => setEdit(r)}>Edit</button>{" "}
                      <button className="small danger secondary" onClick={() => remove(r)}>Delete</button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="pager">
            page {page} of {Math.max(1, Math.ceil(res.data.total / 50))}
            <button className="secondary" disabled={page <= 1} onClick={() => setPage(page - 1)}>Prev</button>
            <button className="secondary" disabled={page * 50 >= res.data.total} onClick={() => setPage(page + 1)}>Next</button>
          </div>
        </>
      )}
      {edit && <RecordForm ds={ds} meta={meta} period={period} record={edit} onClose={() => setEdit(null)} onSaved={saved} />}
    </div>
  );
}

function RecordForm({ ds, meta, period, record, onClose, onSaved }: {
  ds: string; meta: Meta[string]; period: string; record: any; onClose: () => void; onSaved: (t: string) => void;
}) {
  const isNew = !record.id;
  const [vals, setVals] = useState<Record<string, any>>(() =>
    Object.fromEntries(meta.fields.map((f) => [f.name, record[f.name] ?? ""])));
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const save = async () => {
    setBusy(true); setErr(null);
    try {
      if (isNew) {
        await post(`/monthly/${ds}/${period}/records`, vals);
        onSaved("Record added.");
      } else {
        const changed = Object.fromEntries(Object.entries(vals).filter(([k, v]) => String(v ?? "") !== String(record[k] ?? "")));
        await put(`/monthly/${ds}/records/${record.id}`, changed);
        onSaved(Object.keys(changed).length ? `Record updated (${Object.keys(changed).length} field(s)).` : "No changes.");
      }
    } catch (e: any) { setErr(e.message); }
    finally { setBusy(false); }
  };
  return (
    <div className="modal-back" onClick={onClose}>
      <div className="modal" onClick={(e) => e.stopPropagation()}>
        <h2><span style={{ flex: 1 }}>{isNew ? "Add" : "Edit"} {meta.label.toLowerCase()} record · {month(period)}</span>
          <button className="ghost" onClick={onClose}>Close</button></h2>
        <ErrorBox error={err} />
        <div className="form-grid">
          {meta.fields.map((f) => (
            <label key={f.name} className="f"><span>{f.label}{f.required && <span style={{ color: "var(--bad)" }}> *</span>}</span>
              {f.name === "adj_type" ? (
                <select value={vals[f.name]} onChange={(e) => setVals({ ...vals, [f.name]: e.target.value })}>
                  <option value="">–</option><option>DR</option><option>CR</option>
                </select>
              ) : (
                <input type={f.type === "date" ? "date" : "text"} inputMode={f.type === "number" ? "decimal" : undefined}
                  value={vals[f.name] ?? ""} onChange={(e) => setVals({ ...vals, [f.name]: e.target.value })} />
              )}
            </label>
          ))}
        </div>
        <div className="actions">
          <button className="secondary" onClick={onClose}>Cancel</button>
          <button onClick={save} disabled={busy}>{busy ? "Saving…" : isNew ? "Add record" : "Save changes"}</button>
        </div>
      </div>
    </div>
  );
}
