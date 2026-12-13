import { useEffect, useState } from "react";
import { NavLink, useLocation } from "react-router-dom";
import { Icon } from "./icons";
import { get } from "./api";
import { BRAND } from "./brand";
import { WARIS_LINKS } from "./pages/Waris";
import { useUploads } from "./uploadQueue";
import { ChangePassword, moduleOf, useAuth } from "./auth";

/** A link is [path, label]; a plain string is a small section caption inside the group. */
type Item = [string, string] | string;
type Group = { key: string; label: string; icon: string; links: Item[] };

export const NAV: Group[] = [
  { key: "crm", label: "Customer care", icon: "message", links: [
    ["/crm", "Dashboard"], ["/crm/tickets", "Tickets"], ["/crm/tasks", "My tasks"], ["/crm/outages", "Outages"], ["/crm/reports", "Reports & WASREB return"], ["/crm/settings", "CRM settings"], ["/cis/sms", "Verification codes & SMS"]] },
  { key: "cust", label: "Customers", icon: "users", links: [
    ["/cis/accounts", "Customer lookup"], ["/cis/connections", "New connections"], ["/cis/marketing", "Marketing & leads"], ["/cis/requests", "Account service requests"],
    ["/cis/customers", "Account closures"], ["/cis/account-audit", "Accounts audit trail"], ["/cis/portal-users", "Portal users"]] },
  { key: "bill", label: "Billing", icon: "file", links: [
    "Meter to cash",
    ["/cis/m2c", "Meter-to-cash dashboard"], ["/cis/readings", "Reading workbench"], ["/cis/route-books", "Route books"], ["/cis/approvals", "My approvals"], ["/cis/field-jobs", "Re-reads & verifications"],
    ["/cis/billing", "Bill run"],
    "Invoices & adjustments",
    ["/cis/invoices", "Invoices"], ["/cis/adjustments", "Adjustments (credit / debit notes)"], ["/cis/invoice-register", "Invoice register"], ["/documents", "Bills & statements"]] },
  { key: "pay", label: "Payments", icon: "wallet", links: [
    ["/cis/payments", "Receipts"], ["/cis/cash-office", "Cash office"], ["/cis/payments/exceptions", "Suspense (unidentified)"], ["/cis/money-cases", "Money cases"],
    ["/cis/refunds", "Refunds"], ["/cis/deposits", "Customer deposits"], ["/cis/reconciliation", "Reconciliation"]] },
  { key: "integrity", label: "Revenue integrity", icon: "lock", links: [
    ["/cis/integrity", "Integrity cockpit"], ["/cis/integrity-cases", "Integrity cases"], ["/cis/guarantee", "Service guarantee credits"], ["/cis/comms", "Communications hub"]] },
  { key: "coll", label: "Collection", icon: "trend", links: [
    ["/cis/collections", "Collections workbench"], ["/cis/collections/orders", "Disconnections & reconnections"], ["/cis/collections/arrangements", "Payment arrangements"],
    ["/cis/debt", "Promises & messages"]] },
  { key: "reports", label: "Analysis & reports", icon: "eye", links: [
    ["/insight", "Dashboards & report builder"], ["/insight?tab=wasreb", "WASREB pack"], ["/insight?tab=board", "Board pack"],
    "Billing",
    ["/validation", "Pre-billing checks"], ["/analysis/billing", "Billing analysis"], ["/account", "Account history"], ["/reports/billing", "Billing report"],
    ["/reports/weekly", "Weekly billing"], ["/reports/sales", "Sales summary"], ["/reports/volumes", "Billed volumes"], ["/reports/adjustments", "Billing adjustments"],
    "Collection",
    ["/cis/collections/dashboard", "Collections performance"], ["/reports/collections", "Collections"], ["/reports/aging", "Debt ageing"], ["/reports/nonpaying", "Billed, not paying"]] },
  { key: "field", label: "Field", icon: "target", links: [
    ["/operations", "Operations"], ["/cis/meters", "Meters & store"], ["/cis/sewer-works", "Sewer works"], ["/cis/repairs", "Repairs & materials"], ["/cis/map", "Meter map"], ["/fleet", "Fleet"], ["/apps", "Apps & portals"]] },
  { key: "people", label: "People", icon: "users", links: [
    ["/people", "Staff, leave & HR"], ["/people?tab=payroll", "Payroll"]] },
  { key: "data", label: "Data", icon: "database", links: [["/uploads", "Upload data"], ["/monthly", "Monthly data"]] },
  { key: "finance", label: "Finance", icon: "wallet", links: [
    ["/finance/ledger", "General ledger"], ["/budget/posting", "Posting to the ledger"], ["/budget/statements", "Financial statements"],
    ["/budget/gl", "Business Central TB & PSASB"], ["/finance/cash", "Cash & bank"], ["/finance/payables", "Payables"], ["/finance/receivables", "Receivables (not water)"], ["/finance/fixed-assets", "Fixed assets"], ["/finance/inventory", "Inventory & stores"], ["/finance/tax", "Tax returns"], ["/etims", "KRA eTIMS"], ["/my/imprests", "My imprests"], ["/my/advances", "My advances"]] },
  { key: "budget", label: "Budget", icon: "layers", links: [
    ["/budget/prep", "Preparation"], ["/budget", "Approved & revisions"], ["/budget/actuals", "Actuals"], ["/budget/monitoring", "Monitoring"], ["/budget/control", "Budget control"], ["/budget/requisitions", "Requisitions"], ["/procurement", "Procurement"], ["/my/committees", "My committees"], ["/my/materials", "My materials"]] },
  { key: "perf", label: "Performance", icon: "chart", links: [
    ["/perf", "Overview"], ["/perf/dash/FIN", "Departments"], ["/perf/entry", "KPI entry & imports"], ["/perf/settings", "Targets"]] },
  { key: "waris", label: "WASREB", icon: "drop", links: WARIS_LINKS.map(([k, l]) => [`/waris/${k}`, l] as [string, string]) },
  { key: "system", label: "Admin", icon: "gear", links: [
    ["/settings", "Settings"], ["/admin", "Users & rights"], ["/admin/access", "Access reviews & SoD"], ["/admin/security", "Security & SoD rules"], ["/records", "Document library"], ["/integrations", "Integrations"], ["/admin/mobile", "Employee mobile app"], ["/admin/backups", "Backups"], ["/admin/phase-gates", "Phase gates"], ["/admin/audit", "Audit trail"], ["/audit", "Change log"],
    "Billing setup",
    ["/config/tariffs", "Tariffs"], ["/config/sewer-methods", "Sewer billing"], ["/cis/settings", "Billing settings"], ["/cis/collections/policy", "Collections policy"]] },
];

const isLink = (i: Item): i is [string, string] => typeof i !== "string";
const matches = (path: string, to: string) => path === to || path.startsWith(to + "/");

/** The menu entry for a path: the group and the most specific matching link. */
export function locate(path: string): { group: Group; label: string } | null {
  let best: { group: Group; label: string; len: number } | null = null;
  for (const g of NAV) for (const i of g.links) if (isLink(i) && matches(path, i[0]) && (!best || i[0].length > best.len)) best = { group: g, label: i[1], len: i[0].length };
  return best;
}
const groupOf = (path: string) => locate(path)?.group.key ?? null;
const EXACT = new Set(["/perf", "/budget", "/admin", "/cis/payments"]);

const stored = (k: string, d: string) => { try { return localStorage.getItem(k) ?? d; } catch { return d; } };
const store = (k: string, v: string) => { try { localStorage.setItem(k, v); } catch { /* private mode */ } };

/** Width state for the shell: "full" (labels) or "rail" (icons only). */
export function useSidebarMode() {
  const [mode, setMode] = useState<"full" | "rail">(() =>
    stored("sidebar", window.innerWidth < 1100 ? "rail" : "full") as any);
  const toggle = () => setMode((m) => { const n = m === "full" ? "rail" : "full"; store("sidebar", n); return n; });
  useEffect(() => {
    const h = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "b") { e.preventDefault(); toggle(); }
    };
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  }, []);
  return { mode, toggle };
}

export default function Sidebar({ mode, toggle }: { mode: "full" | "rail"; toggle: () => void }) {
  const { pathname } = useLocation();
  const current = groupOf(pathname);
  // only the section you are in stays open; leaving it folds it away
  const [open, setOpen] = useState<string | null>(current);
  useEffect(() => setOpen(current), [current]);
  // after choosing a link from a pop-out menu, drop focus so the pop-out closes
  useEffect(() => { if (mode === "rail") (document.activeElement as HTMLElement | null)?.blur?.(); }, [pathname, mode]);
  const { active } = useUploads();
  const rail = mode === "rail";
  const { me, can, signOut, reload } = useAuth();
  const [pw, setPw] = useState(false);
  // v4.19: what waits for my decision, refreshed every two minutes and when a page changes
  const loc = useLocation();
  const [waiting, setWaiting] = useState<{ total: number; overdue: number }>({ total: 0, overdue: 0 });
  useEffect(() => {
    if (!me) return;
    let live = true;
    const load = () => get<any>("/approvals/inbox/count").then((c) => { if (live) setWaiting(c); }).catch(() => { /* not critical */ });
    load();
    const t = window.setInterval(load, 120000);
    return () => { live = false; window.clearInterval(t); };
  }, [me, loc.pathname]);
  // keep the links this user may open; drop captions with nothing under them
  const nav = NAV.map((g) => {
    const kept = g.links.filter((i) => !isLink(i) || can(moduleOf(i[0])));
    return { ...g, links: kept.filter((i, k) => isLink(i) || (k + 1 < kept.length && isLink(kept[k + 1]))) };
  }).filter((g) => g.links.some(isLink));
  const items = (links: Item[]) => links.map((i, k) => isLink(i)
    ? <NavLink key={i[0]} to={i[0]} end={EXACT.has(i[0])}>{i[1]}</NavLink>
    : <div key={"c" + k} className="nav-cap">{i}</div>);

  return (
    <nav className={`side ${rail ? "rail" : ""}`}>
      <div className="brand-row">
        <div className="brand-mark"><Icon name="drop" size={18} /></div>
        {!rail && <div className="brand">{BRAND.name}<small>{BRAND.tagline}</small></div>}
        <button className="side-toggle" onClick={toggle} title={rail ? "Show menu (Ctrl+B)" : "Hide menu (Ctrl+B)"}
                aria-label={rail ? "Expand menu" : "Collapse menu"}>
          <Icon name="panel" size={18} />
        </button>
      </div>

      <NavLink to="/" end className="top-link" title={rail ? "Dashboard" : undefined}>
        <Icon name="home" /><span className="lbl">Dashboard</span>
      </NavLink>
      <NavLink to="/approvals" className="top-link" title={rail ? `Approvals (${waiting.total})` : undefined}>
        <Icon name="check" /><span className="lbl">Approvals</span>
        {waiting.total > 0 && <span className={`nav-badge ${waiting.overdue ? "bad" : ""}`} title={`${waiting.total} waiting for you${waiting.overdue ? `, ${waiting.overdue} overdue` : ""}`}>{waiting.total}</span>}
      </NavLink>

      {nav.map((g) => {
        const isOpen = open === g.key;
        const here = current === g.key;
        const badge = g.key === "data" && active > 0;
        return (
          <div key={g.key} className={`grp ${isOpen ? "open" : ""} ${here ? "here" : ""}`}>
            <button className="grp-head" onClick={() => setOpen(isOpen ? null : g.key)} aria-expanded={isOpen}>
              <Icon name={g.icon} />
              <span className="lbl">{g.label}</span>
              {badge && <span className="nav-badge" title={`${active} upload(s) in progress`}>{active}</span>}
              <span className="chev"><Icon name="chevron" size={14} /></span>
            </button>
            {!rail && isOpen && (
              <div className="grp-links">{items(g.links)}</div>
            )}
            {rail && (
              <div className="flyout">
                <div className="fly-title">{g.label}</div>
                {items(g.links)}
              </div>
            )}
          </div>
        );
      })}
      {me && (
        <div className="me-box" title={`${me.full_name} · ${me.profile}`}>
          {!rail && <><div className="me-name">{me.full_name}</div><div className="me-prof">{me.username} · {me.profile}</div></>}
          <div className="me-actions">
            {!rail && <button className="link" onClick={() => setPw(true)}>Change password</button>}
            <button className="link" onClick={signOut} title="Sign out">{rail ? "⎋" : "Sign out"}</button>
          </div>
        </div>
      )}
      {pw && me && <div className="modal-back"><div className="modal" style={{ width: 420 }}><ChangePassword me={me} onDone={() => { setPw(false); reload(); }} onCancel={() => setPw(false)} /></div></div>}
    </nav>
  );
}
