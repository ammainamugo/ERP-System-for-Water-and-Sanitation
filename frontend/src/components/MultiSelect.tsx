import { useEffect, useMemo, useRef, useState } from "react";

export type Opt = { value: string; label?: string; group?: string };

/** Dropdown of checkboxes: nothing ticked means "All". */
export default function MultiSelect({ label, options, value, onChange, width = 170 }: {
  label: string; options: Opt[]; value: string[]; onChange: (v: string[]) => void; width?: number;
}) {
  const [open, setOpen] = useState(false);
  const [q, setQ] = useState("");
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const h = (e: MouseEvent) => { if (!box.current?.contains(e.target as Node)) setOpen(false); };
    const k = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("mousedown", h);
    document.addEventListener("keydown", k);
    return () => { document.removeEventListener("mousedown", h); document.removeEventListener("keydown", k); };
  }, [open]);

  const shown = useMemo(() => {
    const t = q.trim().toLowerCase();
    return t ? options.filter((o) => (o.label ?? o.value).toLowerCase().includes(t) || (o.group ?? "").toLowerCase().includes(t)) : options;
  }, [options, q]);
  const sel = new Set(value);
  const toggle = (v: string) => onChange(sel.has(v) ? value.filter((x) => x !== v) : [...value, v]);
  const summary = value.length === 0 ? "All"
    : value.length === 1 ? (options.find((o) => o.value === value[0])?.label ?? value[0])
    : `${value.length} selected`;

  let lastGroup: string | undefined;
  return (
    <div className="ms" ref={box} style={{ width }}>
      <span className="ms-label">{label}</span>
      <button type="button" className={`ms-btn ${value.length ? "on" : ""}`} onClick={() => setOpen(!open)} aria-expanded={open}>
        <span className="ms-sum">{summary}</span><span className="ms-caret">▾</span>
      </button>
      {open && (
        <div className="ms-pop">
          {options.length > 8 && <input type="search" placeholder="Search…" value={q} autoFocus onChange={(e) => setQ(e.target.value)} />}
          <div className="ms-actions">
            <button type="button" className="ghost small" onClick={() => onChange([])}>All (no filter)</button>
            {q && <button type="button" className="ghost small"
              onClick={() => onChange(Array.from(new Set([...value, ...shown.map((o) => o.value)])))}>Tick shown</button>}
          </div>
          <div className="ms-list">
            {shown.length === 0 && <div className="muted" style={{ padding: 8 }}>No matches</div>}
            {shown.map((o) => {
              const head = o.group && o.group !== lastGroup ? o.group : null;
              lastGroup = o.group;
              return (
                <div key={o.value}>
                  {head && <div className="ms-group">{head}</div>}
                  <label className="ms-opt">
                    <input type="checkbox" checked={sel.has(o.value)} onChange={() => toggle(o.value)} />
                    <span>{o.label ?? o.value}</span>
                  </label>
                </div>
              );
            })}
          </div>
        </div>
      )}
    </div>
  );
}
