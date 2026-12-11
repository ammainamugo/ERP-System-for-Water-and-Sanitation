/** v4.20: the document library — search everything (text inside scans included), file the scans, cover sheets, retention and
 * disposal, legal holds, document types, integrity. */
import { Fragment, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { post, put } from "../api";
import { useAuth } from "../auth";
import { DocumentViewer, TypePick, size, thumbUrl, useTypes } from "../components/Documents";
import { ErrorBox, Loading, PageHeader, Stat, Tabs, useApi } from "../components/ui";
import { dateTime, n0 } from "../format";
import { Icon } from "../icons";
import { useNotify } from "../notify";

const RULE: Record<string, string> = { CREATED: "from when it is added", FY_END: "from the end of the financial year", RECORD_CLOSED: "from the record's closure", PERMANENT: "kept permanently" };

export default function Records() {
  const [sp, setSp] = useSearchParams();
  const tab = sp.get("tab") ?? "search";
  const ov = useApi<any>("/dms/overview", [tab]);
  const o = ov.data;
  return <>
    <PageHeader title="Document library"
      sub="Every file in the system in one place: search the words inside them (scans are read by OCR), file new scans, and keep each document for as long as its type requires, then dispose of it with two approvals and a certificate." />
    {o && <div className="grid g4" style={{ marginBottom: 12 }}>
      <Stat label="Documents" value={n0(o.counts.active)} hint={`${n0(o.counts.new_30d)} added in 30 days · ${size(o.storage.kept)} kept`} />
      <Stat label="To file" value={n0(o.counts.unfiled)} tone={o.counts.unfiled ? "warn" : "ok"} hint="scanned pages without a record" onClick={() => setSp({ tab: "tofile" })} />
      <Stat label="Due for disposal" value={n0(o.due.n)} tone={o.due.n ? "warn" : "ok"} hint={`${o.due.held} held · ${o.pending_lists} list(s) waiting for approval`} onClick={() => setSp({ tab: "retention" })} />
      <Stat label="Search coverage" value={`${n0(o.text.DONE ?? 0)}`} hint={`${n0((o.text.OCR ?? 0) + (o.text.PENDING ?? 0))} being read · ${o.ocr_available ? "OCR on" : "OCR not installed"}`}
        tone={o.ocr_available ? undefined : "warn"} />
    </div>}
    <Tabs tabs={[["search", "Search"], ["tofile", "To file"], ["scan", "Scan & cover sheets"], ["retention", "Retention & disposal"], ["holds", "Legal holds"],
      ["types", "Document types"], ["integrity", "Integrity"]]} value={tab} onChange={(t) => setSp({ tab: t })} />
    {tab === "search" && <Search />}
    {tab === "tofile" && <ToFile />}
    {tab === "scan" && <Scan />}
    {tab === "retention" && <Retention bid={sp.get("b")} />}
    {tab === "holds" && <Holds />}
    {tab === "types" && <Types />}
    {tab === "integrity" && <Integrity o={o} />}
  </>;
}

// ------------------------------------------------------------------ search
function Snippet({ s }: { s?: string | null }) {
  if (!s) return null;
  const parts = s.split(/(<<.*?>>)/g);
  return <div className="snippet">{parts.map((p, i) => p.startsWith("<<") ? <mark key={i}>{p.slice(2, -2)}</mark> : <Fragment key={i}>{p}</Fragment>)}</div>;
}

function Search() {
  const [sp] = useSearchParams();
  const [q, setQ] = useState(sp.get("q") ?? "");
  const [f, setF] = useState({ q: sp.get("q") ?? "", type: "", kind: "", year: "", sort: "" });
  const [open, setOpen] = useState<number | null>(null);
  const d = useApi<any>(`/dms/search?${new URLSearchParams(Object.entries(f).filter(([, v]) => v) as any)}`, [JSON.stringify(f)]);
  const r = d.data;
  return <>
    <div className="card filters"><div className="filter-row">
      <form style={{ flex: 1, display: "flex", gap: 8 }} onSubmit={(e) => { e.preventDefault(); setF({ ...f, q }); }}>
        <input autoFocus value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search: LPO 1234, an account number, a name, words in the document…" style={{ flex: 1, fontSize: 15 }} />
        <button type="submit"><Icon name="search" size={14} /> Search</button>
      </form>
      <select value={f.sort} onChange={(e) => setF({ ...f, sort: e.target.value })}><option value="">best match</option><option value="new">newest</option><option value="old">oldest</option><option value="title">title</option></select>
    </div></div>
    <ErrorBox error={d.error} />
    {!r ? <Loading /> : <div className="lib">
      <aside className="facets card">
        <b>Type</b>{r.facets.types.map((t: any) => <button key={t.type} className={`facet ${f.type === t.type ? "on" : ""}`} onClick={() => setF({ ...f, type: f.type === t.type ? "" : t.type })}>{t.label} <span>{t.n}</span></button>)}
        <b>Record</b>{r.facets.kinds.map((k: any) => <button key={k.record_kind} className={`facet ${f.kind === k.record_kind ? "on" : ""}`} onClick={() => setF({ ...f, kind: f.kind === k.record_kind ? "" : k.record_kind })}>{k.label} <span>{k.n}</span></button>)}
        <b>Year</b>{r.facets.years.map((y: any) => <button key={y.y} className={`facet ${f.year === String(y.y) ? "on" : ""}`} onClick={() => setF({ ...f, year: f.year === String(y.y) ? "" : String(y.y) })}>{y.y} <span>{y.n}</span></button>)}
      </aside>
      <div>
        <p className="small-note">{n0(r.total)} document(s){!r.library && " (only those attached to records you can see)"}</p>
        {r.rows.length === 0 && <div className="card muted">Nothing found.</div>}
        {r.rows.map((x: any) => <div key={x.id} className="card hit click" onClick={() => setOpen(x.id)}>
          <div className="doc-thumb sm">{x.has_thumb ? <img src={thumbUrl(x.id)} alt="" loading="lazy" onError={(e) => { (e.target as HTMLImageElement).style.display = "none"; }} /> : <span className="doc-ext">{x.ext?.toUpperCase()}</span>}</div>
          <div style={{ flex: 1, minWidth: 0 }}>
            <div className="doc-title">{x.title} {x.confidential && <span className="badge warn">confidential</span>} {x.status !== "ACTIVE" && <span className="badge">{x.status.toLowerCase()}</span>}</div>
            <div className="small-note">{x.doc_no} · {x.type_label} · {size(x.size)}{x.pages ? ` · ${x.pages} p.` : ""} · {x.created_by}, {dateTime(x.created_at)}{x.retention_until ? ` · kept until ${x.retention_until}` : ""}</div>
            <Snippet s={x.snippet} />
            <div className="chips">{x.links.map((l: any) => <span key={l.record_kind + l.record_ref} className="chip">{l.label} {l.record_ref}{l.role === "RELATED" ? " (related)" : ""}</span>)}</div>
          </div>
        </div>)}
      </div>
    </div>}
    {open !== null && <DocumentViewer id={open} onClose={() => { setOpen(null); d.reload(); }} />}
  </>;
}

// ------------------------------------------------------------------ the tray
function ToFile() {
  const d = useApi<any[]>("/dms/unfiled");
  const kinds = useApi<any>("/dms/kinds", []);
  const types = useTypes();
  const notify = useNotify();
  const [f, setF] = useState<Record<number, any>>({});
  const [open, setOpen] = useState<number | null>(null);
  if (!d.data || !kinds.data || !types.data) return <><ErrorBox error={d.error} /><Loading /></>;
  const file = async (id: number) => {
    try { await post(`/dms/unfiled/${id}/file`, f[id]); notify({ tone: "success", title: "Filed" }); d.reload(); } catch (e: any) { notify({ tone: "error", title: "Not filed", text: e.message }); }
  };
  return <>
    <div className="card info">Scanned pages that came without a cover sheet (or with one the system does not know). Open each one, then file it to its record.</div>
    {d.data.length === 0 && <div className="card muted">Nothing to file.</div>}
    {d.data.map((x) => { const v = f[x.id] ?? { record_kind: "", record_ref: "", type: "OTHER", title: "" }; return <div key={x.id} className="card hit">
      <div className="doc-thumb sm click" onClick={() => setOpen(x.id)}>{x.has_thumb ? <img src={thumbUrl(x.id)} alt="" /> : <span className="doc-ext">PDF</span>}</div>
      <div style={{ flex: 1 }}>
        <div className="doc-title">{x.title}</div><div className="small-note">{x.doc_no} · {x.pages} page(s) · {x.note} · {x.created_by}, {dateTime(x.created_at)}</div>
        <div className="filter-row" style={{ marginTop: 6 }}>
          <select value={v.record_kind} onChange={(e) => setF({ ...f, [x.id]: { ...v, record_kind: e.target.value } })}><option value="">record…</option>
            {kinds.data.kinds.map((k: any) => <option key={k.key} value={k.key}>{k.label}</option>)}</select>
          <input placeholder="reference" value={v.record_ref} onChange={(e) => setF({ ...f, [x.id]: { ...v, record_ref: e.target.value } })} />
          <TypePick value={v.type} onChange={(t) => setF({ ...f, [x.id]: { ...v, type: t } })} types={types.data!.types} />
          <input placeholder="title (optional)" value={v.title} onChange={(e) => setF({ ...f, [x.id]: { ...v, title: e.target.value } })} />
          <button disabled={!v.record_kind || !v.record_ref} onClick={() => file(x.id)}>File</button>
        </div>
      </div></div>; })}
    {open !== null && <DocumentViewer id={open} onClose={() => setOpen(null)} />}
  </>;
}

// ------------------------------------------------------------------ scanning
function Scan() {
  const kinds = useApi<any>("/dms/kinds", []);
  const types = useTypes();
  const batches = useApi<any[]>("/dms/scan/batches");
  const notify = useNotify();
  const [rows, setRows] = useState<any[]>([{ record_kind: "", record_ref: "", type: "OTHER", title: "" }]);
  const [result, setResult] = useState<any | null>(null);
  const [busy, setBusy] = useState(false);
  const print = async () => {
    try {
      const r = await fetch("/api/dms/cover-sheets", { method: "POST", headers: { "Content-Type": "application/json" }, credentials: "same-origin", body: JSON.stringify({ items: rows }) });
      if (!r.ok) throw new Error((await r.json()).detail ?? r.statusText);
      window.open(URL.createObjectURL(await r.blob()), "_blank");
    } catch (e: any) { notify({ tone: "error", title: "Not made", text: e.message }); }
  };
  const upload = async (f: File) => {
    setBusy(true); setResult(null);
    const fd = new FormData(); fd.append("file", f);
    try { const r = await post("/dms/scan", fd); setResult(r); batches.reload(); notify({ tone: "success", title: `${r.filed} filed, ${r.unfiled} to file`, text: r.batch_no }); }
    catch (e: any) { notify({ tone: "error", title: "Scan not read", text: e.message }); } finally { setBusy(false); }
  };
  if (!kinds.data || !types.data) return <Loading />;
  return <div className="grid g2" style={{ alignItems: "start" }}>
    <div className="card">
      <h3 style={{ marginTop: 0 }}>1. Print cover sheets</h3>
      <p className="small-note">One sheet per record. Put each sheet on top of that record's papers; the pages after it, up to the next sheet, are filed to the record as the type chosen.</p>
      <table><tbody>{rows.map((r, i) => <tr key={i}>
        <td><select value={r.record_kind} onChange={(e) => setRows(rows.map((x, j) => j === i ? { ...x, record_kind: e.target.value } : x))}><option value="">record…</option>
          {kinds.data.kinds.filter((k: any) => k.visible).map((k: any) => <option key={k.key} value={k.key}>{k.label}</option>)}</select></td>
        <td><input placeholder="reference" value={r.record_ref} style={{ width: 110 }} onChange={(e) => setRows(rows.map((x, j) => j === i ? { ...x, record_ref: e.target.value } : x))} /></td>
        <td><TypePick value={r.type} onChange={(t) => setRows(rows.map((x, j) => j === i ? { ...x, type: t } : x))} types={types.data!.types} /></td>
        <td><input placeholder="title" value={r.title} style={{ width: 120 }} onChange={(e) => setRows(rows.map((x, j) => j === i ? { ...x, title: e.target.value } : x))} /></td>
        <td><button className="ghost small" onClick={() => setRows(rows.filter((_, j) => j !== i))} aria-label="Remove"><Icon name="x" size={13} /></button></td></tr>)}</tbody></table>
      <div className="filter-row" style={{ marginTop: 8 }}>
        <button className="secondary small" onClick={() => setRows([...rows, { ...rows[rows.length - 1], record_ref: "", title: "" }])}><Icon name="plus" size={13} /> Sheet</button>
        <span className="spacer" /><button disabled={!rows.length || rows.some((r) => !r.record_kind || !r.record_ref)} onClick={print}><Icon name="printer" size={14} /> Print {rows.length} sheet(s)</button>
      </div>
    </div>
    <div className="card">
      <h3 style={{ marginTop: 0 }}>2. Upload the scanned pile</h3>
      <p className="small-note">Scan the whole pile, sheets included, into one PDF. It is split at every sheet and each part filed; pages before the first sheet go to “To file”. Each part is read by OCR for search.</p>
      <label className="drop">{busy ? "Reading the scan…" : "Drop the PDF here or click to choose"}
        <input type="file" accept="application/pdf" hidden disabled={busy} onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ""; if (f) upload(f); }} /></label>
      {result && <table style={{ marginTop: 10 }}><thead><tr><th className="l">Pages</th><th className="l">Result</th><th className="l">Document</th></tr></thead>
        <tbody>{result.detail.map((x: any, i: number) => <tr key={i}><td className="l">{x.range ?? "—"}</td>
          <td className="l"><span className={`badge ${x.result === "filed" ? "ok" : "warn"}`}>{x.result}</span> {x.record ?? ""}</td><td className="l">{x.document ?? ""}</td></tr>)}</tbody></table>}
      <h3>Recent piles</h3>
      <table><tbody>{(batches.data ?? []).map((b) => <tr key={b.id}><td className="l">{b.batch_no}<div className="small-note">{b.filename} · {b.uploaded_by}, {dateTime(b.uploaded_at)}</div></td>
        <td>{b.pages} p.</td><td><span className="badge ok">{b.filed} filed</span> {b.unfiled > 0 && <span className="badge warn">{b.unfiled} to file</span>}</td></tr>)}</tbody></table>
    </div>
  </div>;
}

// ------------------------------------------------------------------ retention and disposal
function Retention({ bid }: { bid: string | null }) {
  const { can, me } = useAuth();
  const notify = useNotify();
  const due = useApi<any>("/dms/disposal/due?limit=500");
  const lists = useApi<any[]>("/dms/disposals");
  const [pick, setPick] = useState<Set<number>>(new Set());
  const [open, setOpen] = useState<number | null>(bid ? Number(bid) : null);
  const propose = async () => {
    const note = window.prompt("A note for the approvers (optional)") ?? "";
    try { const b = await post("/dms/disposals", { documents: pick.size ? [...pick] : undefined, note }); notify({ tone: "success", title: `${b.batch_no} proposed`, text: "Two other people now approve it." });
      setPick(new Set()); due.reload(); lists.reload(); setOpen(b.id); } catch (e: any) { notify({ tone: "error", title: "Not proposed", text: e.message }); }
  };
  return <>
    <div className="card info">A document becomes due when its type's retention period has passed. Nothing is destroyed until a disposal list is
      approved by people other than the one who proposed it (Settings → Approvals sets how many). Documents under a legal hold are never on a list,
      and one placed under a hold meanwhile is taken off when the list is carried out. A destruction certificate is kept.</div>
    <div className="grid g2" style={{ alignItems: "start" }}>
      <div className="card" style={{ padding: 0 }}>
        <div className="drill-bar"><b>Due for disposal</b>{due.data && <span className="small-note" style={{ marginLeft: 8 }}>{n0(due.data.total)} · {size(due.data.bytes)} · {due.data.held} held</span>}
          <span className="spacer" />{can("documents", "delete") && due.data?.total > 0 && <button className="small" onClick={propose}>Propose {pick.size ? `${pick.size} chosen` : "all"}</button>}</div>
        {!due.data ? <Loading /> : <div className="tbl-wrap" style={{ maxHeight: 460 }}><table><tbody>
          {due.data.rows.length === 0 && <tr><td className="l muted">Nothing is due.</td></tr>}
          {due.data.rows.map((r: any) => <tr key={r.id}><td><input type="checkbox" checked={pick.has(r.id)} onChange={(e) => { const s = new Set(pick); e.target.checked ? s.add(r.id) : s.delete(r.id); setPick(s); }} /></td>
            <td className="l">{r.title}<div className="small-note">{r.doc_no} · {r.type_label} · kept until {r.retention_until} · {r.records ?? "no record"}</div></td><td>{size(r.bytes)}</td></tr>)}
        </tbody></table></div>}
      </div>
      <div className="card" style={{ padding: 0 }}>
        <div className="drill-bar"><b>Disposal lists</b></div>
        <table><tbody>{(lists.data ?? []).length === 0 && <tr><td className="l muted">None yet.</td></tr>}
          {(lists.data ?? []).map((b) => <tr key={b.id} className="click" onClick={() => setOpen(b.id)}><td className="l"><b>{b.batch_no}</b><div className="small-note">{b.proposed_by}, {dateTime(b.proposed_at)}{b.note ? ` · ${b.note}` : ""}</div></td>
            <td>{n0(b.documents)}</td><td><span className={`badge ${b.status === "DONE" ? "ok" : b.status === "PROPOSED" ? "warn" : ""}`}>{b.status.toLowerCase()}</span></td></tr>)}</tbody></table>
      </div>
    </div>
    {open !== null && <Batch id={open} me={me?.username} onClose={() => { setOpen(null); lists.reload(); due.reload(); }} />}
  </>;
}

function Batch({ id, me, onClose }: { id: number; me?: string; onClose: () => void }) {
  const { can } = useAuth();
  const notify = useNotify();
  const d = useApi<any>(`/dms/disposals/${id}`, [id]);
  const [note, setNote] = useState("");
  const act = async (path: string, body: object, ok: string) => {
    try { const r = await post(`/dms/disposals/${id}/${path}`, body); notify({ tone: "success", title: ok, text: r.message ?? "" }); d.reload(); } catch (e: any) { notify({ tone: "error", title: "Not done", text: e.message }); }
  };
  const b = d.data;
  const mine = b && me && b.proposed_by.toLowerCase() === me.toLowerCase();
  return <div className="modal-back" onClick={onClose}><div className="modal wide" onClick={(e) => e.stopPropagation()} role="dialog" aria-modal="true">
    {!b ? <Loading /> : <>
      <div className="modal-head"><div style={{ flex: 1 }}><h2 style={{ margin: 0 }}>{b.batch_no} <span className={`badge ${b.status === "DONE" ? "ok" : "warn"}`}>{b.status.toLowerCase()}</span></h2>
        <div className="small-note">Proposed by {b.proposed_by}, {dateTime(b.proposed_at)} · {b.documents} document(s), {size(b.bytes)} · needs {b.levels} approver(s)
          {b.approvals.length > 0 && ` · approved so far: ${b.approvals.map((a: any) => a.by_user).join(", ")}`}</div></div>
        {b.certificate && <a className="btn secondary small" href={`/api/dms/disposals/${id}/certificate`} target="_blank" rel="noreferrer"><Icon name="file" size={13} /> Certificate</a>}
        <button className="ghost" onClick={onClose} aria-label="Close"><Icon name="x" size={18} /></button></div>
      <div className="tbl-wrap" style={{ maxHeight: "50vh" }}><table><thead><tr><th className="l">Document</th><th className="l">Type</th><th className="l">Kept until</th><th className="l">Records</th><th className="l" /></tr></thead>
        <tbody>{b.items.map((i: any) => <tr key={i.document_id}><td className="l">{i.title}<div className="small-note">{i.doc_no}</div></td><td className="l">{i.type_label}</td>
          <td className="l">{i.retention_until}</td><td className="l small-note">{i.records}</td>
          <td className="l">{i.excluded ? <span className="badge warn" title={i.excluded_why}>kept: {i.excluded_why}</span> : i.status === "DISPOSED" ? <span className="badge">destroyed</span> : ""}</td></tr>)}</tbody></table></div>
      {b.status === "PROPOSED" && <div className="modal-actions">
        <input placeholder="Note, or the reason when rejecting" value={note} onChange={(e) => setNote(e.target.value)} style={{ flex: 1 }} />
        {mine ? <button className="secondary" onClick={() => act("withdraw", {}, "Withdrawn")}>Withdraw</button> : can("documents", "approve") && <>
          <button className="secondary" disabled={!note.trim()} onClick={() => act("reject", { reason: note }, "Rejected")}>Reject</button>
          <button onClick={() => { if (window.confirm(`Approve ${b.batch_no}? When the last approval is given the files are destroyed and cannot be recovered.`)) act("approve", { note }, "Approved"); }}>Approve</button></>}
      </div>}
    </>}
  </div></div>;
}

// ------------------------------------------------------------------ holds
function Holds() {
  const { can } = useAuth();
  const notify = useNotify();
  const d = useApi<any[]>("/dms/holds?all=true");
  const kinds = useApi<any>("/dms/kinds", []);
  const types = useTypes();
  const [f, setF] = useState<any>({ scope: "RECORD", record_kind: "", record_ref: "", type: "", document_id: "", reason: "", matter: "" });
  const place = async () => { try { await post("/dms/holds", f); notify({ tone: "success", title: "Hold placed" }); d.reload(); setF({ ...f, record_ref: "", reason: "", matter: "" }); } catch (e: any) { notify({ tone: "error", title: "Not placed", text: e.message }); } };
  const lift = async (h: any) => { const note = window.prompt("Why is the hold lifted?"); if (!note) return;
    try { await post(`/dms/holds/${h.id}/lift`, { note }); d.reload(); } catch (e: any) { notify({ tone: "error", title: "Not lifted", text: e.message }); } };
  return <>
    <div className="card info">A legal hold keeps documents from being removed or destroyed, whatever their retention: for a court case, an audit, a KRA
      enquiry or an access-to-information request. The person who lifts a hold is never the one who placed it.</div>
    {can("documents", "approve") && kinds.data && types.data && <div className="card filters"><div className="filter-row" style={{ flexWrap: "wrap" }}>
      <label className="f">On<select value={f.scope} onChange={(e) => setF({ ...f, scope: e.target.value })}><option value="RECORD">a record's documents</option><option value="TYPE">every document of a type</option><option value="DOCUMENT">one document (id)</option></select></label>
      {f.scope === "RECORD" && <><label className="f">Record<select value={f.record_kind} onChange={(e) => setF({ ...f, record_kind: e.target.value })}><option value="" />
        {kinds.data.kinds.map((k: any) => <option key={k.key} value={k.key}>{k.label}</option>)}</select></label>
        <label className="f">Reference<input value={f.record_ref} onChange={(e) => setF({ ...f, record_ref: e.target.value })} /></label></>}
      {f.scope === "TYPE" && <label className="f">Type<TypePick value={f.type} onChange={(t) => setF({ ...f, type: t })} types={types.data.types} /></label>}
      {f.scope === "DOCUMENT" && <label className="f">Document id<input value={f.document_id} onChange={(e) => setF({ ...f, document_id: e.target.value })} /></label>}
      <label className="f" style={{ flex: 1 }}>Reason<input value={f.reason} onChange={(e) => setF({ ...f, reason: e.target.value })} /></label>
      <label className="f">Matter / case ref<input value={f.matter} onChange={(e) => setF({ ...f, matter: e.target.value })} /></label>
      <button style={{ alignSelf: "end" }} disabled={!f.reason.trim()} onClick={place}>Place hold</button>
    </div></div>}
    <div className="card" style={{ padding: 0 }}><table><thead><tr><th className="l">Hold</th><th className="l">Reason</th><th>Documents</th><th className="l">Placed</th><th className="l">Lifted</th><th /></tr></thead>
      <tbody>{(d.data ?? []).length === 0 && <tr><td colSpan={6} className="l muted">No hold.</td></tr>}
        {(d.data ?? []).map((h) => <tr key={h.id} style={h.lifted_at ? { opacity: .55 } : undefined}>
          <td className="l">{h.scope === "RECORD" ? `${h.record_kind} ${h.record_ref}` : h.scope === "TYPE" ? `all ${h.type}` : `${h.doc_no}`}</td>
          <td className="l">{h.reason}{h.matter ? <div className="small-note">{h.matter}</div> : null}</td><td>{h.documents}</td>
          <td className="l small-note">{h.placed_by}, {dateTime(h.placed_at)}</td><td className="l small-note">{h.lifted_at ? `${h.lifted_by}: ${h.lift_note}` : ""}</td>
          <td>{!h.lifted_at && can("documents", "approve") && <button className="ghost small" onClick={() => lift(h)}>Lift</button>}</td></tr>)}</tbody></table></div>
  </>;
}

// ------------------------------------------------------------------ types
const FORMATS = ["pdf", "jpg", "png", "tif", "webp", "docx", "xlsx", "doc", "xls", "csv", "txt"];

function Types() {
  const { can } = useAuth();
  const notify = useNotify();
  const d = useApi<any>("/dms/types?all=true");
  const [edit, setEdit] = useState<any | null>(null);
  const save = async () => {
    try { if (edit.isNew) await post("/dms/types", edit); else await put(`/dms/types/${edit.code}`, edit);
      notify({ tone: "success", title: "Type saved", text: "Retention dates of its documents follow." }); setEdit(null); d.reload(); }
    catch (e: any) { notify({ tone: "error", title: "Not saved", text: e.message }); }
  };
  if (!d.data) return <Loading />;
  const ed = can("documents", "edit");
  return <>
    {ed && <div className="toolbar"><span className="small-note">Retention follows Kenyan practice by default (financial records 7 years after the financial year; personal data
      only as long as needed after the account closes; governance papers permanently). Change them to your records retention schedule.</span><span className="spacer" />
      <button onClick={() => setEdit({ isNew: true, code: "", label: "", category: "GENERAL", retention_years: 7, retention_from: "FY_END", confidential: false, watermark: false, max_mb: 20, formats: FORMATS, active: true })}><Icon name="plus" size={14} /> New type</button></div>}
    <div className="card" style={{ padding: 0, marginTop: 10 }}><div className="tbl-wrap"><table>
      <thead><tr><th className="l">Type</th><th className="l">Category</th><th className="l">Kept</th><th className="l">Handling</th><th className="l">Files</th><th /></tr></thead>
      <tbody>{d.data.types.map((t: any) => <tr key={t.code} style={t.active ? undefined : { opacity: .5 }}>
        <td className="l"><b>{t.label}</b><div className="small-note">{t.code}{t.note ? ` · ${t.note}` : ""}</div></td><td className="l">{t.category.toLowerCase()}</td>
        <td className="l">{t.retention_from === "PERMANENT" ? "permanently" : `${t.retention_years} years ${RULE[t.retention_from]}`}</td>
        <td className="l">{t.confidential && <span className="badge warn">confidential</span>} {t.watermark && <span className="badge note">watermarked</span>}</td>
        <td className="l small-note">{t.formats.join(", ")} · {t.max_mb} MB</td>
        <td>{ed && <button className="ghost small" onClick={() => setEdit({ ...t })}>Edit</button>}</td></tr>)}</tbody></table></div></div>
    {edit && <div className="modal-back" onClick={() => setEdit(null)}><div className="modal" onClick={(e) => e.stopPropagation()} role="dialog" aria-modal="true" style={{ maxWidth: 640 }}>
      <div className="modal-head"><h2 style={{ margin: 0, flex: 1 }}>{edit.isNew ? "New document type" : edit.label}</h2></div>
      <div className="grid g2" style={{ marginTop: 10 }}>
        {edit.isNew && <label className="f">Code<input value={edit.code} onChange={(e) => setEdit({ ...edit, code: e.target.value.toUpperCase() })} /></label>}
        <label className="f">Name<input value={edit.label} onChange={(e) => setEdit({ ...edit, label: e.target.value })} /></label>
        <label className="f">Category<select value={edit.category} onChange={(e) => setEdit({ ...edit, category: e.target.value })}>
          {["CUSTOMER", "FINANCE", "PROCUREMENT", "HR", "TECHNICAL", "LEGAL", "GENERAL"].map((c) => <option key={c} value={c}>{c.toLowerCase()}</option>)}</select></label>
        <label className="f">Kept<select value={edit.retention_from} onChange={(e) => setEdit({ ...edit, retention_from: e.target.value })}>
          {Object.entries(RULE).map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></label>
        {edit.retention_from !== "PERMANENT" && <label className="f">Years<input type="number" min={0} max={100} value={edit.retention_years} onChange={(e) => setEdit({ ...edit, retention_years: Number(e.target.value) })} /></label>}
        <label className="f">Largest file (MB)<input type="number" min={1} max={200} value={edit.max_mb} onChange={(e) => setEdit({ ...edit, max_mb: Number(e.target.value) })} /></label>
        <label className="check"><input type="checkbox" checked={edit.confidential} onChange={(e) => setEdit({ ...edit, confidential: e.target.checked })} /> confidential (needs more than view access to its record)</label>
        <label className="check"><input type="checkbox" checked={edit.watermark} onChange={(e) => setEdit({ ...edit, watermark: e.target.checked })} /> stamp downloaded PDFs with who and when</label>
        <label className="check"><input type="checkbox" checked={edit.active} onChange={(e) => setEdit({ ...edit, active: e.target.checked })} /> in use</label>
      </div>
      <div style={{ marginTop: 8 }}><b>Accepted files</b><div>{FORMATS.map((x) => <label key={x} className="check" style={{ marginRight: 10 }}><input type="checkbox" checked={edit.formats.includes(x)}
        onChange={(e) => setEdit({ ...edit, formats: e.target.checked ? [...edit.formats, x] : edit.formats.filter((y: string) => y !== x) })} /> {x}</label>)}</div></div>
      <label className="f" style={{ marginTop: 8 }}>Note<input value={edit.note ?? ""} onChange={(e) => setEdit({ ...edit, note: e.target.value })} /></label>
      <div className="modal-actions"><button className="secondary" onClick={() => setEdit(null)}>Cancel</button><button onClick={save}>Save</button></div>
    </div></div>}
  </>;
}

// ------------------------------------------------------------------ integrity
function Integrity({ o }: { o: any }) {
  const { can } = useAuth();
  const notify = useNotify();
  const [r, setR] = useState<any | null>(null);
  const [busy, setBusy] = useState(false);
  const run = async () => { setBusy(true); try { setR(await post("/dms/integrity?limit=100000", {})); } catch (e: any) { notify({ tone: "error", title: "Not run", text: e.message }); } finally { setBusy(false); } };
  return <div className="grid g2" style={{ alignItems: "start" }}>
    <div className="card">
      <h3 style={{ marginTop: 0 }}>Every file checked against its fingerprint</h3>
      <p className="small-note">Each file is kept once under its SHA-256 fingerprint and checked every time it is opened. This reads every file back and
        reports any that changed on disk or went missing (restore them from the backup).</p>
      {can("documents", "approve") && <button disabled={busy} onClick={run}>{busy ? "Checking…" : "Check all files now"}</button>}
      {r && <div style={{ marginTop: 10 }}>
        <p><span className="badge ok">{n0(r.ok)} intact</span> <span className={`badge ${r.altered.length ? "bad" : "ok"}`}>{r.altered.length} altered</span> <span className={`badge ${r.missing.length ? "bad" : "ok"}`}>{r.missing.length} missing</span></p>
        {[...r.altered.map((x: any) => ({ ...x, what: "altered" })), ...r.missing.map((x: any) => ({ ...x, what: "missing" }))].map((x: any) =>
          <div key={x.id} className="small-note">{x.doc_no} v{x.version}: {x.what}</div>)}
      </div>}
    </div>
    {o && <div className="card">
      <h3 style={{ marginTop: 0 }}>Storage and protection</h3>
      <table className="kv"><tbody>
        <tr><td>Files kept</td><td>{n0(o.storage.unique_files)} unique · {size(o.storage.kept)}</td></tr>
        <tr><td>Disk free</td><td>{o.storage.disk_free != null ? size(o.storage.disk_free) : "—"}</td></tr>
        <tr><td>OCR</td><td>{o.ocr_available ? "on (Tesseract)" : <span className="badge warn">not installed: apt install tesseract-ocr</span>}</td></tr>
        <tr><td>Virus scanning</td><td>{o.virus_scanner ? "on (ClamAV)" : <span className="badge warn">off: set DMS_CLAMD to a ClamAV daemon</span>}</td></tr>
        <tr><td>Opened in 30 days</td><td>{n0(o.opened_30d)} · {n0(o.refused_30d)} refused</td></tr>
        <tr><td>Legal holds</td><td>{o.holds}</td></tr>
        <tr><td>Due within a year</td><td>{n0(o.due_within_year)}</td></tr>
      </tbody></table>
      <h4>By category</h4>
      <table><tbody>{o.by_category.map((c: any) => <tr key={c.category}><td className="l">{c.category.toLowerCase()}</td><td>{n0(c.active)}</td><td>{size(c.bytes)}</td></tr>)}</tbody></table>
    </div>}
  </div>;
}
