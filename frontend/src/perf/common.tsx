import { ReactNode, useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { post, qs } from "../api";
import { useApi } from "../components/ui";
import { reviewer } from "../components/ReviewPanel";
import { n0, n2 } from "../format";
import { Icon } from "../icons";
import { useNotify } from "../notify";

export const MONTHS = ["Jul", "Aug", "Sep", "Oct", "Nov", "Dec", "Jan", "Feb", "Mar", "Apr", "May", "Jun"];
export const user = reviewer;

export type Meta = {
  fy: number; fy_label: string; fys: { fy: number; label: string }[]; months: string[]; reporting_month: string;
  current_version: any; versions: any[]; departments: { code: string; name: string; sort: number }[];
  phasings: Record<string, string>; settings: any; data_months: string[];
};

/** Financial year + month (+ version) kept in the address bar so views can be shared. */
export function usePeriod() {
  const [sp, setSp] = useSearchParams();
  const fy = sp.get("fy") ? Number(sp.get("fy")) : undefined;
  const meta = useApi<Meta>(`/perf/meta?${qs({ fy })}`, [fy]);
  const m = meta.data;
  const month = sp.get("month") ?? m?.reporting_month ?? "";
  const version = sp.get("version") ?? "";
  const set = (k: Record<string, string | number | null>) => {
    const n = new URLSearchParams(sp);
    for (const [key, v] of Object.entries(k)) { if (v === null || v === "") n.delete(key); else n.set(key, String(v)); }
    setSp(n, { replace: true });
  };
  return { meta: m, metaState: meta, fy: m?.fy ?? fy, month, version, set, sp };
}

export function PeriodBar({ p, withVersion = false, children, monthLabel = "Month" }: {
  p: ReturnType<typeof usePeriod>; withVersion?: boolean; children?: ReactNode; monthLabel?: string;
}) {
  const m = p.meta;
  if (!m) return null;
  return (
    <div className="card filters">
      <div className="filter-row">
        <label className="f">Financial year
          <select value={m.fy} onChange={(e) => p.set({ fy: e.target.value, month: null, version: null })}>
            {m.fys.map((y) => <option key={y.fy} value={y.fy}>FY {y.label}</option>)}
          </select>
        </label>
        <label className="f">{monthLabel}
          <select value={p.month} onChange={(e) => p.set({ month: e.target.value })}>
            {m.months.map((x, i) => <option key={x} value={x}>{MONTHS[i]} {x.slice(0, 4)}{x === m.reporting_month ? "  (latest)" : ""}</option>)}
          </select>
        </label>
        {withVersion && (
          <label className="f">Budget
            <select value={p.version} onChange={(e) => p.set({ version: e.target.value })}>
              <option value="">In force: {m.current_version?.name ?? "–"}</option>
              {m.versions.filter((v) => v.id !== m.current_version?.id).map((v) => (
                <option key={v.id} value={v.id}>{v.name} ({v.status.toLowerCase()})</option>))}
            </select>
          </label>
        )}
        {children}
      </div>
    </div>
  );
}

export const isPct = (unit?: string | null) => (unit ?? "").trim() === "%";

/** Format a KPI value by its unit. */
export function fmtv(v: any, unit?: string | null) {
  if (v === null || v === undefined || Number.isNaN(Number(v))) return "–";
  const x = Number(v);
  if (isPct(unit)) return `${(x * 100).toFixed(1)}%`;
  if ((unit ?? "").toLowerCase().startsWith("day")) return `${Math.round(x)}`;
  if (Math.abs(x) < 100 && Math.round(x) !== x) return n2(x);
  return n0(x);
}

export const fmtPi = (v: any) => (v === null || v === undefined ? "–" : `${Math.round(Number(v) * 100)}%`);

export function Rag({ rag, title }: { rag?: string | null; title?: string }) {
  return <span className={`rag rag-${rag ?? "none"}`} title={title ?? (rag ? rag : "no target or no figure yet")} />;
}

export function PiCell({ pi, rag }: { pi: any; rag?: string | null }) {
  return <td className={`pi pi-${rag ?? "none"}`}>{fmtPi(pi)}</td>;
}

export function KindTag({ kind }: { kind: string }) {
  const map: Record<string, [string, string]> = {
    auto: ["sys", "From the billing data"], budget: ["bud", "From budget-line actuals"],
    formula: ["fx", "Worked out from other indicators"], entered: ["in", "Entered / imported"],
  };
  const [t, title] = map[kind] ?? ["", ""];
  return <span className={`ktag k-${kind}`} title={title}>{t}</span>;
}

/** Upload a file to an import endpoint and report the result. */
export function ImportButton({ label, path, fields, onDone }: {
  label: string; path: string; fields: Record<string, any>; onDone?: () => void;
}) {
  const notify = useNotify();
  const [busy, setBusy] = useState(false);
  const pick = () => {
    const inp = document.createElement("input");
    inp.type = "file";
    inp.accept = ".xlsx";
    inp.onchange = async () => {
      const f = inp.files?.[0];
      if (!f) return;
      const fd = new FormData();
      Object.entries(fields).forEach(([k, v]) => v !== undefined && v !== null && fd.append(k, String(v)));
      fd.append("file", f);
      fd.append("by", user.get());
      setBusy(true);
      try {
        const r: any = await post(path, fd);
        const n = r.saved ?? (r.changed ?? 0) + (r.added ?? 0);
        notify({
          tone: r.error_count ? "warning" : "success",
          title: `${f.name}: ${n} figure(s) saved${r.deleted ? `, ${r.deleted} removed` : ""}`,
          text: [r.locked ? `${r.locked} row(s) for system-worked indicators or lines were not imported (they cannot be typed in).` : "",
            r.ignored ? `${r.ignored} figure(s) for other months left out (the template is for ${new Date(r.month).toLocaleDateString("en-GB", { month: "long", year: "numeric" })}).` : "",
            r.error_count ? `${r.error_count} row(s) skipped: ${r.errors.filter((x: string) => !/were left out$/.test(x)).slice(0, 4).join("; ")}${r.error_count > 4 ? " …" : ""}` : ""]
            .filter(Boolean).join(" ") || undefined,
        });
        onDone?.();
      } catch (e: any) {
        notify({ tone: "error", title: "Import failed", text: e.message });
      } finally { setBusy(false); }
    };
    inp.click();
  };
  return <button className="secondary" onClick={pick} disabled={busy}><Icon name="upload" size={15} /> {busy ? "Importing…" : label}</button>;
}

/** Small "who is making this change" field, remembered in the browser. */
export function useBy(): [string, (v: string) => void] {
  const [by, setBy] = useState(user.get());
  useEffect(() => { user.set(by); }, [by]);
  return [by, setBy];
}

export const ragText = (r?: string | null) => (r === "green" ? "On target" : r === "amber" ? "Close to target" : r === "red" ? "Off target" : "No target / data");
