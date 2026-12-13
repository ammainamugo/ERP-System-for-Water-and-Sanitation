import { createContext, ReactNode, useCallback, useContext, useEffect, useState } from "react";
import { useLocation } from "react-router-dom";
import { get, post } from "./api";
import { reviewer } from "./components/ReviewPanel";
import { BRAND } from "./brand";

export type Me = { id: number; username: string; full_name: string; profile: string; must_change: boolean; zones: string[] | null;
  rights: Record<string, string[]>; modules: Record<string, [string, string]> };

type Ctx = { me: Me | null; can: (module: string, action?: string) => boolean; reload: () => void; signOut: () => void };
const AuthCtx = createContext<Ctx>({ me: null, can: () => false, reload: () => {}, signOut: () => {} });
export const useAuth = () => useContext(AuthCtx);

/** Which module a page belongs to (mirrors the server's rights map). */
export const MODULE_OF: [string, string][] = [
  ["/admin/backups", "backups"], ["/admin/phase-gates", "phase_gates"], ["/insight", "dashboard"], ["/cis/route-books", "route_books"], ["/admin/mobile", "admin"], ["/cis/reconciliation", "bank_recon"], ["/apps", "dashboard"], ["/cis/sms", "otp_desk"],
  ["/admin/audit", "audit"], ["/admin", "admin"], ["/records", "documents"], ["/integrations", "integrations"], ["/etims", "tax"], ["/field", "field"],
  ["/crm/settings", "crm_settings"], ["/crm/reports", "crm_reports"], ["/crm/outages", "crm_supervise"], ["/crm", "crm_tickets"],
  ["/cis/m2c", "cis_readings"], ["/cis/approvals", "dashboard"], ["/cis/field-jobs", "cis_readings"], ["/cis/invoice-register", "cis_invoices"],
  ["/cis/accounts", "cis_accounts"], ["/cis/readings", "cis_readings"], ["/cis/billing", "cis_billing"], ["/cis/invoices", "cis_invoices"], ["/cis/adjustments", "adjustments"],
  ["/cis/settings", "cis_billing"], ["/cis/meters", "meters"], ["/cis/repairs", "meters"], ["/cis/marketing", "marketing"], ["/cis/sewer-works", "sewer_works"], ["/cis/map", "map"], ["/cis/customers", "customers"], ["/cis/account-audit", "customers"],
  ["/cis/payments", "payments"], ["/cis/connections", "customers"], ["/cis/requests", "customers"], ["/cis/portal-users", "customers"], ["/cis/schemes", "customers"], ["/portal", "dashboard"], ["/cis/refunds", "refunds"], ["/cis/integrity-cases", "integrity"], ["/cis/integrity", "payments"], ["/cis/money-cases", "payments"], ["/cis/reconciliation", "payments"], ["/cis/cash-office", "payments"],
  ["/cis/deposits", "refunds"], ["/cis/guarantee", "adjustments"], ["/cis/comms", "messaging"], ["/admin/access", "admin"],
  ["/cis/collections/orders", "disconnections"], ["/cis/collections/policy", "config"], ["/cis/collections", "debt"], ["/cis/disconnections", "disconnections"], ["/cis/debt", "debt"],
  ["/uploads", "data"], ["/monthly", "data"], ["/audit", "data"], ["/analysis", "analysis"], ["/validation", "analysis"],
  ["/account", "analysis"], ["/documents", "analysis"], ["/reports", "reports"], ["/budget/gl", "gl"], ["/budget/posting", "gl"], ["/finance/ledger", "gl"], ["/finance/cash", "cash"], ["/finance/payables", "payables"], ["/finance/receivables", "receivables"], ["/finance/fixed-assets", "fixed_assets"], ["/finance/inventory", "inventory"], ["/fleet", "fleet"], ["/people", "hr"], ["/operations", "operations"], ["/my/materials", "requisitions"], ["/finance/tax", "tax"], ["/procurement", "procurement"], ["/my/committees", "requisitions"], ["/my/advances", "imprest"], ["/budget/requisitions", "requisitions"], ["/my/imprests", "imprest"], ["/budget", "budget"],
  ["/perf", "budget"], ["/waris", "waris"], ["/config", "config"], ["/settings", "config"],
];
export const moduleOf = (path: string) => MODULE_OF.find(([p]) => path === p || path.startsWith(p + "/") || path.startsWith(p + "?"))?.[1] ?? "dashboard";

export function AuthProvider({ children }: { children: ReactNode }) {
  const [me, setMe] = useState<Me | null>(null);
  const [state, setState] = useState<"loading" | "in" | "out" | "setup">("loading");
  const load = useCallback(async () => {
    try { const m = await get<Me>("/auth/me"); setMe(m); reviewer.set(m.username); setState("in"); }
    catch {
      setMe(null);
      try { const s = await get<any>("/auth/status"); setState(s.setup_needed ? "setup" : "out"); } catch { setState("out"); }
    }
  }, []);
  useEffect(() => { load(); }, [load]);
  useEffect(() => {
    const h = () => { setMe(null); setState("out"); };
    window.addEventListener("auth:expired", h);
    return () => window.removeEventListener("auth:expired", h);
  }, []);
  const can = useCallback((m: string, a = "view") => !!me?.rights?.[m]?.includes(a) || (m === "dashboard" && a === "view" && !!me), [me]);
  const signOut = async () => { try { await post("/auth/logout"); } catch { /* ignore */ } setMe(null); setState("out"); };
  if (state === "loading") return <div className="login-wrap"><div className="loading">Loading…</div></div>;
  if (state !== "in" || !me) return <Login setup={state === "setup"} onDone={load} />;
  if (me.must_change) return <ChangePassword me={me} onDone={load} forced />;
  return <AuthCtx.Provider value={{ me, can, reload: load, signOut }}><Tracker />{children}</AuthCtx.Provider>;
}

/** Records the pages each user opens (audit trail). */
function Tracker() {
  const { pathname, search } = useLocation();
  useEffect(() => { post("/auth/track", { page: pathname + search, module: moduleOf(pathname) }).catch(() => {}); }, [pathname, search]);
  return null;
}

function Login({ setup, onDone }: { setup: boolean; onDone: () => void }) {
  const [f, setF] = useState({ username: "", password: "", full_name: "", confirm: "", remember: false });
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const submit = async (e: React.FormEvent) => {
    e.preventDefault(); setErr("");
    if (setup && f.password !== f.confirm) { setErr("The passwords do not match"); return; }
    setBusy(true);
    try { await post(setup ? "/auth/setup" : "/auth/login", setup ? { username: f.username, full_name: f.full_name, password: f.password } : f); onDone(); }
    catch (x: any) { setErr(x.message); }
    setBusy(false);
  };
  return (
    <div className="login-wrap">
      <form className="login" onSubmit={submit}>
        <div className="login-brand"><span className="brand-mark" style={{ marginBottom: 10 }}><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.8}><path d="M12 3s6 6.6 6 11a6 6 0 0 1-12 0c0-4.4 6-11 6-11z" /></svg></span>{BRAND.name}<small>{BRAND.tagline} · {setup ? "First start: create the administrator account" : "Sign in to continue"}</small></div>
        {setup && <label className="f">Full name<input value={f.full_name} onChange={(e) => setF({ ...f, full_name: e.target.value })} required /></label>}
        <label className="f">Username<input autoFocus autoComplete="username" value={f.username} onChange={(e) => setF({ ...f, username: e.target.value })} required /></label>
        <label className="f">Password<input type="password" autoComplete={setup ? "new-password" : "current-password"} value={f.password} onChange={(e) => setF({ ...f, password: e.target.value })} required /></label>
        {setup && <label className="f">Confirm password<input type="password" autoComplete="new-password" value={f.confirm} onChange={(e) => setF({ ...f, confirm: e.target.value })} required /></label>}
        {!setup && <label className="check"><input type="checkbox" checked={f.remember} onChange={(e) => setF({ ...f, remember: e.target.checked })} /> Keep me signed in on this device (30 days)</label>}
        {err && <div className="err">{err}</div>}
        <button disabled={busy} type="submit">{busy ? "Please wait…" : setup ? "Create administrator" : "Sign in"}</button>
        <p className="small-note">{setup ? "At least 8 characters with letters and a number. You will then add the other users under Administration → Users & rights." : "Forgot your password? Ask a system administrator to reset it."}</p>
      </form>
    </div>
  );
}

export function ChangePassword({ me, onDone, forced, onCancel }: { me: Me; onDone: () => void; forced?: boolean; onCancel?: () => void }) {
  const [f, setF] = useState({ old: "", new: "", confirm: "" });
  const [err, setErr] = useState("");
  const submit = async (e: React.FormEvent) => {
    e.preventDefault(); setErr("");
    if (f.new !== f.confirm) { setErr("The new passwords do not match"); return; }
    try { await post("/auth/password", { old: f.old, new: f.new }); onDone(); } catch (x: any) { setErr(x.message); }
  };
  return (
    <div className={forced ? "login-wrap" : ""}>
      <form className="login" onSubmit={submit}>
        <div className="login-brand">Change your password<small>{forced ? `Welcome, ${me.full_name}. Choose your own password before you continue.` : me.full_name}</small></div>
        <label className="f">{forced ? "Temporary password" : "Current password"}<input type="password" autoComplete="current-password" value={f.old} onChange={(e) => setF({ ...f, old: e.target.value })} required /></label>
        <label className="f">New password<input type="password" autoComplete="new-password" value={f.new} onChange={(e) => setF({ ...f, new: e.target.value })} required /></label>
        <label className="f">Confirm new password<input type="password" autoComplete="new-password" value={f.confirm} onChange={(e) => setF({ ...f, confirm: e.target.value })} required /></label>
        {err && <div className="err">{err}</div>}
        <button type="submit">Save password</button>
        {onCancel && <button type="button" className="secondary" onClick={onCancel}>Cancel</button>}
        <p className="small-note">At least 8 characters, letters and a number, not containing your username. Your other devices are signed out.</p>
      </form>
    </div>
  );
}

/** Shown where a page needs a right the user's profile lacks. */
export function NoAccess({ what }: { what?: string }) {
  return <div className="card"><h2 style={{ marginTop: 0 }}>Not available to your profile</h2><p>Your profile does not include {what ?? "this page"}. Ask a system administrator if you need it.</p></div>;
}
