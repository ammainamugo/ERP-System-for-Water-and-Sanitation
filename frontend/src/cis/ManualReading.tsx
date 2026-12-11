import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { get, post, qs } from "../api";
import { useAuth } from "../auth";
import { useDebounced } from "../components/table";
import { month, n0, n2 } from "../format";
import { Icon } from "../icons";
import { useNotify } from "../notify";
import { Modal, shrink } from "./common";

export const GROUP_LABEL: Record<string, string> = { ACTIVE: "Active", PENDING: "Pending", CANCELLED: "Cancelled" };
export const GROUP_TONE: Record<string, string> = { ACTIVE: "ok", PENDING: "warn", CANCELLED: "" };
const METHOD: [string, string, string][] = [
  ["ACTUAL", "Actual", "The meter was read: enter the current reading."],
  ["ESTIMATE", "Estimate", "The meter could not be read: choose the reason. Billed on the account's average."],
  ["AVERAGE", "Average", "Office decision to bill on average without a reading. Say why in the remark."],
];

/** Office entry of one meter reading: find the account, see the previous reading and the expected range, and check the
 * result live before saving. */
export default function ManualReading({ period, exceptions, onClose, onSaved, initialAcc }: {
  period: string; exceptions: Record<string, string>; onClose: () => void; onSaved: () => void; initialAcc?: string;
}) {
  const notify = useNotify();
  const { me } = useAuth();
  const [q, setQ] = useState(initialAcc ?? "");
  const dq = useDebounced(q, 250);
  const [hits, setHits] = useState<any[]>([]);
  const [hi, setHi] = useState(0);
  const [showHits, setShowHits] = useState(false);
  const [acc, setAcc] = useState<any>(null);         // lookup result
  const [loadingAcc, setLoadingAcc] = useState(false);
  const blank = { bill_type: "MONTHLY", method: "ACTUAL", cur_rdg: "", exception_code: "", rdg_date: new Date().toISOString().slice(0, 10), reader: me?.username ?? "", note: "", photo: "" };
  const [f, setF] = useState<any>(blank);
  const [pv, setPv] = useState<any>(null);
  const [pvErr, setPvErr] = useState("");
  const [busy, setBusy] = useState(false);
  const cur = useRef<HTMLInputElement>(null);
  const search = useRef<HTMLInputElement>(null);

  // account search
  useEffect(() => {
    if (!dq || dq.length < 2 || (acc && dq === acc.account.acc_no)) { setHits([]); return; }
    let live = true;
    get(`/cis/accounts?${qs({ q: dq, limit: 8 })}`).then((r) => { if (live) { setHits(r.rows); setHi(0); setShowHits(true); } }).catch(() => undefined);
    return () => { live = false; };
  }, [dq]);
  const pick = async (no: string) => {
    setShowHits(false); setQ(no); setLoadingAcc(true); setPv(null);
    try { const r = await get(`/cis/readings/lookup?${qs({ acc: no, period })}`); setAcc(r); setF({ ...blank, reader: f.reader || blank.reader }); setTimeout(() => cur.current?.focus(), 50); }
    catch (e: any) { notify({ tone: "error", title: "Account not found", text: e.message }); setAcc(null); }
    setLoadingAcc(false);
  };
  useEffect(() => { if (initialAcc) pick(initialAcc); }, []);

  // live check
  const key = JSON.stringify([acc?.account?.acc_no, f.method, f.bill_type, f.cur_rdg, f.exception_code]);
  const dkey = useDebounced(key, 300);
  useEffect(() => {
    if (!acc) return;
    if (f.method === "ACTUAL" && f.cur_rdg === "") { setPv(null); setPvErr(""); return; }
    if (f.method === "ESTIMATE" && !f.exception_code) { setPv(null); setPvErr(""); return; }
    let live = true;
    post("/cis/readings/preview", { acc_no: acc.account.acc_no, period, method: f.method, bill_type: f.bill_type, cur_rdg: f.cur_rdg, exception_code: f.exception_code })
      .then((r) => { if (live) { setPv(r); setPvErr(""); } }).catch((e) => { if (live) { setPv(null); setPvErr(e.message); } });
    return () => { live = false; };
  }, [dkey]);

  const units = acc && f.method === "ACTUAL" && f.cur_rdg !== "" && acc.prev_rdg != null ? Number(f.cur_rdg) - Number(acc.prev_rdg) : null;
  const closed = acc?.cycle === "BILLED" || !acc?.cycle;
  const ready = acc && !closed && (f.method === "ACTUAL" ? f.cur_rdg !== "" : f.method === "ESTIMATE" ? !!f.exception_code : !!f.note.trim());

  const save = async (again: boolean) => {
    if (!ready) return;
    setBusy(true);
    try {
      const r = await post("/cis/readings", { acc_no: acc.account.acc_no, period, source: "OFFICE", ...f, cur_rdg: f.method === "ACTUAL" ? f.cur_rdg : null,
        exception_code: f.method === "ESTIMATE" ? f.exception_code : null, photo: f.photo || null });
      notify({ tone: r.group === "PENDING" ? "warning" : "success", title: `${acc.account.acc_no}: reading saved — ${GROUP_LABEL[r.group] ?? r.status}`,
        text: r.group === "PENDING" ? "It is in Exceptions waiting for a decision." : r.billed_m3 != null ? `Billed ${n2(r.billed_m3)} m³ this month.` : undefined });
      onSaved();
      if (again) { setAcc(null); setQ(""); setF({ ...blank, reader: f.reader }); setPv(null); setTimeout(() => search.current?.focus(), 50); }
      else onClose();
    } catch (e: any) { notify({ tone: "error", title: "Not saved", text: e.message }); }
    setBusy(false);
  };
  const keys = (e: React.KeyboardEvent) => {
    if (!showHits || !hits.length) { if (e.key === "Enter" && q) pick(q.trim()); return; }
    if (e.key === "ArrowDown") { e.preventDefault(); setHi((hi + 1) % hits.length); }
    else if (e.key === "ArrowUp") { e.preventDefault(); setHi((hi - 1 + hits.length) % hits.length); }
    else if (e.key === "Enter") { e.preventDefault(); pick(hits[hi].acc_no); }
    else if (e.key === "Escape") setShowHits(false);
  };
  const a = acc?.account;
  const maxM3 = Math.max(1, ...(acc?.recent ?? []).map((r: any) => Number(r.m3) || 0), Number(pv?.consumption) || 0);

  return (
    <Modal wide title={<>Add meter reading <span className="badge info" style={{ marginLeft: 8 }}>{month(period)}</span></>} onClose={onClose}>
      <div className="mr-grid">
        {/* ---------------- account */}
        <section>
          <div className="search-box">
            <Icon name="search" size={16} />
            <input ref={search} autoFocus value={q} placeholder="Account number, name, meter or phone" onChange={(e) => { setQ(e.target.value); setShowHits(true); }}
              onKeyDown={keys} onFocus={() => hits.length && setShowHits(true)} />
            {loadingAcc && <span className="spinner" />}
            {showHits && hits.length > 0 && <ul className="hits">{hits.map((h, i) => (
              <li key={h.acc_no} className={i === hi ? "on" : ""} onMouseEnter={() => setHi(i)} onMouseDown={(e) => { e.preventDefault(); pick(h.acc_no); }}>
                <span className="mono">{h.acc_no}</span><b>{h.name}</b><span className="small-note">{h.zone}/{h.route} · meter {h.meter_no ?? "–"} · {h.status}</span></li>))}</ul>}
          </div>
          {!a ? <div className="empty-hint"><Icon name="search" size={28} /><p>Find the account to read.<br /><span className="small-note">Type at least two characters; use ↑ ↓ and Enter.</span></p></div> : <>
            <div className="acc-card">
              <div className="acc-head"><div><div className="acc-name">{a.name}</div>
                <div className="small-note"><span className="mono">{a.acc_no}</span>{a.legacy_acc ? ` · old ${a.legacy_acc}` : ""} · <Link to={`/cis/accounts/${a.acc_no}`} target="_blank">open account ↗</Link></div></div>
                <span className={`badge ${acc.status_group === "ACTIVE" ? "ok" : acc.status_group === "CLOSED" ? "bad" : "warn"}`}>{a.status}</span></div>
              <dl className="acc-kv">
                <dt>Meter</dt><dd className="mono">{a.meter_no ?? "–"}</dd><dt>Zone / route</dt><dd>{a.zone} / {a.route}</dd>
                <dt>Category</dt><dd>{a.category}</dd><dt>Service</dt><dd>{(a.service ?? "").replace(/_/g, " ").toLowerCase()}</dd>
                <dt>Mobile</dt><dd>{a.mobile ?? "–"}</dd><dt>Premises</dt><dd>{[a.plot_no, a.landmark].filter(Boolean).join(" · ") || "–"}</dd>
              </dl>
            </div>
            {acc.warnings.map((w: string) => <div key={w} className="callout warn small">{w}</div>)}
            {acc.this_month && <div className="callout info small">Already has a reading this month ({acc.this_month.cur_rdg ?? (acc.this_month.exception_code ?? acc.this_month.method ?? "").toLowerCase()} · {acc.this_month.status.toLowerCase()} by {acc.this_month.reader}). Saving replaces it.</div>}
            <div className="spark-card">
              <div className="spark-head"><b>Last 12 months</b><span className="small-note">average {n2(acc.expected)} m³ · range {n0(acc.low)}–{n0(acc.high)} m³{acc.new ? " (new account: category norm)" : ""}</span></div>
              <div className="spark">{(acc.recent as any[]).map((r) => <div key={r.period} className={`sbar ${r.kind === "ESTIMATE" ? "est" : ""}`} title={`${month(r.period)}: ${n0(r.m3)} m³ ${r.kind?.toLowerCase() ?? ""}`}
                style={{ height: `${Math.max(3, (Number(r.m3) || 0) / maxM3 * 100)}%` }} />)}
                {pv?.consumption != null && <div className={`sbar now ${pv.group === "PENDING" ? "bad" : ""}`} title={`This reading: ${n0(pv.consumption)} m³`} style={{ height: `${Math.max(3, Number(pv.consumption) / maxM3 * 100)}%` }} />}
              </div>
              <div className="spark-legend"><span><i className="sw act" />actual</span><span><i className="sw est" />estimated</span><span><i className="sw now" />this reading</span></div>
            </div>
          </>}
        </section>

        {/* ---------------- reading */}
        <section className={!a ? "dim" : ""}>
          <div className="seg-row">
            <span className="lbl">Billing type</span>
            <div className="seg">{[["MONTHLY", "Monthly bill"], ["FINAL", "Final reading"]].map(([k, l]) =>
              <button key={k} type="button" className={f.bill_type === k ? "on" : ""} disabled={!a} onClick={() => setF({ ...f, bill_type: k, method: k === "FINAL" ? "ACTUAL" : f.method })}>{l}</button>)}</div>
          </div>
          <div className="seg-row">
            <span className="lbl">Reading method</span>
            <div className="seg">{METHOD.map(([k, l]) =>
              <button key={k} type="button" className={f.method === k ? "on" : ""} disabled={!a || (f.bill_type === "FINAL" && k !== "ACTUAL")} onClick={() => setF({ ...f, method: k })}>{l}</button>)}</div>
          </div>
          <p className="small-note" style={{ margin: "-4px 0 10px" }}>{METHOD.find((m) => m[0] === f.method)?.[2]}{f.bill_type === "FINAL" ? " A final reading is used to close the account or remove the meter." : ""}</p>

          <div className="rdg-row">
            <div className="rdg-box"><span>Previous reading</span><b>{acc ? n0(acc.prev_rdg) : "–"}</b>
              <small>{acc?.last ? `${month(acc.last.period)} · ${acc.last.reader ?? ""}` : acc ? "from history" : ""}</small></div>
            <div className={`rdg-box input ${f.method !== "ACTUAL" ? "off" : ""}`}><span>Current reading</span>
              <input ref={cur} inputMode="decimal" disabled={!a || f.method !== "ACTUAL"} value={f.method === "ACTUAL" ? f.cur_rdg : ""} placeholder={f.method === "ACTUAL" ? "0" : "not read"}
                onChange={(e) => setF({ ...f, cur_rdg: e.target.value.replace(/[^0-9.]/g, "") })} onKeyDown={(e) => { if (e.key === "Enter" && ready) save(false); }} /></div>
            <div className={`rdg-box ${units != null && units < 0 ? "neg" : ""}`}><span>Units (m³)</span><b>{f.method === "ACTUAL" ? (units == null ? "–" : n0(units)) : pv?.billed_m3 != null ? `≈ ${n2(pv.billed_m3)}` : "–"}</b>
              <small>{f.method === "ACTUAL" ? "current − previous" : "account average"}</small></div>
          </div>

          <div className="form-grid" style={{ gridTemplateColumns: "1fr 1fr", marginTop: 12 }}>
            {f.method === "ESTIMATE" && <label className="f" style={{ gridColumn: "1 / -1" }}>Why the meter could not be read<select value={f.exception_code} onChange={(e) => setF({ ...f, exception_code: e.target.value })}>
              <option value="">Choose…</option>{Object.entries(exceptions).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>}
            <label className="f">Reading date<input type="date" value={f.rdg_date} disabled={!a} onChange={(e) => setF({ ...f, rdg_date: e.target.value })} /></label>
            <label className="f">Meter reader<input value={f.reader} disabled={!a} onChange={(e) => setF({ ...f, reader: e.target.value })} /></label>
            <label className="f" style={{ gridColumn: "1 / -1" }}>Remark {f.method === "AVERAGE" && <span className="req">*</span>}
              <textarea rows={2} value={f.note} disabled={!a} onChange={(e) => setF({ ...f, note: e.target.value })} placeholder={f.method === "AVERAGE" ? "Why bill on average (required)" : "e.g. reading from the customer's photo"} /></label>
            <div className="photo-pick" style={{ gridColumn: "1 / -1" }}>
              {f.photo ? <div className="thumb"><img src={f.photo} alt="meter" /><button className="ghost small" onClick={() => setF({ ...f, photo: "" })}>Remove</button></div>
                : <label className={`photo-drop ${!a ? "off" : ""}`}><Icon name="upload" size={16} /> Meter photo (optional)<input type="file" accept="image/*" hidden disabled={!a}
                  onChange={async (e) => { const x = e.target.files?.[0]; if (x) setF({ ...f, photo: await shrink(x) }); e.target.value = ""; }} /></label>}
            </div>
          </div>

          {/* live result */}
          <div className={`result ${pv ? (pv.group === "PENDING" ? "pending" : "active") : pvErr ? "error" : "idle"}`}>
            {!a ? <span className="muted">Choose an account to start.</span>
              : closed ? <span>Readings are closed for {month(period)}.</span>
              : pvErr ? <span>{pvErr}</span>
              : !pv ? <span className="muted">{f.method === "ACTUAL" ? "Type the current reading to check it against the account's history." : f.method === "ESTIMATE" ? "Choose the reason." : "Billed on the account's average once saved."}</span>
              : <>
                <div className="result-head"><span className={`badge ${GROUP_TONE[pv.group]}`}>{GROUP_LABEL[pv.group]}</span>
                  <b>{pv.group === "PENDING" ? "Goes to Exceptions for a decision" : pv.billed_m3 != null ? `Will be billed ${n2(pv.billed_m3)} m³` : "Accepted"}</b></div>
                {pv.consumption != null && pv.low != null && <RangeBar low={pv.low} high={pv.high} value={pv.consumption} expected={pv.expected} />}
                {pv.flags.filter((x: any) => !["NO_READING"].includes(x.code)).map((x: any) => <div key={x.code} className="small-note">• <b>{x.code.replace(/_/g, " ").toLowerCase()}</b> — {x.text}</div>)}
              </>}
          </div>
        </section>
      </div>
      <div className="modal-actions">
        <span className="small-note" style={{ marginRight: "auto" }}>Enter saves · every reading is recorded with your name</span>
        <button className="ghost" onClick={onClose}>Cancel</button>
        <button className="secondary" disabled={!ready || busy} onClick={() => save(true)}>Save & add another</button>
        <button disabled={!ready || busy} onClick={() => save(false)}><Icon name="check" size={15} /> Save reading</button>
      </div>
    </Modal>
  );
}

/** Where this month's consumption falls against the account's accepted range. */
export function RangeBar({ low, high, value, expected }: { low: number; high: number; value: number; expected?: number | null }) {
  const top = Math.max(high * 1.6, value * 1.1, 1);
  const pct = (v: number) => `${Math.min(100, Math.max(0, v / top * 100))}%`;
  const inside = value >= low && value <= high;
  return (
    <div className="rangebar" title={`Accepted range ${n0(low)}–${n0(high)} m³`}>
      <div className="track"><div className="band" style={{ left: pct(low), width: `calc(${pct(high)} - ${pct(low)})` }} />
        {expected != null && <div className="exp" style={{ left: pct(expected) }} />}
        <div className={`dot ${inside ? "in" : "out"}`} style={{ left: pct(value) }}><span>{n0(value)} m³</span></div></div>
      <div className="ticks"><span>0</span><span style={{ left: pct(low) }}>{n0(low)}</span><span style={{ left: pct(high) }}>{n0(high)}</span></div>
    </div>
  );
}
