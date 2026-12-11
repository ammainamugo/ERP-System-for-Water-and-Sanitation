import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { get, post } from "../api";
import { ErrorBox, Loading } from "./ui";
import { month, n0, n2 } from "../format";
import { Icon } from "../icons";
import { useNotify } from "../notify";

export const flagName = (f: string) => f.replace(/_/g, " ").toLowerCase();
export const reviewer = {
  get: () => { try { return localStorage.getItem("reviewer") ?? ""; } catch { return ""; } },
  set: (v: string) => { try { localStorage.setItem("reviewer", v); } catch { /* ignore */ } },
};

/** Review one flagged account: see why it was flagged, then reconcile it, mark it to fix, or reopen it. */
export default function ReviewPanel({ runId, acc, onClose, onSaved }: { runId: number; acc: string; onClose: () => void; onSaved: () => void }) {
  const notify = useNotify();
  const [ctx, setCtx] = useState<any>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [f, setF] = useState<any>({ status: "RECONCILED", reason: "", comment: "", corrected_volume: "", reviewed_by: reviewer.get() });

  useEffect(() => {
    get(`/validation/runs/${runId}/accounts/${encodeURIComponent(acc)}/review`).then((c) => {
      setCtx(c);
      const x = c.result;
      if (x.review_status) setF({ status: x.review_status, reason: x.review_reason ?? "", comment: x.review_comment ?? "",
        corrected_volume: x.corrected_volume ?? "", reviewed_by: x.reviewed_by ?? reviewer.get() });
      else if (c.suggestion) setF((v: any) => ({ ...v, reason: c.suggestion.reason, corrected_volume: c.suggestion.volume ?? "" }));
    }).catch((e) => setErr(e.message));
    const k = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    document.addEventListener("keydown", k);
    return () => document.removeEventListener("keydown", k);
  }, [runId, acc]);

  const save = async () => {
    setBusy(true); setErr(null);
    try {
      reviewer.set(f.reviewed_by);
      await post(`/validation/runs/${runId}/reviews`, { accs: [acc], ...f });
      notify({ tone: "success", title: f.status === "RECONCILED" ? `Account ${acc} reconciled` : `Account ${acc} marked to be corrected`,
        text: f.corrected_volume !== "" ? `Volume billed set to ${f.corrected_volume} m³ in the reports (listing showed ${n0(ctx.result.original_volume ?? ctx.result.water_billed)}).` : f.reason });
      onSaved();
    } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  };
  const reopen = async () => {
    if (!window.confirm(`Reopen account ${acc}? Its flags count as open again${ctx.result.corrected_volume !== null ? " and the listing's original volume is restored" : ""}.`)) return;
    setBusy(true);
    try { await post(`/validation/runs/${runId}/reviews/reopen`, { accs: [acc], reviewed_by: f.reviewed_by }); notify({ tone: "info", title: `Account ${acc} reopened` }); onSaved(); }
    catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  };

  const x = ctx?.result;
  const listingVol = x ? (x.original_volume ?? x.water_billed) : null;
  return (
    <div className="modal-back" onClick={onClose}>
      <div className="modal wide review" onClick={(e) => e.stopPropagation()} role="dialog" aria-modal="true">
        <div className="modal-head">
          <div style={{ flex: 1 }}>
            <h2 style={{ margin: 0 }}>Review account <Link to={`/account/${acc}`}>{acc}</Link> {x && <span className="muted" style={{ fontWeight: 400 }}>· {x.customer_name}</span>}</h2>
            {x && <div className="muted" style={{ marginTop: 4 }}>{x.zone} · {x.route} · {x.category} · {x.service?.replace(/_/g, " ").toLowerCase()} · {x.acc_status}</div>}
          </div>
          <button className="ghost" onClick={onClose} aria-label="Close"><Icon name="x" size={18} /></button>
        </div>
        <ErrorBox error={err} />
        {!ctx ? <Loading /> : <>
          <div className="review-flags">
            {x.flags.length === 0 ? <span className="muted">No flags on this account.</span> : x.flags.map((fl: string) => {
              const open = x.open_flags.includes(fl);
              return <span key={fl} className={`flag ${open ? (ctx.flag_labels[fl] && /MISMATCH/.test(fl) ? "f-bad" : "f-warn") : x.review_status === "TO_FIX" ? "f-fix" : "f-ok"}`}
                title={ctx.flag_labels[fl]}>{open ? "" : x.review_status === "TO_FIX" ? "⚑ " : "✓ "}{flagName(fl)}<small>{ctx.flag_labels[fl]}</small></span>;
            })}
          </div>

          {ctx.suggestion && (
            <div className="suggest">
              <Icon name="info" size={18} />
              <div style={{ flex: 1 }}><b>{({ METER_RESET: "Looks like a new or reset meter", METER_ROLLOVER: "Looks like the meter rolled over", NEGATIVE_VOLUME: "Volume billed is negative in the listing" } as any)[ctx.suggestion.kind]}.</b> {ctx.suggestion.text}
                {ctx.suggestion.volume !== null && <> The listing's volume billed of <b>{n0(listingVol)} m³</b> distorts the consumption totals; reconciling with a corrected volume of <b>{n0(ctx.suggestion.volume)} m³</b> fixes them.</>}</div>
              <button className="secondary small" onClick={() => setF({ ...f, status: "RECONCILED", reason: ctx.suggestion.reason, corrected_volume: ctx.suggestion.volume ?? "" })}>Use this</button>
            </div>
          )}

          <h3 className="rv-h">Last 6 months</h3>
          <div className="tbl-wrap">
            <table className="grouped hist">
              <thead><tr><th className="l">Month</th><th className="l">Listing</th><th className="l">Status</th><th className="l">Meter no</th>
                <th className="g-read">Previous rdg</th><th className="g-read">Current rdg</th><th className="g-read">Consumption</th><th className="g-vol">Volume billed</th>
                <th className="g-water">Water bill</th><th className="l g-read">Reading</th><th className="l g-read">Exempt type</th></tr></thead>
              <tbody>
                {ctx.history.map((h: any, i: number) => {
                  const older = ctx.history.slice(i + 1).find((o: any) => o.stage === "POSTED");
                  const brk = older && h.prev_rdg !== null && older.cur_rdg !== null && Math.abs(h.prev_rdg - older.cur_rdg) > 0.5;
                  const meterChg = older && older.meter_no !== h.meter_no;
                  return (
                    <tr key={h.period + h.stage} className={i === 0 ? "this" : ""}>
                      <td className="l">{month(h.period)}</td><td className="l">{h.stage === "PRE" ? "pre-billing" : "posted"}</td>
                      <td className="l">{h.acc_status}</td><td className={`l ${meterChg ? "diff-cell" : ""}`} title={meterChg ? `Changed from ${older.meter_no}` : ""}>{h.meter_no}</td>
                      <td className={brk ? "diff-cell" : ""} title={brk ? `Last month ended at ${n0(older.cur_rdg)}` : ""}>{n0(h.prev_rdg)}</td>
                      <td>{n0(h.cur_rdg)}</td><td>{n2(h.consp)}</td>
                      <td className={h.water_billed < 0 ? "bad-cell" : ""}>{n2(h.water_billed)}{i === 0 && x.corrected_volume !== null && <small className="was-small">listing: {n0(x.original_volume)}</small>}</td>
                      <td>{n2(h.water)}</td><td className="l">{h.reading}</td><td className="l">{h.exempt_type}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          <div className="rv-compare muted">
            This month: water billed {n2(x.water)} vs tariff {n2(x.computed_water)} {x.water_match ? "✓" : "✗"} · sewer {n2(x.sewer)} vs rules {n2(x.computed_sewer)} {x.sewer_match ? "✓" : "✗"} ·
            levy {n2(x.sanitation_levy)} vs {n2(x.computed_levy)} {x.levy_match ? "✓" : "✗"} · rule: {x.billing_note}
          </div>
          {(x.register_method || x.prev_sewer > 0) && String(x.service).includes("SEWE") && (
            <div className="rv-compare muted">
              Sewer: last month {n2(x.prev_sewer)} · this month {n2(x.sewer)}
              {x.register_method && <> · register: {x.register_method} {x.register_method === "HOUSES" ? `${n2(x.register_volume)} houses` : `${n2(x.register_volume)} m³`}
                {x.register_sewer !== null && x.register_sewer !== undefined && <> → expected sewer bill <b>{n2(x.register_sewer)}</b></>}</>}
            </div>)}

          <h3 className="rv-h">Outcome</h3>
          <div className="seg-cards">
            <label className={`seg-card ${f.status === "RECONCILED" ? "on ok" : ""}`}>
              <input type="radio" checked={f.status === "RECONCILED"} onChange={() => setF({ ...f, status: "RECONCILED" })} />
              <b>✓ Reconciled – OK</b><span>Checked and explained; the bill stands. The flags stop counting as open.</span></label>
            <label className={`seg-card ${f.status === "TO_FIX" ? "on fix" : ""}`}>
              <input type="radio" checked={f.status === "TO_FIX"} onChange={() => setF({ ...f, status: "TO_FIX" })} />
              <b>⚑ To be corrected</b><span>Needs a fix in the billing system; stays visible as “to fix” until the corrected listing is loaded.</span></label>
          </div>
          <div className="form-grid" style={{ marginTop: 12 }}>
            <label className="f"><span>Reason *</span>
              <select value={f.reason} onChange={(e) => setF({ ...f, reason: e.target.value })}>
                <option value="">Choose…</option>{ctx.reasons.map((r: string) => <option key={r}>{r}</option>)}</select></label>
            <label className="f"><span>Corrected volume billed (m³)</span>
              <input type="number" value={f.corrected_volume} placeholder={`listing: ${n0(listingVol)}`} onChange={(e) => setF({ ...f, corrected_volume: e.target.value })} />
              <small className="muted">Optional. Used in all reports instead of the listing's {n0(listingVol)} m³; the original is kept.</small></label>
            <label className="f"><span>Reviewed by</span><input value={f.reviewed_by} onChange={(e) => setF({ ...f, reviewed_by: e.target.value })} placeholder="Your name" /></label>
            <label className="f wide"><span>Comment</span><input value={f.comment} onChange={(e) => setF({ ...f, comment: e.target.value })} placeholder="e.g. meter J23LA065668 K installed in July, reading started from 0 in November" /></label>
          </div>
          {x.review_status && <div className="muted" style={{ fontSize: 12.5, marginTop: 8 }}>
            Last reviewed by {x.reviewed_by || "—"} on {new Date(x.reviewed_at).toLocaleString("en-GB")}.</div>}
          <div style={{ display: "flex", gap: 8, justifyContent: "flex-end", marginTop: 16 }}>
            {x.review_status && <button className="ghost danger" onClick={reopen} disabled={busy}>Reopen</button>}
            <span style={{ flex: 1 }} />
            <button className="ghost" onClick={onClose}>Cancel</button>
            <button onClick={save} disabled={busy || !f.reason}>{busy ? "Saving…" : "Save review"}</button>
          </div>
        </>}
      </div>
    </div>
  );
}

/** Reconcile / mark to fix / reopen several accounts at once. */
export function BulkReview({ runId, accs, pattern, reasons, onClose, onSaved }: {
  runId: number; accs: string[]; pattern?: { key: string; label: string; n: number; reason: string } | null; reasons: string[];
  onClose: () => void; onSaved: () => void;
}) {
  const notify = useNotify();
  const [f, setF] = useState<any>({ status: "RECONCILED", reason: pattern?.reason ?? "", comment: "", reviewed_by: reviewer.get() });
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const n = pattern ? pattern.n : accs.length;
  const save = async () => {
    setBusy(true); setErr(null);
    try {
      reviewer.set(f.reviewed_by);
      const r = await post(`/validation/runs/${runId}/reviews`, pattern ? { pattern: pattern.key, use_suggested: true, ...f } : { accs, ...f });
      notify({ tone: "success", title: `${n0(r.saved)} account${r.saved === 1 ? "" : "s"} ${f.status === "RECONCILED" ? "reconciled" : "marked to be corrected"}`,
        text: pattern ? "Negative or wrong volumes were corrected to the consumption billed." : f.reason });
      onSaved();
    } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  };
  return (
    <div className="modal-back" onClick={onClose}>
      <div className="modal" onClick={(e) => e.stopPropagation()}>
        <h2><span style={{ flex: 1 }}>{pattern ? `Reconcile all: ${pattern.label}` : `Review ${n0(n)} selected account${n === 1 ? "" : "s"}`}</span>
          <button className="ghost" onClick={onClose}>Close</button></h2>
        {pattern && <div className="info" style={{ marginBottom: 10 }}>{n0(n)} open account{n === 1 ? "" : "s"} whose readings show this pattern. Each is reconciled with its flags as they stand; where the listing's volume billed is wrong it is corrected to the consumption billed. You can reopen any of them later.</div>}
        <ErrorBox error={err} />
        {!pattern && <div className="seg" style={{ marginBottom: 12 }}>
          <button className={f.status === "RECONCILED" ? "on" : ""} onClick={() => setF({ ...f, status: "RECONCILED" })}>✓ Reconciled – OK</button>
          <button className={f.status === "TO_FIX" ? "on" : ""} onClick={() => setF({ ...f, status: "TO_FIX" })}>⚑ To be corrected</button>
        </div>}
        <div className="form-grid">
          <label className="f"><span>Reason *</span><select value={f.reason} onChange={(e) => setF({ ...f, reason: e.target.value })}>
            <option value="">Choose…</option>{reasons.map((r) => <option key={r}>{r}</option>)}</select></label>
          <label className="f"><span>Reviewed by</span><input value={f.reviewed_by} onChange={(e) => setF({ ...f, reviewed_by: e.target.value })} /></label>
          <label className="f wide"><span>Comment</span><input value={f.comment} onChange={(e) => setF({ ...f, comment: e.target.value })} /></label>
        </div>
        <div style={{ display: "flex", gap: 8, justifyContent: "flex-end", marginTop: 16 }}>
          <button className="ghost" onClick={onClose}>Cancel</button>
          <button onClick={save} disabled={busy || !f.reason}>{busy ? "Saving…" : `Save for ${n0(n)}`}</button>
        </div>
      </div>
    </div>
  );
}
