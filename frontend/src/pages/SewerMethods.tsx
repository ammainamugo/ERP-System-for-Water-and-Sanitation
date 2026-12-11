import { useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { del, download, get, post, put, qs } from "../api";
import { ErrorBox, Loading, PageHeader, useApi } from "../components/ui";
import { month, n0 } from "../format";
import { Icon } from "../icons";
import { useNotify } from "../notify";

const METHOD_HELP: Record<string, string> = {
  HOUSES: "Sewer = number of houses × the tariff's per-house charge.",
  AVERAGE: "Sewer = the tariff applied to the listing's consumption × the sewer-volume percentage.",
  ESTIMATE: "Treated like AVERAGE: the tariff applied to the listing's consumption × the sewer-volume percentage.",
  ACTUAL: "Sewer = the tariff applied to the meter difference (current − previous reading) × the sewer-volume percentage.",
  "NO BILL - INACTIVE ACCOUNT": "Not billed while the account is inactive. If the account becomes active it is billed by the default rule (consumption × sewer-volume percentage), so change the method then.",
};
const LABEL: Record<string, string> = { "NO BILL - INACTIVE ACCOUNT": "No bill – inactive" };
const KIND: Record<string, string> = {
  missing: "Not in register", not_in_listing: "Not in listing", not_sewer_only: "Not sewer-only",
  no_bill_active: "Active but 'No bill'", bill_inactive: "Inactive but billed", no_houses: "No houses", status_differs: "Status differs",
};
const PAGE = 50;

export default function SewerMethods() {
  const notify = useNotify();
  const [q, setQ] = useState("");
  const [method, setMethod] = useState("");
  const query = qs({ q, method });
  const data = useApi<any>(`/sewer-methods?${query}`, [query]);
  const [form, setForm] = useState<any | null>(null);
  const [page, setPage] = useState(0);
  const [dirty, setDirty] = useState(false);
  const [showIssues, setShowIssues] = useState(false);
  const [sort, setSort] = useState<[string, boolean]>(["acc_no", false]);
  const d = data.data;

  const rows = useMemo(() => {
    if (!d) return [];
    const [k, desc] = sort;
    return [...d.rows].sort((a, b) => {
      const x = a[k] ?? "", y = b[k] ?? "";
      const c = typeof x === "number" && typeof y === "number" ? x - y : String(x).localeCompare(String(y));
      return desc ? -c : c;
    });
  }, [d, sort]);
  const issuesBy = useMemo(() => {
    const m: Record<string, any[]> = {};
    (d?.issues ?? []).forEach((i: any) => (m[i.acc_no] ??= []).push(i));
    return m;
  }, [d]);
  const shown = rows.slice(page * PAGE, (page + 1) * PAGE);
  const th = (k: string, l: string, cls = "l") => (
    <th className={`sortable ${cls}`} onClick={() => setSort([k, sort[0] === k ? !sort[1] : false])}>{l}{sort[0] === k ? (sort[1] ? " ▾" : " ▴") : ""}</th>);

  const changed = (title: string, text?: string) => {
    notify({ tone: "success", title, text });
    setDirty(true); data.reload();
  };
  const remove = async (acc: string) => {
    if (!window.confirm(`Remove account ${acc} from the sewer billing method register?\n\nIf it is a sewer-only account it will then be billed by houses by default.`)) return;
    try { await del(`/sewer-methods/${acc}`); changed(`Account ${acc} removed from the register`); }
    catch (e: any) { notify({ tone: "error", title: "Could not remove", text: e.message }); }
  };
  const revalidate = async () => {
    try {
      const r = await post("/sewer-methods/revalidate");
      setDirty(false);
      notify({ tone: "success", title: `Validation re-run for ${month(r.period)}`, text: "Results use the register and tariff as they are now.",
        link: [`/validation/${r.run_id}`, "Open the results"] });
    } catch (e: any) { notify({ tone: "error", title: "Validation not run", text: e.message }); }
  };

  return (
    <>
      <PageHeader title="Sewer billing"
        sub="How each sewer-only account is billed; read by the pre-billing checks."
        actions={<>
          <button className="secondary" onClick={() => download("/sewer-methods/export")}><Icon name="upload" size={15} /> Export CSV</button>
          <ImportButton onDone={(r) => changed(`Register imported (${r.mode})`, `${n0(r.rows)} rows in the file; the register now has ${n0(r.register)} accounts.`)} />
          <button onClick={() => setForm({})}>Add account</button>
        </>} />

      {dirty && d?.listing?.stage === "PRE" && (
        <div className="info banner">
          <span>The register changed. Re-run the {month(d.listing.period)} pre-billing validation to apply it.</span>
          <button className="small" onClick={revalidate}>Re-run validation</button>
          <button className="ghost small" onClick={() => setDirty(false)}>Later</button>
        </div>
      )}
      <ErrorBox error={data.error} />
      {!d ? <Loading /> : <>
        <div className="card">
          <div className="toolbar">
            <input type="search" placeholder="Search account or customer…" value={q} onChange={(e) => { setQ(e.target.value); setPage(0); }} style={{ width: 260 }} />
            <div className="chips" style={{ margin: 0 }}>
              <button className={`chip ${!method ? "on" : ""}`} onClick={() => { setMethod(""); setPage(0); }}>All</button>
              {d.counts.map((c: any) => (
                <button key={c.m} className={`chip ${method === c.m ? "on" : ""}`} onClick={() => { setMethod(c.m); setPage(0); }}>
                  {LABEL[c.m] ?? c.m} · {c.n}</button>
              ))}
            </div>
            <span className="spacer" />
            {d.issues.length > 0 && <button className={`chip warn ${showIssues ? "on" : ""}`} onClick={() => setShowIssues(!showIssues)}>
              <Icon name="alert" size={13} /> {d.issues.length} to check against the {month(d.listing.period)} listing</button>}
          </div>

          {showIssues && (
            <div className="issues">
              {d.issues.map((i: any, n: number) => (
                <div key={n} className="issue">
                  <span className="badge warn">{KIND[i.kind] ?? i.kind}</span>
                  <Link to={`/account/${i.acc_no}`}>{i.acc_no}</Link> <span className="muted">{i.customer_name}</span>
                  <span className="issue-text">{i.text}</span>
                  {i.in_register ? <button className="ghost small" onClick={() => setForm(d.rows.find((r: any) => r.acc_no === i.acc_no) ?? { acc_no: i.acc_no })}>Edit</button>
                    : <button className="ghost small" onClick={() => setForm({ acc_no: i.acc_no, _lookup: true })}>Add</button>}
                </div>
              ))}
            </div>
          )}

          <div className="tbl-wrap" style={{ maxHeight: "62vh", marginTop: 12 }}>
            <table>
              <thead><tr>
                {th("acc_no", "Account")}{th("customer_name", "Customer")}{th("category", "Category")}
                {th("acc_status", "Status (register)")}{th("listing_status", "Status (listing)")}
                {th("billing_method", "Billing method")}{th("houses", "Houses", "")}{th("consumption", "Consumption", "")}
                {th("volume", "Volume", "")}{th("reading", "Reading")}{th("updated_at", "Last changed")}<th></th>
              </tr></thead>
              <tbody>
                {shown.map((r: any) => (
                  <tr key={r.acc_no}>
                    <td className="l"><Link to={`/account/${r.acc_no}`}>{r.acc_no}</Link>
                      {issuesBy[r.acc_no] && <span className="dot-warn" title={issuesBy[r.acc_no].map((i) => i.text).join("\n")}>!</span>}</td>
                    <td className="l" title={r.customer_name}>{String(r.customer_name ?? "").slice(0, 28)}</td>
                    <td className="l">{r.category}</td>
                    <td className="l">{r.acc_status}</td>
                    <td className={`l ${r.listing_status && r.acc_status && r.listing_status !== r.acc_status ? "warn-text" : ""}`}>{r.listing_status}</td>
                    <td className="l"><span className={`method m-${String(r.billing_method).split(" ")[0].toLowerCase()}`}>{LABEL[r.billing_method] ?? r.billing_method}</span></td>
                    <td>{r.houses ?? ""}</td><td>{r.consumption ?? ""}</td><td>{r.volume ?? ""}</td>
                    <td className="l">{r.reading}</td>
                    <td className="l muted">{r.updated_at ? new Date(r.updated_at).toLocaleDateString("en-GB") : ""}</td>
                    <td className="l nowrap">
                      <button className="ghost small" onClick={() => setForm(r)}>Edit</button>
                      <button className="ghost small danger" onClick={() => remove(r.acc_no)}>Delete</button>
                    </td>
                  </tr>
                ))}
                {!shown.length && <tr><td className="l muted" colSpan={12}>No accounts match.</td></tr>}
              </tbody>
            </table>
          </div>
          {rows.length > PAGE && (
            <div className="pager">
              {n0(page * PAGE + 1)}–{n0(Math.min(rows.length, (page + 1) * PAGE))} of {n0(rows.length)}
              <button className="secondary small" disabled={page === 0} onClick={() => setPage(page - 1)}>Previous</button>
              <button className="secondary small" disabled={(page + 1) * PAGE >= rows.length} onClick={() => setPage(page + 1)}>Next</button>
            </div>
          )}
        </div>

        <div className="card">
          <h2>How each method is billed</h2>
          <table className="mini"><tbody>
            {d.methods.map((m: string) => <tr key={m}><td className="l" style={{ width: 200 }}><span className={`method m-${m.split(" ")[0].toLowerCase()}`}>{LABEL[m] ?? m}</span></td><td className="l">{METHOD_HELP[m]}</td></tr>)}
          </tbody></table>
          <div className="muted" style={{ fontSize: 12.5, marginTop: 8 }}>A sewer-only account missing from the register is billed by its number of houses. Rates (per-house charge, sewer-volume percentage) come from the tariff in force for the billing month (System → Tariffs).</div>
        </div>
      </>}

      {form && <MethodForm initial={form} methods={d?.methods ?? []} onClose={() => setForm(null)}
        onSaved={(acc, isNew) => { setForm(null); changed(isNew ? `Account ${acc} added` : `Account ${acc} updated`); }} />}
    </>
  );
}

function ImportButton({ onDone }: { onDone: (r: any) => void }) {
  const notify = useNotify();
  const ref = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  const pick = async (f: File | undefined) => {
    if (!f) return;
    const replace = window.confirm(`Import ${f.name}\n\nOK = REPLACE the whole register with this file.\nCancel = MERGE: add or update the accounts in the file and keep all others.`);
    const fd = new FormData();
    fd.append("file", f); fd.append("mode", replace ? "replace" : "merge");
    setBusy(true);
    try { onDone(await post("/sewer-methods/import", fd)); }
    catch (e: any) { notify({ tone: "error", title: "Import failed", text: e.message }); }
    finally { setBusy(false); if (ref.current) ref.current.value = ""; }
  };
  return <>
    <input ref={ref} type="file" accept=".csv,.xlsx,.xls" hidden onChange={(e) => pick(e.target.files?.[0])} />
    <button className="secondary" disabled={busy} onClick={() => ref.current?.click()}>{busy ? "Importing…" : "Import file"}</button>
  </>;
}

const FIELDS: [string, string, "text" | "number"][] = [
  ["houses", "Number of houses", "number"], ["consumption", "Consumption (m³)", "number"], ["volume", "Volume (m³)", "number"],
  ["reading", "Reading type", "text"], ["category", "Category", "text"], ["acc_status", "Account status", "text"],
  ["service", "Service", "text"], ["cur_rdg", "Current reading", "number"], ["prev_rdg", "Previous reading", "number"],
];

function MethodForm({ initial, methods, onClose, onSaved }: { initial: any; methods: string[]; onClose: () => void; onSaved: (acc: string, isNew: boolean) => void }) {
  const isNew = !initial.billing_method;
  const [v, setV] = useState<any>({ service: "SEWER_ONLY", reading: "ESTIMATE", ...initial });
  const [err, setErr] = useState<string | null>(null);
  const [info, setInfo] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const lookup = async (acc = v.acc_no) => {
    if (!acc) return;
    setErr(null); setInfo(null);
    try {
      const r = await get(`/sewer-methods/lookup/${encodeURIComponent(acc)}`);
      if (r.existing && isNew) { setErr(`Account ${acc} is already in the register (method ${r.existing.billing_method}); edit it instead.`); return; }
      const l = r.listing;
      if (l) {
        setV((x: any) => ({ ...x, category: l.category, acc_status: l.acc_status, service: l.service,
          cur_rdg: l.cur_rdg, prev_rdg: l.prev_rdg, houses: x.houses ?? l.households }));
        setInfo(`${l.customer_name} · ${l.category} · ${l.acc_status} · ${l.service}` +
          (l.service !== "SEWER_ONLY" ? " — note: the register is only used for SEWER_ONLY accounts." : ""));
      }
    } catch (e: any) { setErr(e.message); }
  };
  useEffect(() => { if (initial._lookup) lookup(initial.acc_no); }, []);
  const save = async () => {
    setBusy(true); setErr(null);
    try {
      const body = { ...v };
      if (isNew) await post("/sewer-methods", body); else await put(`/sewer-methods/${v.acc_no}`, body);
      onSaved(v.acc_no, isNew);
    } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  };
  const m = String(v.billing_method ?? "").toUpperCase();
  return (
    <div className="modal-back" onClick={onClose}>
      <div className="modal" onClick={(e) => e.stopPropagation()}>
        <h2><span style={{ flex: 1 }}>{isNew ? "Add account to the register" : `Edit ${v.acc_no}`}</span>
          <button className="ghost" onClick={onClose}>Close</button></h2>
        <ErrorBox error={err} />
        {info && <div className="info" style={{ marginBottom: 10 }}>{info}</div>}
        <div className="form-grid">
          <label className="f"><span>Account number <span style={{ color: "var(--bad)" }}>*</span></span>
            <div style={{ display: "flex", gap: 6 }}>
              <input value={v.acc_no ?? ""} disabled={!isNew} onChange={(e) => setV({ ...v, acc_no: e.target.value })}
                onBlur={() => isNew && lookup()} style={{ flex: 1 }} />
              {isNew && <button type="button" className="secondary small" onClick={() => lookup()}>Look up</button>}
            </div></label>
          <label className="f"><span>Billing method <span style={{ color: "var(--bad)" }}>*</span></span>
            <select value={m} onChange={(e) => setV({ ...v, billing_method: e.target.value })}>
              <option value="">Choose…</option>
              {methods.map((x) => <option key={x} value={x}>{LABEL[x] ?? x}</option>)}
            </select></label>
          {m && <div className="muted wide" style={{ fontSize: 12.5 }}>{METHOD_HELP[m]}</div>}
          {FIELDS.map(([k, l, type]) => (
            <label key={k} className="f"><span>{l}{k === "houses" && m === "HOUSES" && <span style={{ color: "var(--bad)" }}> *</span>}</span>
              <input type={type} value={v[k] ?? ""} onChange={(e) => setV({ ...v, [k]: e.target.value })} /></label>
          ))}
        </div>
        <div style={{ display: "flex", gap: 8, justifyContent: "flex-end", marginTop: 16 }}>
          <button className="ghost" onClick={onClose}>Cancel</button>
          <button onClick={save} disabled={busy || !v.acc_no || !m}>{busy ? "Saving…" : "Save"}</button>
        </div>
      </div>
    </div>
  );
}
