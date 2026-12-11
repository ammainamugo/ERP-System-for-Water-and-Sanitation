import { useEffect, useState } from "react";
import { get } from "../api";

export const lower = (s?: string | null) => (s ?? "").replace(/_/g, " ").toLowerCase();

export const STATUS_LABEL: Record<string, string> = {
  NEW: "New", VALIDATED: "Validated", ASSIGNED: "Assigned", IN_PROGRESS: "In progress", AWAITING_CUSTOMER: "Waiting: customer",
  AWAITING_THIRD_PARTY: "Waiting: third party", RESOLVED: "Resolved", CLOSED: "Closed", CANCELLED: "Cancelled",
};
const STATUS_TONE: Record<string, string> = { NEW: "info", VALIDATED: "info", ASSIGNED: "", IN_PROGRESS: "", AWAITING_CUSTOMER: "warn",
  AWAITING_THIRD_PARTY: "warn", RESOLVED: "ok", CLOSED: "ok", CANCELLED: "" };
export const TicketStatus = ({ s }: { s: string }) => <span className={`badge ${STATUS_TONE[s] ?? ""}`}>{STATUS_LABEL[s] ?? lower(s)}</span>;

const PRIO_TONE: Record<string, string> = { P1: "bad", P2: "warn", P3: "info", P4: "" };
export const Prio = ({ p }: { p: string }) => <span className={`badge ${PRIO_TONE[p] ?? ""}`} title={{ P1: "Critical", P2: "High", P3: "Medium", P4: "Low" }[p]}>{p}</span>;

/** Time left on the resolution clock: green, amber from 75 %, red when overdue; grey when paused or finished. */
export function SlaChip({ t }: { t: any }) {
  const s = t.sla ?? {};
  if (["RESOLVED", "CLOSED", "CANCELLED"].includes(t.status)) {
    if (t.status === "CANCELLED" || !t.resolved_at || !t.resolution_due) return <span className="sla-chip done">–</span>;
    const late = new Date(t.resolved_at) > new Date(t.resolution_due);
    return <span className={`sla-chip ${late ? "late" : "done"}`}>{late ? "resolved late" : "in time"}</span>;
  }
  if (s.pct === null || s.pct === undefined) return <span className="sla-chip done">no limit</span>;
  if (s.paused) return <span className="sla-chip paused" title="Clock paused while waiting">⏸ {s.remaining} left</span>;
  const tone = s.overdue ? "late" : s.pct >= 75 ? "risk" : "fine";
  return (
    <span className={`sla-chip ${tone}`} title={`${s.pct}% of the resolution time used`}>
      <i style={{ width: `${Math.min(100, s.pct)}%` }} />
      <span>{s.overdue ? `${s.remaining} over` : `${s.remaining} left`}</span>
    </span>
  );
}

export const when = (s?: string | null) => s ? new Date(s).toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "–";
export const ago = (s?: string | null) => {
  if (!s) return "";
  const m = Math.round((Date.now() - new Date(s).getTime()) / 60000);
  if (m < 60) return `${m} min ago`;
  if (m < 1440) return `${Math.round(m / 60)} h ago`;
  return `${Math.round(m / 1440)} d ago`;
};
export const fmtMins = (m?: number | null) => {
  if (m === null || m === undefined) return "–";
  if (m >= 1440 && m % 1440 === 0) return `${m / 1440} d`;
  if (m >= 60) return `${Math.floor(m / 60)} h${m % 60 ? ` ${m % 60} min` : ""}`;
  return `${m} min`;
};

let cache: Promise<any> | null = null;
/** Categories, lists, departments, users and the signed-in user's CRM rights (loaded once per page load). */
export function useCrmOptions() {
  const [o, setO] = useState<any>(null);
  useEffect(() => {
    cache = cache ?? get("/crm/options").catch((e) => { cache = null; throw e; });
    cache.then(setO).catch(() => setO({ error: true }));
  }, []);
  return o;
}
export const resetCrmOptions = () => { cache = null; };
export const has = (o: any, m: string, a = "view") => !!o?.rights?.[m]?.includes(a);
