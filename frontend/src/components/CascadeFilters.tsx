import { useEffect, useMemo, useState } from "react";
import { Icon } from "../icons";
import MultiSelect from "./MultiSelect";

const SEP = "␟";

/** Table filters that follow the grouping: one dropdown per grouping level. Level 1 lists its values A-Z;
 *  each next level lists its values under every value chosen above it (CBD › CA, CBD › ON, then CCCR › …). */
export function useCascade(rows: any[], dimCols: string[], resetKey: string) {
  const [sel, setSel] = useState<string[][]>([]);
  useEffect(() => setSel([]), [resetKey]);
  const prefix = (r: any, k: number) => dimCols.slice(0, k + 1).map((c) => String(r[c] ?? "(blank)")).join(SEP);
  const passes = (r: any, upto: number) => sel.slice(0, upto).every((vals, k) => !vals?.length || vals.includes(prefix(r, k)));
  const levelOpts = useMemo(() => dimCols.map((_, k) => {
    const keys = new Map<string, string[]>();
    for (const r of rows) if (passes(r, k)) keys.set(prefix(r, k), dimCols.slice(0, k + 1).map((x) => String(r[x] ?? "(blank)")));
    return [...keys.entries()]
      .sort((a, b) => a[1].map((x, i) => x.localeCompare(b[1][i])).find((v) => v !== 0) ?? 0)
      .map(([value, parts]) => ({ value, label: parts[k], group: k ? parts.slice(0, k).join(" › ") : undefined }));
  }), [rows, sel, dimCols.join()]);
  const active = sel.some((v) => v?.length);
  const filtered = useMemo(() => (active ? rows.filter((r) => passes(r, dimCols.length)) : rows), [rows, sel]);
  const setLevel = (k: number, v: string[]) => {
    const n = [...sel]; n[k] = v;
    for (let j = k + 1; j < n.length; j++) if (n[j]?.length) n[j] = n[j].filter((x) => v.length === 0 || v.some((p) => x.startsWith(p + SEP)));
    setSel(n);
  };
  return { sel, setLevel, clear: () => setSel([]), levelOpts, active, filtered };
}

export function CascadeBar({ c, dimCols, label, onChange, extra }: {
  c: ReturnType<typeof useCascade>; dimCols: string[]; label: (col: string) => string; onChange?: () => void; extra?: any;
}) {
  if (!dimCols.length) return null;
  return (
    <div className="dyn-filters">
      <span className="muted dyn-label">Table filters</span>
      {dimCols.map((col, k) => (
        <MultiSelect key={col} label={`${k + 1}. ${label(col)}${k ? ` (by ${dimCols.slice(0, k).map(label).join(" › ").toLowerCase()})` : ""}`}
          options={c.levelOpts[k]} value={c.sel[k] ?? []} onChange={(v) => { c.setLevel(k, v); onChange?.(); }} width={k ? 260 : 200} />))}
      {c.active && <button className="ghost small" onClick={c.clear}><Icon name="x" size={14} /> Clear table filters</button>}
      {c.active && extra}
    </div>
  );
}

export function downloadCsv(name: string, head: string[], lines: any[][]) {
  const esc = (v: any) => { const x = v === null || v === undefined ? "" : String(v); return /[",\n]/.test(x) ? `"${x.replace(/"/g, '""')}"` : x; };
  const text = [head.map(esc).join(","), ...lines.map((l) => l.map(esc).join(","))].join("\n");
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([text], { type: "text/csv" }));
  a.download = name;
  a.click();
}
