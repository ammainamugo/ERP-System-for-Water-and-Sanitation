import { useEffect, useRef, useState } from "react";
import { get } from "../api";
import { kes } from "../format";

/** v4.10: find an account by number, old number, meter serial, phone, ID, name or plot, and pick it from the list —
 *  no more typing an account number blind. onPick receives the account as it stands now (current values, balance, deposit,
 *  open requests, closure and Customer care tickets). */
export default function AccountLookup({ value, onPick, label = "Account", placeholder = "Account no, meter, phone, ID, name or plot", autoFocus }: {
  value?: string; onPick: (acc: any | null) => void; label?: string; placeholder?: string; autoFocus?: boolean;
}) {
  const [q, setQ] = useState(value ?? "");
  const [hits, setHits] = useState<any[] | null>(null);
  const [sel, setSel] = useState<any>(null);
  const [err, setErr] = useState("");
  const [hi, setHi] = useState(0);
  const box = useRef<HTMLDivElement>(null);
  const load = async (acc: string) => {
    setErr("");
    try { const a = await get(`/cis/requests/account/${encodeURIComponent(acc)}`); setSel(a); setQ(a.account.acc_no); setHits(null); onPick(a); }
    catch (e: any) { setErr(e.message); setSel(null); onPick(null); }
  };
  useEffect(() => { if (value) load(value); }, []);
  useEffect(() => {
    if (sel && q === sel.account.acc_no) return;
    if (q.trim().length < 2) { setHits(null); return; }
    const t = setTimeout(() => get<any[]>(`/cis/requests/lookup?q=${encodeURIComponent(q.trim())}`).then((h) => { setHits(h); setHi(0); }).catch(() => setHits([])), 250);
    return () => clearTimeout(t);
  }, [q]);
  useEffect(() => {
    const h = (e: MouseEvent) => { if (box.current && !box.current.contains(e.target as Node)) setHits(null); };
    document.addEventListener("mousedown", h); return () => document.removeEventListener("mousedown", h);
  }, []);
  const a = sel?.account;
  return (
    <div className="acc-lookup" ref={box}>
      <label className="f"><span>{label}</span>
        <input value={q} autoFocus={autoFocus} placeholder={placeholder} onChange={(e) => { setQ(e.target.value); if (sel) { setSel(null); onPick(null); } }}
          onKeyDown={(e) => {
            if (!hits?.length) { if (e.key === "Enter" && q.trim()) { e.preventDefault(); load(q.trim()); } return; }
            if (e.key === "ArrowDown") { e.preventDefault(); setHi((i) => Math.min(i + 1, hits.length - 1)); }
            if (e.key === "ArrowUp") { e.preventDefault(); setHi((i) => Math.max(i - 1, 0)); }
            if (e.key === "Enter") { e.preventDefault(); load(hits[hi].acc_no); }
          }} /></label>
      {hits && <div className="acc-hits">{hits.length ? hits.map((h, i) => <button key={h.acc_no} type="button" className={i === hi ? "on" : ""} onMouseEnter={() => setHi(i)} onClick={() => load(h.acc_no)}>
        <b className="mono">{h.acc_no}</b> <span>{h.name}</span><small>{[h.mobile, h.meter_no && `meter ${h.meter_no}`, h.zone, h.status].filter(Boolean).join(" · ")}</small></button>)
        : <div className="small-note" style={{ padding: 8 }}>No account matches “{q}”.</div>}</div>}
      {err && <div className="err">{err}</div>}
      {a && <div className={`acc-card ${sel.status_group === "CLOSED" ? "bad" : ""}`}>
        <div><b>{a.name}</b> · <span className="mono">{a.acc_no}</span> <span className={`badge ${sel.status_group === "ACTIVE" ? "ok" : sel.status_group === "CLOSED" ? "bad" : "warn"}`}>{sel.status_label}</span></div>
        <div className="small-note">{[a.category, a.service?.replace(/_/g, " ").toLowerCase(), a.zone && `${a.zone} / ${a.route ?? "–"}`, a.plot_no && `plot ${a.plot_no}`].filter(Boolean).join(" · ")}</div>
        <div className="small-note">{a.mobile ?? "no mobile"} · ID {a.id_no ?? "–"} · meter {a.meter_no ?? "none"} · balance <b>{kes(sel.balance)}</b> · deposit held {kes(sel.deposit)}</div>
        {sel.open_requests.length > 0 && <div className="small-note warn-text">Open requests: {sel.open_requests.map((r: any) => `${r.ref} (${r.kind.replace(/_/g, " ").toLowerCase()})`).join(", ")}</div>}
        {sel.closure && <div className="small-note warn-text">Closure {sel.closure.term_no}: {sel.closure.stage.replace(/_/g, " ").toLowerCase()}</div>}
      </div>}
    </div>
  );
}
