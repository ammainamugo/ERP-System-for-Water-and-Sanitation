/* v4.9 customer sign-up and sign-in (web portal and customer app).
   Continue with your phone number → human check → code to that number (only the latest code works) → we show the accounts
   registered to the number → name + password → signed in, accounts already there. Signing in on a new phone or computer asks
   for a code too; the device can be remembered for 90 days. */
import { useEffect, useRef, useState } from "react";
import { get, post } from "../api";

// ------------------------------------------------------------------ human check: slide while the browser does a small proof of work
async function solve(ch: any, onProgress: (p: number) => void): Promise<number | null> {
  const enc = new TextEncoder();
  const hex = (b: ArrayBuffer) => Array.from(new Uint8Array(b)).map((x) => x.toString(16).padStart(2, "0")).join("");
  const step = 400;
  for (let start = 0; start <= ch.maxnumber; start += step) {
    const batch = [];
    for (let n = start; n < Math.min(start + step, ch.maxnumber + 1); n++) batch.push(crypto.subtle.digest("SHA-256", enc.encode(ch.salt + n)).then((h) => (hex(h) === ch.challenge ? n : -1)));
    const hit = (await Promise.all(batch)).find((n) => n >= 0);
    if (hit !== undefined) return hit;
    onProgress(start / ch.maxnumber);
  }
  return null;
}

export function HumanCheck({ value, onChange }: { value: any; onChange: (h: any) => void }) {
  const track = useRef<HTMLDivElement>(null);
  const [x, setX] = useState(0);
  const [drag, setDrag] = useState(false);
  const [work, setWork] = useState<"idle" | "working" | "done" | "failed">("idle");
  const [prog, setProg] = useState(0);
  const sol = useRef<any>(null);
  const slid = useRef(false);
  const begin = async () => {
    if (work === "working" || work === "done") return;
    setWork("working"); sol.current = null;
    try {
      const ch = await get("/portal/auth/challenge");
      const n = await solve(ch, setProg);
      if (n === null) { setWork("failed"); return; }
      sol.current = { ...ch, number: n }; setWork("done");
      if (slid.current) onChange(sol.current);
    } catch { setWork("failed"); }
  };
  const finish = () => { slid.current = true; setX(1); if (sol.current) onChange(sol.current); };
  useEffect(() => { if (!value && x === 1 && work === "done") { /* used: reset for the next attempt */ slid.current = false; setX(0); setWork("idle"); } }, [value]); // eslint-disable-line
  const move = (clientX: number) => {
    const r = track.current!.getBoundingClientRect();
    const v = Math.min(1, Math.max(0, (clientX - r.left - 24) / (r.width - 48)));
    setX(v);
    if (v >= 0.97) { setDrag(false); finish(); }
  };
  const ok = !!value;
  return <div className={`human ${ok ? "ok" : ""}`}>
    <div ref={track} className="human-track" onPointerMove={(e) => drag && move(e.clientX)} onPointerUp={() => { setDrag(false); if (x < 0.97) setX(0); }}
      onPointerLeave={() => { if (drag) { setDrag(false); if (x < 0.97) setX(0); } }}>
      <div className="human-fill" style={{ width: `calc(${x * 100}% + 24px)` }} />
      <span className="human-label">{ok ? "Verified — you are human" : work === "failed" ? "Check failed — slide again" : x > 0.97 ? "Checking…" : "Slide to verify you are human"}</span>
      <button type="button" className="human-thumb" style={{ left: `calc(${x * 100}% - ${x * 48}px)` }} role="slider" aria-valuemin={0} aria-valuemax={100}
        aria-valuenow={Math.round(x * 100)} aria-label="Slide to verify you are human (or press Enter)" disabled={ok}
        onPointerDown={(e) => { (e.target as HTMLElement).setPointerCapture?.(e.pointerId); setDrag(true); begin(); }}
        onKeyDown={(e) => { if (e.key === "Enter" || e.key === " " || e.key === "ArrowRight") { e.preventDefault(); begin(); finish(); } }}>
        {ok ? "✓" : "→"}</button>
    </div>
    {work === "working" && x >= 0.97 && <div className="human-prog"><span style={{ width: `${Math.max(8, prog * 100)}%` }} /></div>}
  </div>;
}

// ------------------------------------------------------------------ code entry with resend countdown
function CodeStep({ sent, onVerify, onResend, busy }: { sent: any; onVerify: (code: string) => void; onResend: () => void; busy: boolean }) {
  const [code, setCode] = useState("");
  const [left, setLeft] = useState(sent.resend_in ?? 60);
  useEffect(() => { setLeft(sent.resend_in ?? 60); setCode(""); }, [sent.verification_id]); // eslint-disable-line
  useEffect(() => { const t = setInterval(() => setLeft((l: number) => Math.max(0, l - 1)), 1000); return () => clearInterval(t); }, []);
  // phones that support it fill the code from the SMS automatically (the SMS ends with "@site #code")
  useEffect(() => {
    const ac = new AbortController();
    const otp: any = (navigator as any).credentials;
    if ("OTPCredential" in window && otp?.get) otp.get({ otp: { transport: ["sms"] }, signal: ac.signal }).then((c: any) => c?.code && setCode(c.code)).catch(() => undefined);
    return () => ac.abort();
  }, [sent.verification_id]);
  return <>
    <p className="auth-note">We sent a 6-digit code to <b>{sent.sent_to}</b>. Only the <b>latest</b> code works, for 10 minutes.</p>
    {sent.note && <div className="auth-warn">{sent.note}</div>}
    {sent.dev_code && <div className="small-note">Test system — the code is {sent.dev_code}</div>}
    <label className="f">Code<input className="auth-code" inputMode="numeric" autoComplete="one-time-code" maxLength={6} value={code}
      onChange={(e) => setCode(e.target.value.replace(/\D/g, "").slice(0, 6))} autoFocus /></label>
    <button type="button" disabled={busy || code.length !== 6} onClick={() => onVerify(code)}>{busy ? "Checking…" : "Continue"}</button>
    <button type="button" className="link" disabled={left > 0 || busy} onClick={onResend}>{left > 0 ? `Send a new code in ${left}s` : "Send a new code (the old one stops working)"}</button>
  </>;
}

// ------------------------------------------------------------------ the screens
export default function PortalAuth({ onDone }: { onDone: () => void }) {
  const [mode, setMode] = useState<"in" | "start">("in");
  const [step, setStep] = useState<"form" | "code" | "found" | "device">("form");
  const [f, setF] = useState<any>({ phone: "", password: "", name: "", id_no: "", email: "", confirm: "", website: "" });
  const [human, setHuman] = useState<any>(null);
  const [sent, setSent] = useState<any>(null);
  const [found, setFound] = useState<any>(null);
  const [remember, setRemember] = useState(true);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const run = async (fn: () => Promise<any>) => { setErr(""); setBusy(true); try { await fn(); } catch (e: any) { setErr(e.message); setHuman(null); } setBusy(false); };
  const reset = (m: "in" | "start") => { setMode(m); setStep("form"); setSent(null); setFound(null); setErr(""); setHuman(null); };

  const signIn = () => run(async () => {
    const r = await post("/portal/auth/login", { phone: f.phone, password: f.password, human, website: f.website });
    setHuman(null);
    if (r.otp_required) { setSent(r); setStep("device"); } else onDone();
  });
  const startPhone = () => run(async () => { const r = await post("/portal/auth/start", { phone: f.phone, human, website: f.website }); setHuman(null); setSent(r); setStep("code"); });
  const resend = () => { setStep("form"); setSent(null); setErr("Slide to verify again to get a new code."); };
  const verify = (code: string) => run(async () => { const r = await post("/portal/auth/verify", { verification_id: sent.verification_id, code }); setFound(r); setStep("found"); });
  const verifyDevice = (code: string) => run(async () => { await post("/portal/auth/login/verify", { verification_id: sent.verification_id, code, remember }); onDone(); });
  const complete = () => run(async () => {
    if (f.password !== f.confirm) throw new Error("The passwords do not match");
    await post("/portal/auth/complete", { ticket: found.ticket, name: f.name, id_no: f.id_no, email: f.email, password: f.password, remember }); onDone();
  });

  return <div className="login-wrap">
    <form className="login auth" onSubmit={(e) => { e.preventDefault(); }}>
      <div className="login-brand">{mode === "in" ? "Sign in" : "Continue with your phone number"}
        <small>{mode === "in" ? "Your water bills, payments and meter readings" : "New here, or forgot your password? We verify your number with a code, then show the accounts registered to it."}</small></div>
      <input className="hp" tabIndex={-1} autoComplete="off" aria-hidden value={f.website} onChange={(e) => setF({ ...f, website: e.target.value })} placeholder="Leave empty" />

      {step === "form" && <>
        <label className="f">Mobile number<input inputMode="tel" autoComplete="tel" value={f.phone} onChange={(e) => setF({ ...f, phone: e.target.value })} placeholder="07xx xxx xxx" required /></label>
        {mode === "in" && <label className="f">Password<input type="password" autoComplete="current-password" value={f.password} onChange={(e) => setF({ ...f, password: e.target.value })} /></label>}
        <HumanCheck value={human} onChange={setHuman} />
        {err && <div className="err">{err}</div>}
        <button type="button" disabled={busy || !human || f.phone.replace(/\D/g, "").length < 9 || (mode === "in" && !f.password)} onClick={mode === "in" ? signIn : startPhone}>
          {busy ? "Please wait…" : mode === "in" ? "Sign in" : "Send me a code"}</button>
      </>}

      {(step === "code" || step === "device") && sent && <>
        {step === "device" && <p className="auth-note">This phone or computer is new to your profile, so we also check it is you.</p>}
        <CodeStep sent={sent} busy={busy} onVerify={step === "code" ? verify : verifyDevice} onResend={resend} />
        {step === "device" && <label className="check"><input type="checkbox" checked={remember} onChange={(e) => setRemember(e.target.checked)} /> Remember this device for 90 days</label>}
        {err && <div className="err">{err}</div>}
      </>}

      {step === "found" && found && <>
        <div className="auth-found">{found.accounts.length ? <>
          <b>Number verified. We found {found.accounts.length} account{found.accounts.length > 1 ? "s" : ""} registered to it:</b>
          <ul>{found.accounts.map((a: any) => <li key={a.acc_no}><span className="mono">{a.acc_no}</span> · {a.name} · {a.zone}</li>)}</ul>
          <small>{found.accounts.length > 1 ? "They" : "It"} will be on your profile as soon as you finish.</small></>
          : <><b>Number verified.</b><small> No water account is registered to this number yet. You can still create your profile, then add an account with the number on your bill or apply for a new connection.</small></>}</div>
        {found.existing ? <p className="auth-note">Welcome back{found.name ? `, ${found.name}` : ""}. Set a new password to continue.</p> : <>
          <label className="f">Full name<input value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} required /></label>
          <label className="f">ID / passport number <small>(optional)</small><input value={f.id_no} onChange={(e) => setF({ ...f, id_no: e.target.value })} /></label></>}
        <label className="f">{found.existing ? "New password" : "Choose a password"}<input type="password" autoComplete="new-password" value={f.password} onChange={(e) => setF({ ...f, password: e.target.value })} /></label>
        <label className="f">Confirm password<input type="password" autoComplete="new-password" value={f.confirm} onChange={(e) => setF({ ...f, confirm: e.target.value })} /></label>
        <small className="small-note">At least 8 characters with letters and a number.</small>
        <label className="check"><input type="checkbox" checked={remember} onChange={(e) => setRemember(e.target.checked)} /> Remember this device for 90 days</label>
        {err && <div className="err">{err}</div>}
        <button type="button" disabled={busy || !f.password || (!found.existing && !f.name)} onClick={complete}>{found.existing ? "Save and sign in" : "Create my profile"}</button>
      </>}

      <div className="small-note" style={{ display: "flex", gap: 12, flexWrap: "wrap", marginTop: 6 }}>
        {mode === "in" ? <><a href="#" onClick={(e) => { e.preventDefault(); reset("start"); }}>New here? Register</a>
          <a href="#" onClick={(e) => { e.preventDefault(); reset("start"); }}>Forgot password</a></>
          : <a href="#" onClick={(e) => { e.preventDefault(); reset("in"); }}>I have a password: sign in</a>}
      </div>
      <p className="auth-foot">We will never ask you for a code or your password by phone, SMS or email.</p>
    </form>
  </div>;
}
