import { ReactNode, useCallback, useEffect, useState } from "react";
import { get } from "../api";
import { month } from "../format";

export function useApi<T = any>(path: string | null, deps: any[] = []) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const load = useCallback(() => {
    if (!path) return;
    setLoading(true);
    setError(null);
    get<T>(path)
      .then(setData)
      .catch((e) => setError(e.message))
      .finally(() => setLoading(false));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [path, ...deps]);
  useEffect(load, [load]);
  return { data, error, loading, reload: load, setData };
}

export function Stat({ label, value, hint, tone, click, onClick }: { label: string; value: ReactNode; hint?: ReactNode; tone?: "ok" | "bad" | "warn"; click?: boolean; onClick?: () => void }) {
  return (
    <div className={`stat ${tone ?? ""} ${click || onClick ? "click" : ""}`} onClick={onClick} role={onClick ? "button" : undefined} tabIndex={onClick ? 0 : undefined}
      onKeyDown={onClick ? (e) => { if (e.key === "Enter") onClick(); } : undefined}>
      <div className="label">{label}</div>
      <div className="value">{value}</div>
      {hint && <div className="hint">{hint}</div>}
    </div>
  );
}

export const Loading = ({ what = "Loading" }: { what?: string }) => <div className="loading">{what}…</div>;
export const ErrorBox = ({ error }: { error: string | null }) => (error ? <div className="err">{error}</div> : null);

export function PeriodSelect({ label, value, options, onChange, allowEmpty }: {
  label: string; value: string; options: string[]; onChange: (v: string) => void; allowEmpty?: boolean;
}) {
  return (
    <label className="f">
      {label}
      <select value={value} onChange={(e) => onChange(e.target.value)}>
        {allowEmpty && <option value="">–</option>}
        {[...options].reverse().map((p) => (
          <option key={p} value={p}>{month(p)}</option>
        ))}
      </select>
    </label>
  );
}

export function Tabs({ tabs, value, onChange }: { tabs: [string, string][]; value: string; onChange: (v: string) => void }) {
  return (
    <div className="tabs">
      {tabs.map(([k, l]) => (
        <button key={k} className={k === value ? "on" : ""} onClick={() => onChange(k)}>{l}</button>
      ))}
    </div>
  );
}

export function PageHeader({ title, sub, actions }: { title: string; sub?: ReactNode; actions?: ReactNode }) {
  return (
    <div style={{ display: "flex", alignItems: "flex-start", gap: 12 }}>
      <div style={{ flex: 1 }}>
        <h1>{title}</h1>
        {sub && <div className="sub">{sub}</div>}
      </div>
      {actions}
    </div>
  );
}
