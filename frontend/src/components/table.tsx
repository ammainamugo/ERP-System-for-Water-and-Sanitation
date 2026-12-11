import { ReactNode, useEffect, useMemo, useState } from "react";

/** A value that follows `value` after the user stops typing for `ms`. */
export function useDebounced<T>(value: T, ms = 300): T {
  const [v, setV] = useState(value);
  useEffect(() => { const t = setTimeout(() => setV(value), ms); return () => clearTimeout(t); }, [value, ms]);
  return v;
}

type Dir = "asc" | "desc";
/** Client-side sorting for a list: click a header once for ascending, again for descending, a third time to clear. */
export function useSort<T>(rows: T[], initial?: { key: string; dir: Dir }) {
  const [sort, setSort] = useState<{ key: string; dir: Dir } | null>(initial ?? null);
  const sorted = useMemo(() => {
    if (!sort) return rows;
    const k = sort.key, m = sort.dir === "asc" ? 1 : -1;
    return [...rows].sort((a: any, b: any) => {
      const x = a?.[k], y = b?.[k];
      if (x == null && y == null) return 0;
      if (x == null) return 1;
      if (y == null) return -1;
      const nx = Number(x), ny = Number(y);
      if (!Number.isNaN(nx) && !Number.isNaN(ny) && x !== "" && y !== "") return (nx - ny) * m;
      return String(x).localeCompare(String(y)) * m;
    });
  }, [rows, sort]);
  const toggle = (key: string) => setSort((s) => !s || s.key !== key ? { key, dir: "asc" } : s.dir === "asc" ? { key, dir: "desc" } : null);
  return { sorted, sort, toggle };
}

/** A sortable column header. */
export function Th({ k, s, children, className = "", title }: { k: string; s: { sort: { key: string; dir: Dir } | null; toggle: (k: string) => void }; children: ReactNode; className?: string; title?: string }) {
  const on = s.sort?.key === k;
  return (
    <th className={`sortable ${className} ${on ? "sorted" : ""}`} onClick={() => s.toggle(k)} title={title ?? "Sort"} aria-sort={on ? (s.sort!.dir === "asc" ? "ascending" : "descending") : "none"}>
      {children}<span className="sort-ind">{on ? (s.sort!.dir === "asc" ? "▲" : "▼") : "↕"}</span>
    </th>
  );
}
