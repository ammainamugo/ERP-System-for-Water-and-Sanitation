import { Fragment, ReactNode, useEffect, useMemo, useState } from "react";
import { download, qs } from "../api";
import { ErrorBox, Loading, useApi } from "../components/ui";
import { compact, n0 } from "../format";
import { Icon } from "../icons";
import { MONTHS } from "./common";

export type SNode = { id: string; label: string; values: (number | null)[]; children?: SNode[]; leaf?: any; note?: string };
export type Ctx = { fy: number; version?: string | number | null; months: string[] };
type Open = { node: SNode; kind: "budget" | "actual"; i: number; to?: boolean };

/** Map of every node in a tree by its id without the budget/actual prefix, so budget and actual rows line up. */
export function indexTree(nodes: SNode[] | undefined) {
  const m: Record<string, SNode> = {};
  const walk = (ns?: SNode[]) => ns?.forEach((n) => { m[n.id.replace(/^(budget|actual):/, "")] = n; walk(n.children); });
  walk(nodes);
  return m;
}
export const key = (n: SNode) => n.id.replace(/^(budget|actual):/, "");

/** Expand / collapse state shared by a table. */
export function useExpand() {
  const [open, setOpen] = useState<Set<string>>(new Set());
  const toggle = (k: string) => setOpen((s) => { const n = new Set(s); n.has(k) ? n.delete(k) : n.add(k); return n; });
  return { open, toggle, all: (ks: string[]) => setOpen(new Set(ks)), none: () => setOpen(new Set()) };
}

export function Chevron({ on, show, onClick }: { on: boolean; show: boolean; onClick: () => void }) {
  if (!show) return <span className="chev-sp" />;
  return <button className={`chev ${on ? "on" : ""}`} onClick={(e) => { e.stopPropagation(); onClick(); }} aria-label={on ? "Collapse" : "Expand"}>
    <Icon name="chevron" size={13} /></button>;
}

/** A clickable figure: opens the drill-down for this node and month. */
export function Fig({ v, onOpen, full, className }: { v: number | null | undefined; onOpen?: () => void; full?: boolean; className?: string }) {
  if (v === null || v === undefined) return <span className="muted">–</span>;
  const txt = full ? n0(v) : compact(v);
  return onOpen ? <button className={`fig ${className ?? ""}`} onClick={onOpen} title={`${n0(v)} - click to see what makes it up`}>{txt}</button>
    : <span className={className}>{txt}</span>;
}

/** The pop-up: a total lists its parts (each opens further); a budget line, receipts or loan repayment shows the original records. */
export function DrillModal({ ctx, start, onClose }: { ctx: Ctx; start: Open; onClose: () => void }) {
  const [stack, setStack] = useState<Open[]>([start]);
  useEffect(() => {
    const k = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    document.addEventListener("keydown", k);
    return () => document.removeEventListener("keydown", k);
  }, [onClose]);
  const cur = stack[stack.length - 1];
  const push = (o: Open) => setStack([...stack, o]);
  const monthLabel = (i: number) => `${MONTHS[i]} ${ctx.months[i]?.slice(0, 4) ?? ""}`;
  const v = cur.node.values[cur.i];
  return (
    <div className="modal-back" onClick={onClose}>
      <div className="modal wide drill" onClick={(e) => e.stopPropagation()} role="dialog" aria-modal="true">
        <div className="modal-head">
          <div style={{ flex: 1, minWidth: 0 }}>
            <div className="crumbs">{stack.map((s, j) => (
              <Fragment key={j}>{j > 0 && <span className="muted"> › </span>}
                {j < stack.length - 1 ? <button className="linkish" onClick={() => setStack(stack.slice(0, j + 1))}>{s.node.label}</button> : <b>{s.node.label}</b>}</Fragment>))}</div>
            <h2 style={{ margin: "4px 0 0" }}>{n0(v)}<span className="muted" style={{ fontWeight: 400, fontSize: 14, marginLeft: 8 }}>
              {cur.kind === "budget" ? "budget" : "actual"} · {cur.to ? `to ${monthLabel(cur.i)}` : monthLabel(cur.i)}</span></h2>
          </div>
          <button className="ghost" onClick={onClose} aria-label="Close"><Icon name="x" size={18} /></button>
        </div>
        {cur.node.children?.length ? <Parts cur={cur} push={push} />
          : cur.node.leaf?.cumulative ? <ByMonth cur={cur} push={push} monthLabel={monthLabel} />
          : cur.node.leaf ? <Leaf ctx={ctx} cur={cur} monthLabel={monthLabel} />
          : <p className="muted">This figure is worked out from the other rows of the statement and has no further detail.</p>}
      </div>
    </div>
  );
}

function Parts({ cur, push }: { cur: Open; push: (o: Open) => void }) {
  const [hideZero, setHideZero] = useState(true);
  const kids = cur.node.children!;
  const total = cur.node.values[cur.i] ?? 0;
  const shown = kids.filter((c) => !hideZero || Math.abs(c.values[cur.i] ?? 0) > 0.005);
  return (
    <>
      <div className="toolbar" style={{ margin: "10px 0" }}>
        <span className="muted">{kids.length} part{kids.length === 1 ? "" : "s"} add up to this figure. Click a part to open it.</span>
        <span className="spacer" />
        <label className="chk"><input type="checkbox" checked={hideZero} onChange={(e) => setHideZero(e.target.checked)} /> Hide zero parts</label>
      </div>
      <div className="tbl-wrap" style={{ maxHeight: "60vh" }}>
        <table>
          <thead><tr><th className="l">Part</th><th>Amount</th><th>Share</th><th /></tr></thead>
          <tbody>
            {shown.map((c) => {
              const x = c.values[cur.i] ?? 0;
              const more = !!(c.children?.length || c.leaf && c.leaf.type !== "opening");
              return (
                <tr key={c.id} className={more ? "clickable" : ""} onClick={() => more && push({ node: c, kind: cur.kind, i: cur.i, to: cur.to })}>
                  <td className="l">{c.label}</td>
                  <td className={x < 0 ? "neg" : ""}>{n0(x)}</td>
                  <td className="muted">{total ? `${((x / total) * 100).toFixed(1)}%` : "–"}</td>
                  <td>{more && <Icon name="chevron" size={13} />}</td>
                </tr>);
            })}
            <tr className="total"><td className="l">Total</td><td>{n0(total)}</td><td /><td /></tr>
          </tbody>
        </table>
      </div>
    </>
  );
}

/** A balance-sheet movement is a total to date: show it month by month, each month opening its records. */
function ByMonth({ cur, push, monthLabel }: { cur: Open; push: (o: Open) => void; monthLabel: (i: number) => string }) {
  const vals = cur.node.values;
  const rows = Array.from({ length: cur.i + 1 }, (_, j) => ({ j, m: (vals[j] ?? 0) - (j ? vals[j - 1] ?? 0 : 0) }));
  const monthly: SNode = { ...cur.node, leaf: { ...cur.node.leaf, cumulative: false }, values: rows.map((r) => r.m) };
  return (
    <>
      <p className="muted" style={{ margin: "10px 0" }}>This balance-sheet figure is the total from July to {monthLabel(cur.i)}. Click a month for its records.</p>
      <table>
        <thead><tr><th className="l">Month</th><th>Amount</th><th>To date</th><th /></tr></thead>
        <tbody>
          {rows.map(({ j, m }) => (
            <tr key={j} className="clickable" onClick={() => push({ node: { ...monthly, label: `${cur.node.label.replace(/ to date$/, "")} · ${MONTHS[j]}` }, kind: cur.kind, i: j })}>
              <td className="l">{monthLabel(j)}</td><td className={m < 0 ? "neg" : ""}>{n0(m)}</td><td className="muted">{n0(vals[j])}</td><td><Icon name="chevron" size={13} /></td></tr>))}
        </tbody>
      </table>
    </>
  );
}

function Leaf({ ctx, cur, monthLabel }: { ctx: Ctx; cur: Open; monthLabel: (i: number) => string }) {
  const lf = cur.node.leaf;
  const sign = lf.sign ?? 1;
  const q = qs({ fy: ctx.fy, version: ctx.version ?? undefined, kind: cur.kind, type: lf.type, code: lf.code, month: cur.i });
  const d = useApi<any>(lf.type === "opening" ? null : `/perf/statements/drill?${q}`, [q]);
  if (lf.type === "opening") return <p className="muted" style={{ marginTop: 12 }}>An opening balance at 30 June, entered under Financial statements › Opening balances.</p>;
  if (!d.data) return d.error ? <ErrorBox error={d.error} /> : <Loading what="Original data" />;
  const x = d.data;
  return (
    <div className="leaf">
      {x.line && <div className="leaf-meta">
        <span className="code">{x.line.code}</span> <b>{x.line.name}</b> · {x.line.section} › {x.line.grp}{x.line.dept ? ` · ${x.line.dept}` : ""}
        {sign < 0 && <span className="muted"> · shown as a deduction in the statement</span>}
      </div>}
      {cur.kind === "budget" && x.line && <BudgetLeaf x={x} i={cur.i} />}
      {cur.kind === "actual" && <>
        {x.basis && <div className="info" style={{ marginTop: 10 }}>{x.basis}</div>}
        {x.source && <div className="muted small-note" style={{ margin: "8px 0" }}>{x.source}</div>}
        {x.type === "loan" && <table><tbody>{x.entries.map((e: any) => <tr key={e.label}><td className="l">{e.label}</td><td>{n0(e.amount)}</td></tr>)}</tbody></table>}
        {x.entries?.length > 0 && x.type === "line" && <Section title="Figures typed in or imported">
          <table><thead><tr><th className="l">Date</th><th className="l">Type</th><th>Amount</th><th className="l">By</th><th className="l">When</th><th className="l">Note</th></tr></thead>
            <tbody>{x.entries.map((e: any, j: number) => (
              <tr key={j}><td className="l">{e.granularity === "M" ? monthLabel(cur.i) : new Date(e.day).toLocaleDateString("en-GB", { day: "numeric", month: "short" })}</td>
                <td className="l">{e.granularity === "M" ? "month" : "day"} · {String(e.source).toLowerCase()}</td><td>{n0(e.amount)}</td>
                <td className="l">{e.entered_by ?? ""}</td><td className="l muted">{new Date(e.entered_at).toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })}</td>
                <td className="l wrap small-note">{e.note ?? ""}</td></tr>))}</tbody></table>
        </Section>}
        {x.count !== undefined && <>
          <div className="toolbar" style={{ margin: "12px 0 6px" }}>
            <span><b>{n0(x.count)}</b> record{x.count === 1 ? "" : "s"} totalling <b>{n0(x.total)}</b></span>
            <span className="spacer" />
            {x.count > 0 && <button className="secondary small" onClick={() => download(`/perf/statements/drill/export?${q}`)}><Icon name="download" size={14} /> All records (Excel)</button>}
          </div>
          {x.summary?.length > 0 && <Section title="Summary">
            <div className="tbl-wrap" style={{ maxHeight: "32vh" }}><table><thead><tr>{Object.keys(x.summary[0]).filter((k) => k !== "amount" && k !== "records").map((k) => <th key={k} className="l">{k.replace(/_/g, " ")}</th>)}<th>Records</th><th>Amount</th></tr></thead>
              <tbody>{x.summary.map((r: any, j: number) => (
                <tr key={j}>{Object.entries(r).filter(([k]) => k !== "amount" && k !== "records").map(([k, val]: any) => <td key={k} className="l">{val || "–"}</td>)}
                  <td>{n0(r.records)}</td><td>{n0(r.amount)}</td></tr>))}</tbody></table></div>
          </Section>}
          {x.records?.length > 0 && <Section title={x.count > x.records.length ? `Records - the ${x.records.length} largest of ${n0(x.count)} (download for all)` : "Records"}>
            <Records rows={x.records} />
          </Section>}
        </>}
      </>}
    </div>
  );
}

function BudgetLeaf({ x, i }: { x: any; i: number }) {
  const max = Math.max(...x.months.map((m: number) => Math.abs(m)), 1);
  return (
    <>
      <div className="info" style={{ marginTop: 10 }}>Budget line of <b>{x.version.name}</b> ({x.version.status.toLowerCase()}).
        {x.source && <> Source: {x.source}.</>} Year total {n0(x.year)}.</div>
      <Section title="Month by month">
        <div className="mini-bars">{x.months.map((m: number, j: number) => (
          <div key={j} className={j === i ? "on" : ""} title={`${MONTHS[j]}: ${n0(m)}`}>
            <span style={{ height: `${(Math.abs(m) / max) * 100}%` }} /><small>{MONTHS[j][0]}</small></div>))}</div>
      </Section>
      {x.items?.length > 0 && <Section title={`Departmental items behind this line (${x.cycle})`}>
        <table><thead><tr><th className="l">Department</th><th className="l">Item</th><th>Qty × unit cost × times</th><th>Year</th><th>This month</th><th className="l">Status</th></tr></thead>
          <tbody>{x.items.map((r: any, j: number) => (
            <tr key={j}><td className="l">{r.dept}</td><td className="l">{r.description}{r.site ? <span className="muted"> · {r.site}</span> : null}</td>
              <td>{n0(r.qty)} × {n0(r.unit_cost)} × {Number(r.times)}</td><td>{n0(r.finance_amount ?? r.amount)}</td><td className="strong">{n0(r.month_amount)}</td>
              <td className="l small-note">{String(r.status).toLowerCase()}</td></tr>))}</tbody></table>
      </Section>}
      <Section title="Changes to this line">
        {x.changes?.length ? <table><thead><tr><th className="l">When</th><th className="l">Month</th><th>Old</th><th>New</th><th className="l">Reason</th><th className="l">By</th></tr></thead>
          <tbody>{x.changes.map((c: any, j: number) => (
            <tr key={j} className={c.month && c.month.slice(0, 7) === String(x.month).slice(0, 7) ? "sel-row" : ""}>
              <td className="l">{new Date(c.changed_at).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" })}</td>
              <td className="l">{c.month ? new Date(c.month).toLocaleDateString("en-GB", { month: "short", year: "numeric" }) : "whole line"}</td>
              <td>{n0(c.old_value)}</td><td>{n0(c.new_value)}</td><td className="l wrap">{c.reason}</td><td className="l">{c.changed_by}</td></tr>))}</tbody></table>
          : <p className="muted">No changes since the budget was set up.</p>}
      </Section>
    </>
  );
}

function Records({ rows }: { rows: any[] }) {
  const cols = Object.keys(rows[0]);
  return (
    <div className="tbl-wrap" style={{ maxHeight: "40vh" }}>
      <table><thead><tr>{cols.map((c) => <th key={c} className={c === "amount" ? "" : "l"}>{c.replace(/_/g, " ")}</th>)}</tr></thead>
        <tbody>{rows.map((r, j) => (
          <tr key={j}>{cols.map((c) => <td key={c} className={c === "amount" ? "" : "l"}>{c === "amount" ? n0(r[c]) : /date/.test(c) && r[c] ? new Date(r[c]).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" }) : (r[c] ?? "")}</td>)}</tr>))}</tbody>
      </table>
    </div>
  );
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return <div style={{ marginTop: 14 }}><h3 style={{ margin: "0 0 6px" }}>{title}</h3>{children}</div>;
}

/** Rows of a statement tree, expanded on request. `cells(node, depth)` draws the figure cells. */
export function TreeRows({ nodes, exp, cells, depth = 0, labelSuffix = "", keySuffix, rowClass }: {
  nodes: SNode[]; exp: ReturnType<typeof useExpand>; cells: (n: SNode, depth: number) => ReactNode; depth?: number; labelSuffix?: string;
  keySuffix?: string; rowClass?: (n: SNode, depth: number) => string;
}) {
  const ks = keySuffix ?? labelSuffix;
  return <>{nodes.map((n) => {
    const k = key(n) + ks;
    const on = exp.open.has(k);
    const has = !!n.children?.length;
    return (
      <Fragment key={k}>
        <tr className={`${rowClass?.(n, depth) ?? ""} ${depth ? "tree-child" : ""}`}>
          <td className="l tree-label" style={{ paddingLeft: 10 + depth * 18 }}>
            <Chevron on={on} show={has} onClick={() => exp.toggle(k)} />
            <span onClick={() => has && exp.toggle(k)} className={has ? "tree-toggle" : ""}>{n.label}{depth === 0 ? labelSuffix && <span className="muted">{labelSuffix}</span> : null}</span>
          </td>
          {cells(n, depth)}
        </tr>
        {on && has && <TreeRows nodes={n.children!} exp={exp} cells={cells} depth={depth + 1} labelSuffix={labelSuffix} keySuffix={ks} rowClass={rowClass} />}
      </Fragment>);
  })}</>;
}

export function useDrill() {
  const [open, setOpen] = useState<Open | null>(null);
  return { open, show: (node: SNode, kind: "budget" | "actual", i: number, to = false) => setOpen({ node, kind, i, to }), close: () => setOpen(null) };
}

export const allKeys = (nodes: SNode[], suffix = "") => {
  const out: string[] = [];
  const walk = (ns?: SNode[]) => ns?.forEach((n) => { if (n.children?.length) { out.push(key(n) + suffix); walk(n.children); } });
  walk(nodes);
  return out;
};

export function ExpandAll({ exp, keys }: { exp: ReturnType<typeof useExpand>; keys: string[] }) {
  const anyOpen = exp.open.size > 0;
  return <button className="ghost small" onClick={() => (anyOpen ? exp.none() : exp.all(keys))}>
    <Icon name="chevron" size={13} /> {anyOpen ? "Collapse all" : "Expand all"}</button>;
}

export const useMonthLabels = (months: string[]) => useMemo(() => months.map((m, i) => `${MONTHS[i]} ${m.slice(0, 4)}`), [months]);
