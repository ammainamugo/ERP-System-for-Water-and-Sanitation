/** v4.20: documents on any record, and the document viewer (preview, versions, records, holds, who opened it). The server
 * decides who may open each file; this only shows what it says. */
import { ReactNode, useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { get, post, put } from "../api";
import { ErrorBox, Loading, useApi } from "./ui";
import { dateTime, n0 } from "../format";
import { Icon } from "../icons";
import { useNotify } from "../notify";

export const fileUrl = (id: number, opts: { version?: number; inline?: boolean } = {}) =>
  `/api/dms/documents/${id}/file?${[opts.version ? `version=${opts.version}` : "", opts.inline ? "inline=true" : ""].filter(Boolean).join("&")}`;
export const thumbUrl = (id: number) => `/api/dms/documents/${id}/thumb`;
export const size = (b?: number | null) => b == null ? "" : b < 1024 ? `${b} B` : b < 1048576 ? `${(b / 1024).toFixed(0)} KB` : `${(b / 1048576).toFixed(1)} MB`;
const TEXT: Record<string, [string, string]> = { DONE: ["searchable", "ok"], OCR: ["reading the scan…", "note"], PENDING: ["reading…", "note"],
  NO_OCR: ["scan not searchable (OCR not installed)", "warn"], FAILED: ["text not readable", "warn"], NONE: ["no text", ""] };

export function useTypes() {
  return useApi<{ types: any[] }>("/dms/types", []);
}

export function TypePick({ value, onChange, types, category }: { value: string; onChange: (v: string) => void; types: any[]; category?: string }) {
  const groups: Record<string, any[]> = {};
  types.filter((t) => !category || t.category === category).forEach((t) => { (groups[t.category] ??= []).push(t); });
  return <select value={value} onChange={(e) => onChange(e.target.value)}>
    {Object.entries(groups).map(([g, ts]) => <optgroup key={g} label={g.toLowerCase()}>
      {ts.map((t) => <option key={t.code} value={t.code}>{t.label}{t.confidential ? " (confidential)" : ""}</option>)}</optgroup>)}
  </select>;
}

/** The documents of one record, with upload. */
export function RecordDocuments({ kind, refNo, defaultType = "OTHER", title = "Documents", readOnly, compact, onChange, uploadUrl }:
  { kind: string; refNo: string; defaultType?: string; title?: ReactNode; readOnly?: boolean; compact?: boolean; onChange?: () => void;
    /** a module that keeps its own list of attachments uploads through its own route (the file still lands in the library) */
    uploadUrl?: string }) {
  const d = useApi<any>(`/dms/records/${kind}/${encodeURIComponent(refNo)}`, [kind, refNo]);
  const types = useTypes();
  const notify = useNotify();
  const [type, setType] = useState(defaultType);
  const [busy, setBusy] = useState(false);
  const [open, setOpen] = useState<number | null>(null);
  const [drag, setDrag] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const upload = async (files: FileList | File[]) => {
    setBusy(true);
    for (const f of Array.from(files)) {
      const fd = new FormData();
      fd.append("file", f); fd.append("type", type);
      try { await post(uploadUrl ?? `/dms/records/${kind}/${encodeURIComponent(refNo)}`, fd); notify({ tone: "success", title: "Attached", text: f.name }); }
      catch (e: any) { notify({ tone: "error", title: `${f.name} not attached`, text: e.message }); }
    }
    setBusy(false); d.reload(); onChange?.();
  };
  if (d.error) return <ErrorBox error={d.error} />;
  if (!d.data) return <Loading />;
  const docs: any[] = d.data.documents;
  const canAdd = !readOnly && d.data.may_add;
  return <div className="docs-panel">
    <div style={{ display: "flex", alignItems: "center", gap: 8, margin: "10px 0 6px" }}>
      <h3 style={{ margin: 0, flex: 1 }}>{title} <span className="muted" style={{ fontWeight: 400, fontSize: 13 }}>{docs.length ? `(${docs.length})` : ""}</span></h3>
      {canAdd && types.data && <><TypePick value={type} onChange={setType} types={types.data.types} />
        <button className="secondary small" disabled={busy} onClick={() => input.current?.click()}><Icon name="upload" size={13} /> {busy ? "Attaching…" : "Attach"}</button>
        <input ref={input} type="file" multiple hidden onChange={(e) => { if (e.target.files?.length) upload(e.target.files); e.target.value = ""; }} /></>}
    </div>
    {canAdd && <div className={`drop ${drag ? "on" : ""}`} onDragOver={(e) => { e.preventDefault(); setDrag(true); }} onDragLeave={() => setDrag(false)}
      onDrop={(e) => { e.preventDefault(); setDrag(false); if (e.dataTransfer.files.length) upload(e.dataTransfer.files); }}>
      {docs.length === 0 ? "No documents yet: drop files here or use Attach" : "Drop files here to attach them"}</div>}
    {!canAdd && docs.length === 0 && <p className="muted">No documents.</p>}
    <div className={compact ? "doc-list" : "doc-grid"}>{docs.map((x) => <DocCard key={x.id} x={x} onOpen={() => setOpen(x.id)} compact={compact} />)}</div>
    {open !== null && <DocumentViewer id={open} onClose={() => { setOpen(null); d.reload(); }} />}
  </div>;
}

function DocCard({ x, onOpen, compact }: { x: any; onOpen: () => void; compact?: boolean }) {
  const [t, tone] = TEXT[x.text_status] ?? ["", ""];
  return <div className={`doc-card ${x.may_open === false ? "locked" : ""}`} onClick={x.may_open === false ? undefined : onOpen}
    title={x.may_open === false ? x.why_not : `Open ${x.title}`} role="button" tabIndex={0}>
    {!compact && <div className="doc-thumb">{x.has_thumb && x.may_open !== false ? <img src={thumbUrl(x.id)} alt="" loading="lazy" /> :
      <span className="doc-ext">{(x.ext || "file").toUpperCase()}</span>}</div>}
    <div className="doc-meta">
      <div className="doc-title">{x.may_open === false && <Icon name="lock" size={12} />} {x.title}</div>
      <div className="small-note">{x.type_label}{x.role === "RELATED" ? " · related" : ""} · {size(x.size)}{x.pages ? ` · ${x.pages} p.` : ""}</div>
      <div className="small-note">{x.doc_no} · v{x.version} · {x.uploaded_by}, {dateTime(x.uploaded_at)}</div>
      <div>{x.confidential && <span className="badge warn">confidential</span>} {x.locked && <span className="badge note">final</span>}
        {t && <span className={`badge ${tone}`}>{t}</span>}</div>
    </div>
  </div>;
}

/** One document: preview, details, versions, records, holds and the access log. */
export function DocumentViewer({ id, onClose }: { id: number; onClose: () => void }) {
  const d = useApi<any>(`/dms/documents/${id}`, [id]);
  const types = useTypes();
  const notify = useNotify();
  const [ver, setVer] = useState<number | null>(null);
  const [tab, setTab] = useState<"versions" | "records" | "access">("versions");
  const [edit, setEdit] = useState<any | null>(null);
  const [linkTo, setLinkTo] = useState({ record_kind: "", record_ref: "" });
  const kinds = useApi<any>("/dms/kinds", []);
  const newVer = useRef<HTMLInputElement>(null);
  useEffect(() => {
    const k = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    document.addEventListener("keydown", k);
    return () => document.removeEventListener("keydown", k);
  }, [onClose]);
  if (!d.data) return <div className="modal-back" onClick={onClose}><div className="modal wide" onClick={(e) => e.stopPropagation()}><ErrorBox error={d.error} />{!d.error && <Loading />}</div></div>;
  const x = d.data;
  const v = x.versions.find((y: any) => y.version === (ver ?? x.version)) ?? x.versions[0];
  const run = async (fn: () => Promise<any>, ok: string) => { try { await fn(); notify({ tone: "success", title: ok }); d.reload(); } catch (e: any) { notify({ tone: "error", title: "Not done", text: e.message }); } };
  const pdf = v?.ext === "pdf", img = ["jpg", "png", "gif", "webp"].includes(v?.ext);
  return <div className="modal-back" onClick={onClose}>
    <div className="modal wide doc-viewer" onClick={(e) => e.stopPropagation()} role="dialog" aria-modal="true">
      <div className="modal-head">
        <div style={{ flex: 1 }}>
          <h2 style={{ margin: 0 }}>{x.title}</h2>
          <div className="small-note">{x.doc_no} · {x.type_label} · {x.category.toLowerCase()} · version {x.version}{x.via ? ` · opened through ${x.via.replace(":", " ")}` : ""}</div>
        </div>
        {v?.kept && <a className="btn secondary small" href={fileUrl(x.id, { version: v.version })}><Icon name="download" size={13} /> Download</a>}
        <button className="ghost" onClick={onClose} aria-label="Close"><Icon name="x" size={18} /></button>
      </div>
      <div className="doc-split">
        <div className="doc-preview">
          {x.status === "DISPOSED" ? <div className="card warn">Destroyed on {dateTime(x.disposed_at)} (disposal list). The register keeps its details.</div>
            : !v?.kept ? <div className="card warn">This version is no longer kept.</div>
            : pdf ? <iframe title="preview" src={fileUrl(x.id, { version: v.version, inline: true })} />
            : img ? <img src={fileUrl(x.id, { version: v.version, inline: true })} alt={x.title} />
            : <div className="card info">No preview for {v.ext.toUpperCase()} files: download it to open.</div>}
        </div>
        <div className="doc-side">
          <div className="filter-row" style={{ flexWrap: "wrap", gap: 6 }}>
            {x.confidential && <span className="badge warn">confidential</span>}
            {x.locked && <span className="badge note" title="The record it supports is final">final</span>}
            {x.holds.length > 0 && <span className="badge bad">legal hold</span>}
            <span className={`badge ${x.status === "ACTIVE" ? "ok" : x.status === "UNFILED" ? "warn" : ""}`}>{x.status.toLowerCase()}</span>
          </div>
          <table className="kv"><tbody>
            <tr><td>Kept until</td><td>{x.retention_until ?? (x.retention_rule.from === "PERMANENT" ? "permanently" : "the record's closure + " + x.retention_rule.years + " years")}</td></tr>
            <tr><td>Document date</td><td>{x.doc_date ?? "—"}</td></tr>
            <tr><td>Added</td><td>{x.created_by}, {dateTime(x.created_at)}</td></tr>
            <tr><td>Fingerprint</td><td className="mono small-note">{v?.sha256?.slice(0, 20)}…</td></tr>
            <tr><td>Text</td><td>{(TEXT[v?.text_status] ?? [v?.text_status])[0]}{v?.text_source ? ` (${v.text_source.toLowerCase().replace("_", " ")})` : ""}</td></tr>
            {x.tags?.length > 0 && <tr><td>Tags</td><td>{x.tags.join(", ")}</td></tr>}
          </tbody></table>
          {x.holds.map((h: any) => <div key={h.id} className="card warn small-note">Hold: {h.reason}{h.matter ? ` (${h.matter})` : ""} — {h.placed_by}, {dateTime(h.placed_at)}</div>)}
          <div className="seg" style={{ margin: "8px 0" }}>{(["versions", "records", "access"] as const).map((t) =>
            <button key={t} className={tab === t ? "" : "secondary"} onClick={() => setTab(t)}>{t === "access" ? "who opened it" : t}</button>)}</div>
          {tab === "versions" && <>
            <table><tbody>{x.versions.map((y: any) => <tr key={y.id} className="click" onClick={() => setVer(y.version)}
              style={y.version === v.version ? { background: "var(--accent-soft)" } : undefined}>
              <td>v{y.version}</td><td className="l">{y.filename}<div className="small-note">{size(y.size)} · {y.uploaded_by}, {dateTime(y.uploaded_at)}{y.note ? ` · ${y.note}` : ""}</div></td>
              <td>{y.kept ? <a href={fileUrl(x.id, { version: y.version })} onClick={(e) => e.stopPropagation()}><Icon name="download" size={13} /></a> : <span className="small-note">destroyed</span>}</td></tr>)}</tbody></table>
            {x.status === "ACTIVE" && !x.locked && <><button className="secondary small" onClick={() => newVer.current?.click()}><Icon name="upload" size={13} /> New version</button>
              <input ref={newVer} type="file" hidden onChange={(e) => {
                const f = e.target.files?.[0]; e.target.value = ""; if (!f) return;
                const note = window.prompt("What changed in this version? (for example: signed copy)") ?? "";
                const fd = new FormData(); fd.append("file", f); fd.append("note", note);
                run(() => post(`/dms/documents/${x.id}/versions`, fd), "New version kept");
              }} /></>}
          </>}
          {tab === "records" && <>
            <table><tbody>{x.links.map((l: any) => <tr key={l.id} style={l.removed_at ? { opacity: .5 } : undefined}>
              <td className="l">{l.path ? <Link to={l.path} onClick={onClose}>{l.label} {l.record_ref}</Link> : `${l.label} ${l.record_ref}`}
                <div className="small-note">{l.role.toLowerCase()} · {l.linked_by}, {dateTime(l.linked_at)}{l.removed_at ? ` · removed by ${l.removed_by}: ${l.removed_why}` : ""}</div></td>
              <td>{!l.removed_at && !x.locked && <button className="ghost small" onClick={() => {
                const why = window.prompt("Why is the document removed from this record?"); if (!why) return;
                run(() => post(`/dms/documents/${x.id}/unlink`, { record_kind: l.record_kind, record_ref: l.record_ref, why }), "Removed from the record");
              }}>remove</button>}</td></tr>)}</tbody></table>
            {x.status !== "DISPOSED" && kinds.data && <div className="filter-row" style={{ marginTop: 6 }}>
              <select value={linkTo.record_kind} onChange={(e) => setLinkTo({ ...linkTo, record_kind: e.target.value })}><option value="">also belongs to…</option>
                {kinds.data.kinds.filter((k: any) => k.visible).map((k: any) => <option key={k.key} value={k.key}>{k.label}</option>)}</select>
              <input placeholder="reference" value={linkTo.record_ref} onChange={(e) => setLinkTo({ ...linkTo, record_ref: e.target.value })} style={{ width: 120 }} />
              <button className="secondary small" disabled={!linkTo.record_kind || !linkTo.record_ref} onClick={() => run(() => post(`/dms/documents/${x.id}/links`, { ...linkTo, role: "RELATED" }), "Linked")}>Link</button>
            </div>}
          </>}
          {tab === "access" && <table><tbody>{x.access.map((a: any, i: number) => <tr key={i}>
            <td className="small-note" style={{ whiteSpace: "nowrap" }}>{dateTime(a.at)}</td><td className="l"><b>{a.by_user}</b> {a.action.toLowerCase().replace("_", " ")}
              {a.via ? <span className="small-note"> via {a.via}</span> : null}{a.detail?.why ? <div className="small-note">{a.detail.why}</div> : null}</td></tr>)}</tbody></table>}
          {x.status !== "DISPOSED" && <div style={{ marginTop: 10 }}>
            {!edit ? <button className="ghost small" onClick={() => setEdit({ title: x.title, type: x.type, doc_date: x.doc_date ?? "", tags: (x.tags ?? []).join(", ") })}>
              <Icon name="edit" size={13} /> Edit details</button> : <div className="card">
              <label className="f">Title<input value={edit.title} onChange={(e) => setEdit({ ...edit, title: e.target.value })} /></label>
              {types.data && !x.locked && <label className="f">Type<TypePick value={edit.type} onChange={(t) => setEdit({ ...edit, type: t })} types={types.data.types} /></label>}
              <label className="f">Date on the document<input type="date" value={edit.doc_date} onChange={(e) => setEdit({ ...edit, doc_date: e.target.value })} /></label>
              <label className="f">Tags (comma separated)<input value={edit.tags} onChange={(e) => setEdit({ ...edit, tags: e.target.value })} /></label>
              <div className="modal-actions"><button className="secondary" onClick={() => setEdit(null)}>Cancel</button>
                <button onClick={() => run(() => put(`/dms/documents/${x.id}`, { ...edit, tags: edit.tags.split(",").map((t: string) => t.trim()).filter(Boolean) }), "Saved").then(() => setEdit(null))}>Save</button></div>
            </div>}
          </div>}
        </div>
      </div>
    </div>
  </div>;
}

export async function fetchKinds() { return (await get<any>("/dms/kinds")).kinds as any[]; }
export const bytes = (n: number) => n0(n);
