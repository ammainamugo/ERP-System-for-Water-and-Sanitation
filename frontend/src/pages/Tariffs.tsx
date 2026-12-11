import { useEffect, useMemo, useState } from "react";
import { del, get, post, put } from "../api";
import { ErrorBox, Loading, PageHeader, useApi } from "../components/ui";
import { kes, month, n0 } from "../format";
import { useNotify } from "../notify";

type Rates = any;
const BLOCK_KEYS = ["domestic", "commercial", "school", "default"];
const FLAT_KEYS = ["multi_dwelling", "kiosk", "bulk"];
const CAT_KEYS = ["domestic", "commercial", "school", "multi_dwelling", "kiosk", "bulk", "exhauster"];
const fmtDate = (d?: string | null) => d ? new Date(d.slice(0, 10) + "T00:00:00").toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" }) : "";
const clone = (x: any) => JSON.parse(JSON.stringify(x));
const today = () => new Date().toISOString().slice(0, 10);

export default function Tariffs() {
  const list = useApi<any>("/tariffs");
  const [sel, setSel] = useState<number | "new" | null>(null);
  const L = list.data;
  useEffect(() => {
    if (L && sel === null) setSel(L.tariffs.find((t: any) => t.in_force_today)?.id ?? L.tariffs[0]?.id ?? null);
  }, [L]);

  return (
    <>
      <PageHeader title="Tariffs"
        sub={<>Every tariff version with the date it takes effect. {L?.rule} Bills already validated keep the tariff they were checked with. A new tariff starts as a draft; once approved, its rates and date are locked.</>}
        actions={<button onClick={() => setSel("new")}>New tariff version</button>} />
      <ErrorBox error={list.error} />
      {!L ? <Loading /> : <>
        <div className="card">
          <h2>Versions</h2>
          <div className="tbl-wrap">
            <table>
              <thead><tr><th className="l">Tariff</th><th className="l">Takes effect</th><th className="l">First bills</th>
                <th className="l">Replaced on</th><th className="l">Status</th><th>Validation runs</th><th className="l">Reference</th><th></th></tr></thead>
              <tbody>
                {L.tariffs.map((t: any) => (
                  <tr key={t.id} className={sel === t.id ? "selected" : ""} onClick={() => setSel(t.id)} style={{ cursor: "pointer" }}>
                    <td className="l"><b>{t.name}</b></td>
                    <td className="l">{t.effective_from <= "2000-01-01" ? "All earlier bills" : fmtDate(t.effective_from)}</td>
                    <td className="l">{t.effective_from <= "2000-01-01" ? "–" : `${month(t.first_billing_month)} bills`}</td>
                    <td className="l">{t.status === "APPROVED" ? (t.until ? fmtDate(t.until) : "–") : ""}</td>
                    <td className="l">
                      <span className={`badge ${t.status === "APPROVED" ? "ok" : "warn"}`}>{t.status === "APPROVED" ? "Approved" : "Draft"}</span>
                      {t.in_force_today && <span className="badge info" style={{ marginLeft: 6 }}>In force today</span>}
                      {t.status === "APPROVED" && t.effective_from > today() && <span className="badge info" style={{ marginLeft: 6 }}>Upcoming</span>}
                    </td>
                    <td>{n0(t.runs)}</td>
                    <td className="l">{t.reference}</td>
                    <td className="l"><button className="ghost small">Open</button></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
        {sel !== null && <Editor key={String(sel)} id={sel} all={L.tariffs} labels={L.labels} known={L.known_categories}
          onSaved={(id) => { list.reload(); setSel(id); }} onDeleted={() => { list.reload(); setSel(null); }} />}
        <Calculator tariffs={L.tariffs} />
      </>}
    </>
  );
}

function Editor({ id, all, labels, known, onSaved, onDeleted }: {
  id: number | "new"; all: any[]; labels: any; known: string[]; onSaved: (id: number) => void; onDeleted: () => void;
}) {
  const notify = useNotify();
  const isNew = id === "new";
  const [t, setT] = useState<any>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [copyFrom, setCopyFrom] = useState<number | null>(null);

  useEffect(() => {
    (async () => {
      try {
        if (isNew) {
          const src = all.find((x) => x.in_force_today) ?? all[0];
          const s = src ? await get(`/tariffs/${src.id}`) : { rates: await get("/tariffs-default") };
          setCopyFrom(src?.id ?? null);
          setT({ name: "", effective_from: "", reference: "", notes: "", status: "DRAFT", rates: clone(s.rates) });
        } else setT(await get(`/tariffs/${id}`));
      } catch (e: any) { setErr(e.message); }
    })();
  }, [id]);

  // the version this one replaces, to show what changed
  const prevId = useMemo(() => {
    if (!t) return null;
    const ap = all.filter((x) => x.status === "APPROVED" && x.id !== id && (!t.effective_from || x.effective_from < t.effective_from))
      .sort((a, b) => a.effective_from.localeCompare(b.effective_from));
    return ap.length ? ap[ap.length - 1].id : null;
  }, [t?.effective_from, all]);
  const prev = useApi<any>(prevId ? `/tariffs/${prevId}` : null, [prevId]);
  const P = prev.data?.rates;

  if (err && !t) return <ErrorBox error={err} />;
  if (!t) return <Loading />;
  const locked = t.status === "APPROVED";
  const R: Rates = t.rates;
  const setR = (fn: (r: Rates) => void) => { const r = clone(R); fn(r); setT({ ...t, rates: r }); };
  const was = (cur: any, old: any, f = (v: any) => String(v)) =>
    P && old !== undefined && String(old) !== String(cur) ? <span className="was">was {old === null ? "–" : f(old)}</span> : null;

  const save = async () => {
    setBusy(true); setErr(null);
    try {
      const body = { name: t.name, effective_from: t.effective_from, reference: t.reference, notes: t.notes, ...(locked ? {} : { rates: R }) };
      const r = isNew ? await post("/tariffs", body) : await put(`/tariffs/${id}`, body);
      notify({ tone: "success", title: isNew ? "Draft tariff created" : "Tariff saved", text: r.name });
      onSaved(r.id);
    } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  };
  const act = async (what: "approve" | "withdraw" | "delete") => {
    const msg = {
      approve: `Approve "${t.name}"? From then on, bills for ${month(t.effective_from.slice(0, 7) + "-01")} onwards are checked against it, and its rates and date are locked.`,
      withdraw: `Withdraw approval of "${t.name}"? It goes back to draft and stops being used.`,
      delete: `Delete the draft "${t.name}"?`,
    }[what];
    if (!window.confirm(msg)) return;
    setBusy(true); setErr(null);
    try {
      if (what === "delete") { await del(`/tariffs/${id}`); notify({ tone: "success", title: "Draft deleted" }); onDeleted(); return; }
      const r = await post(`/tariffs/${id}/${what}`);
      notify({ tone: "success", title: what === "approve" ? "Tariff approved" : "Approval withdrawn",
        text: what === "approve" ? `Used for bills from ${month(r.first_billing_month)}. Re-run the pre-billing validation if that month is already loaded.` : r.name,
        link: what === "approve" ? ["/validation", "Open validation"] : undefined });
      onSaved(r.id);
    } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  };
  const num = (v: any) => (v === "" || v === null ? null : Number(v));

  return (
    <div className="card tariff-editor">
      <div className="toolbar" style={{ marginBottom: 12 }}>
        <h2 style={{ margin: 0, flex: 1 }}>{isNew ? "New tariff version" : t.name}
          {!isNew && <span className={`badge ${locked ? "ok" : "warn"}`} style={{ marginLeft: 10 }}>{locked ? "Approved · locked" : "Draft"}</span>}</h2>
        {!locked && <button onClick={save} disabled={busy}>{isNew ? "Create draft" : "Save draft"}</button>}
        {locked && <button className="secondary" onClick={save} disabled={busy}>Save name & notes</button>}
        {!isNew && !locked && <button className="secondary" onClick={() => act("approve")} disabled={busy}>Approve</button>}
        {!isNew && locked && <button className="ghost" onClick={() => act("withdraw")} disabled={busy}>Withdraw approval</button>}
        {!isNew && !locked && <button className="ghost danger" onClick={() => act("delete")} disabled={busy}>Delete</button>}
      </div>
      {!isNew && (t.drafted_by || t.approved_by) && <div className="small-note" style={{ margin: "-6px 0 12px" }}>
        {t.drafted_by && <>Drafted (last changed) by <b>{t.drafted_by}</b></>}{t.drafted_by && t.approved_by && " · "}
        {t.approved_by ? <>approved by <b>{t.approved_by}</b></> : !locked && " — another person approves it"}</div>}
      {isNew && copyFrom && <div className="info" style={{ marginBottom: 12 }}>The rates below start as a copy of the tariff in force today. Change what the new tariff changes, then create the draft.</div>}
      {locked && <div className="info" style={{ marginBottom: 12 }}>This tariff is approved, so its rates and effective date are locked. To change rates, create a new version with the date the change takes effect.{t.runs ? ` It was used by ${t.runs} validation run(s).` : ""}</div>}
      <ErrorBox error={err} />
      <div className="form-grid">
        <label className="f"><span>Name *</span><input value={t.name} onChange={(e) => setT({ ...t, name: e.target.value })} placeholder="e.g. 2027 tariff review" /></label>
        <label className="f"><span>Takes effect on *</span><input type="date" value={t.effective_from?.slice(0, 10) ?? ""} disabled={locked}
          onChange={(e) => setT({ ...t, effective_from: e.target.value })} />
          {t.effective_from && <small className="muted">First used for the {month(t.effective_from.slice(0, 7) + "-01")} bills</small>}</label>
        <label className="f"><span>Approval reference</span><input value={t.reference ?? ""} onChange={(e) => setT({ ...t, reference: e.target.value })} placeholder="Gazette notice / board minute" /></label>
        <label className="f wide"><span>Notes</span><input value={t.notes ?? ""} onChange={(e) => setT({ ...t, notes: e.target.value })} /></label>
      </div>
      {P && !locked && <div className="muted" style={{ fontSize: 12.5, margin: "10px 0 0" }}>Changes against “{prev.data.name}” are marked “was …”.</div>}

      <h3>Graduated water rates (KES per m³)</h3>
      <div className="blocks-grid">
        {BLOCK_KEYS.map((k) => {
          let from = 0;
          return (
            <div key={k} className="block-card">
              <b>{labels.blocks[k]}</b>
              <table className="mini">
                <thead><tr><th className="l">From m³</th><th className="l">Block size m³</th><th className="l">KES / m³</th><th></th></tr></thead>
                <tbody>
                  {R.blocks[k].map((row: any[], i: number) => {
                    const start = from; const last = i === R.blocks[k].length - 1;
                    if (row[0] !== null && row[0] !== "") from += Number(row[0]);
                    const old = P?.blocks?.[k]?.[i];
                    return (
                      <tr key={i}>
                        <td className="l">{n0(start)}{last ? "+" : ""}</td>
                        <td className="l">{last ? <span className="muted">and above</span> :
                          <input type="number" min={0} value={row[0] ?? ""} disabled={locked} onChange={(e) => setR((r) => { r.blocks[k][i][0] = num(e.target.value); })} />}
                          {!last && was(row[0], old?.[0])}</td>
                        <td className="l"><input type="number" min={0} step="0.01" value={row[1] ?? ""} disabled={locked}
                          onChange={(e) => setR((r) => { r.blocks[k][i][1] = num(e.target.value); })} />{was(row[1], old?.[1])}</td>
                        <td>{!locked && R.blocks[k].length > 1 && <button className="ghost small" title="Remove block"
                          onClick={() => setR((r) => { r.blocks[k].splice(i, 1); r.blocks[k][r.blocks[k].length - 1][0] = null; })}>✕</button>}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
              {!locked && <button className="ghost small" onClick={() => setR((r) => {
                const b = r.blocks[k]; const lastRate = b[b.length - 1][1];
                b[b.length - 1][0] = 50; b.push([null, lastRate]);
              })}>+ Add block</button>}
            </div>
          );
        })}
      </div>

      <h3>Flat rates and other charges</h3>
      <div className="form-grid">
        {FLAT_KEYS.map((k) => (
          <label key={k} className="f"><span>{labels.flat[k]} (KES per m³)</span>
            <input type="number" step="0.01" value={R.flat[k] ?? ""} disabled={locked} onChange={(e) => setR((r) => { r.flat[k] = num(e.target.value); })} />
            {was(R.flat[k], P?.flat?.[k])}</label>
        ))}
        <label className="f"><span>Sewer volume (% of water volume)</span>
          <input type="number" step="0.1" value={R.sewer_ratio === null ? "" : +(R.sewer_ratio * 100).toFixed(4)} disabled={locked}
            onChange={(e) => setR((r) => { r.sewer_ratio = e.target.value === "" ? null : Number(e.target.value) / 100; })} />
          {was(R.sewer_ratio, P?.sewer_ratio, (v) => `${+(v * 100).toFixed(4)}%`)}</label>
        <label className="f"><span>Sanitation levy (% of water bill)</span>
          <input type="number" step="0.1" value={R.sanitation_levy_rate === null ? "" : +(R.sanitation_levy_rate * 100).toFixed(4)} disabled={locked}
            onChange={(e) => setR((r) => { r.sanitation_levy_rate = e.target.value === "" ? null : Number(e.target.value) / 100; })} />
          {was(R.sanitation_levy_rate, P?.sanitation_levy_rate, (v) => `${+(v * 100).toFixed(4)}%`)}</label>
        <label className="f"><span>Sewer-only, per house (KES)</span>
          <input type="number" step="0.01" value={R.sewer_per_house ?? ""} disabled={locked} onChange={(e) => setR((r) => { r.sewer_per_house = num(e.target.value); })} />
          {was(R.sewer_per_house, P?.sewer_per_house)}</label>
        <label className="f"><span>Domestic sewer, no billable volume (KES)</span>
          <input type="number" step="0.01" value={R.sewer_flat_zero_cons ?? ""} disabled={locked} onChange={(e) => setR((r) => { r.sewer_flat_zero_cons = num(e.target.value); })} />
          {was(R.sewer_flat_zero_cons, P?.sewer_flat_zero_cons)}</label>
        <label className="f"><span>Exhauster charge (KES)</span>
          <input type="number" step="0.01" value={R.exhauster_charge ?? ""} disabled={locked} onChange={(e) => setR((r) => { r.exhauster_charge = num(e.target.value); })} />
          {was(R.exhauster_charge, P?.exhauster_charge)}</label>
      </div>

      <h3>Which customer categories each rate applies to</h3>
      <div className="muted" style={{ fontSize: 12.5, marginBottom: 8 }}>Categories exactly as they appear in the billing listing. A category not listed anywhere is charged the “All other categories” rates.</div>
      <div className="cat-grid">
        {CAT_KEYS.map((k) => (
          <div key={k} className="cat-row">
            <span className="cat-label">{labels.categories[k]}</span>
            <div className="chips">
              {R.categories[k].map((c: string) => (
                <span key={c} className="chip on">{c}{!locked && <button className="chip-x" onClick={() => setR((r) => { r.categories[k] = r.categories[k].filter((x: string) => x !== c); })}>✕</button>}</span>
              ))}
              {!locked && <select value="" onChange={(e) => e.target.value && setR((r) => {
                CAT_KEYS.forEach((o) => { r.categories[o] = r.categories[o].filter((x: string) => x !== e.target.value); });
                r.categories[k].push(e.target.value);
              })}>
                <option value="">+ add category…</option>
                {known.filter((c) => !R.categories[k].includes(c)).map((c) => <option key={c} value={c}>{c}</option>)}
              </select>}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}

function Calculator({ tariffs }: { tariffs: any[] }) {
  const [cat, setCat] = useState("Residential(individual)");
  const [m3, setM3] = useState("20");
  const [svc, setSvc] = useState("WATER_AND_SEWER");
  const ids = tariffs.map((t) => t.id).join(",");
  const r = useApi<any[]>(m3 !== "" ? `/tariffs-calc?category=${encodeURIComponent(cat)}&m3=${m3}&service=${svc}&ids=${ids}` : null, [cat, m3, svc, ids]);
  return (
    <div className="card">
      <h2>Bill calculator</h2>
      <div className="muted" style={{ fontSize: 12.5, marginBottom: 10 }}>What a bill comes to under each tariff version, to check a new tariff before approving it.</div>
      <div className="filter-row">
        <label className="f">Category<select value={cat} onChange={(e) => setCat(e.target.value)}>
          {["Residential(individual)", "COMMERCIAL/INDUSTRIA", "GOVERNMENT", "SCHOOLS < 600 M3 PER", "MULTI DWELLING UNITS", "WATER KIOSKS", "BULK WATER ACCOUNT", "Other"].map((c) => <option key={c}>{c}</option>)}
        </select></label>
        <label className="f">Water used (m³)<input type="number" min={0} value={m3} onChange={(e) => setM3(e.target.value)} style={{ width: 110 }} /></label>
        <label className="f">Service<select value={svc} onChange={(e) => setSvc(e.target.value)}>
          <option value="WATER_AND_SEWER">Water and sewer</option><option value="WATER_ONLY">Water only</option></select></label>
      </div>
      {r.data && <div className="tbl-wrap" style={{ marginTop: 12 }}><table>
        <thead><tr><th className="l">Tariff</th><th>Water</th><th>Sewer</th><th>Levy</th><th>Total</th></tr></thead>
        <tbody>{r.data.map((x) => <tr key={x.id}><td className="l">{x.tariff}</td><td>{kes(x.water)}</td><td>{kes(x.sewer)}</td><td>{kes(x.levy)}</td><td><b>{kes(x.total)}</b></td></tr>)}</tbody>
      </table></div>}
    </div>
  );
}
