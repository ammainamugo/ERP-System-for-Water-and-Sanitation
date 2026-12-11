/** v4.19: the dialogs the API layer asks for — confirm your password before a high-value approval (step-up), and the
 * justification a segregation-of-duties conflict needs. Mounted once per app. */
import { useEffect, useRef, useState } from "react";
import { post, setAsker } from "../api";

type Ask = { kind: "step_up" | "sod"; detail: any; resolve: (v: string | null) => void };

export function AskHost() {
  const [ask, setAsk] = useState<Ask | null>(null);
  const [text, setText] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const ref = useRef<HTMLInputElement | HTMLTextAreaElement | null>(null);
  useEffect(() => {
    setAsker((kind, detail) => new Promise((resolve) => { setText(""); setErr(""); setAsk({ kind, detail, resolve }); }));
    return () => setAsker(null);
  }, []);
  useEffect(() => { if (ask) setTimeout(() => ref.current?.focus(), 50); }, [ask]);
  if (!ask) return null;
  const close = (v: string | null) => { ask.resolve(v); setAsk(null); };
  const ok = async () => {
    if (!text.trim()) return;
    if (ask.kind === "step_up") {
      setBusy(true);
      try { await post("/auth/step-up", { password: text }); close("ok"); }
      catch (e: any) { setErr(e.message); } finally { setBusy(false); }
    } else close(text.trim());
  };
  const sod = ask.kind === "sod";
  return <div className="modal-back ask-host" onClick={() => close(null)}>
    <div className="modal" onClick={(e) => e.stopPropagation()} role="dialog" aria-modal="true" style={{ maxWidth: 520 }}>
      <div className="modal-head"><h2 style={{ margin: 0 }}>{sod ? "Segregation of duties" : "Confirm it is you"}</h2></div>
      <p style={{ margin: "12px 0" }}>{ask.detail?.message}</p>
      {sod && ask.detail?.conflicts?.length > 0 && <ul className="small-note">{ask.detail.conflicts.map((c: any) => <li key={c.code}>{c.name}</li>)}</ul>}
      {sod
        ? <label className="f">Justification (kept in the audit trail)<textarea ref={ref as any} rows={3} value={text} onChange={(e) => setText(e.target.value)} /></label>
        : <label className="f">Your password<input ref={ref as any} type="password" autoComplete="current-password" value={text}
            onChange={(e) => setText(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") ok(); }} /></label>}
      {!sod && <p className="small-note">Valid for {ask.detail?.minutes ?? 5} minutes for approvals above the limit.</p>}
      {err && <div className="err" style={{ marginTop: 8 }}>{err}</div>}
      <div className="modal-actions">
        <button className="secondary" onClick={() => close(null)}>Cancel</button>
        <button disabled={busy || !text.trim()} onClick={ok}>{sod ? "Record and continue" : "Confirm and approve"}</button>
      </div>
    </div>
  </div>;
}
