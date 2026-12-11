import { useMemo, useState } from "react";
import { normalizeUnit } from "../units";
import { download, put, qs } from "../api";
import { ErrorBox, Loading, useApi } from "../components/ui";
import { Icon } from "../icons";
import { useNotify } from "../notify";
import { fmtv, ImportButton, isPct, KindTag, MONTHS, useBy } from "./common";

type Row = {
  code: string; ref?: string; name: string; unit?: string | null; section?: string; kind?: string; manual: boolean;
  entered: (number | null)[]; daily: number[]; value: (number | null)[]; target?: (number | null)[]; budget?: number[];
};

/** The "Actuals" sheet: indicators (or budget lines) down the side, the twelve months across.
 *  Yellow cells are typed in; grey ones come from the system. Click a cell to type a figure; empty it to remove it.
 *  Templates for one month (with a day-by-day grid) or the whole year, and their import, sit on top. */
export default function ActualsGrid({ kind, dept, fy, version, month }: {
  kind: "kpi" | "lines"; dept?: string; fy: number; version?: string; month: string;
}) {
  const notify = useNotify();
  const [by] = useBy();
  const [scope, setScope] = useState<"manual" | "all">("manual");
  const [tmonth, setTmonth] = useState<string>(month);
  const [editing, setEditing] = useState<{ code: string; i: number; v: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [q, setQ] = useState("");
  const [site, setSite] = useState("");
  const path = kind === "kpi" ? `/perf/actuals/kpi?${qs({ dept, fy, version, scope })}` : `/perf/actuals/lines?${qs({ fy, scope })}`;
  const d = useApi<any>(path, [path]);
  const months: string[] = d.data?.months ?? [];
  const rmi = months.indexOf(d.data?.reporting_month ?? "");

  const rows: Row[] = useMemo(() => {
    const r: Row[] = (d.data?.rows ?? []).filter((x: Row) => !site || (x.section ?? "") === site);
    const s = q.trim().toLowerCase();
    return s ? r.filter((x) => `${x.code} ${x.name} ${x.ref ?? ""}`.toLowerCase().includes(s)) : r;
  }, [d.data, q, site]);
  const siteList: string[] = useMemo(() => [...new Set<string>((d.data?.rows ?? []).map((x: Row) => x.section ?? ""))], [d.data]);
  const sections = useMemo(() => {
    const out: [string, Row[]][] = [];
    for (const r of rows) {
      const s = r.section || "";
      if (!out.length || out[out.length - 1][0] !== s) out.push([s, []]);
      out[out.length - 1][1].push(r);
    }
    return out;
  }, [rows]);
  const filled = useMemo(() => {
    // how complete is the chosen month for the typed-in rows
    const i = months.indexOf(tmonth);
    const man = (d.data?.rows ?? []).filter((r: Row) => r.manual);
    const n = man.filter((r: Row) => i >= 0 && (r.entered[i] !== null || r.daily[i] > 0)).length;
    return { n, of: man.length };
  }, [d.data, tmonth]);

  const save = async (r: Row, i: number, raw: string) => {
    const t = raw.trim();
    const num = t === "" ? null : Number(t.replace(/,/g, "").replace(/%$/, ""));
    if (num !== null && Number.isNaN(num)) { notify({ tone: "error", title: `“${raw}” is not a number` }); return; }
    const v = num === null ? null : kind === "kpi" && isPct(r.unit) ? num / 100 : num;
    if (v === r.entered[i] || (v === null && r.entered[i] === null)) { setEditing(null); return; }
    setBusy(true);
    try {
      if (kind === "kpi") await put(`/perf/kpi/${encodeURIComponent(r.code)}/actual`, { day: months[i], value: v, granularity: "M", by, note: "actuals sheet" });
      else await put("/perf/budget/actuals", { code: r.code, day: months[i], amount: v, granularity: "M", by, note: "actuals sheet" });
      setEditing(null);
      d.reload();
    } catch (e: any) {
      notify({ tone: "error", title: "Not saved", text: e.message });
    } finally { setBusy(false); }
  };

  const shown = (r: Row, i: number) => {
    const v = r.value[i];
    if (v === null || v === undefined) return "";
    return kind === "kpi" ? fmtv(v, r.unit) : Math.round(v).toLocaleString("en-KE");
  };
  const cellClass = (r: Row, i: number) => {
    const ent = r.entered[i] !== null && r.entered[i] !== undefined;
    return ["ag-cell", !r.manual ? "sys" : ent ? "ent" : r.daily[i] ? "day" : "in", i === rmi ? "rm" : "", i > rmi && rmi >= 0 ? "fut" : ""].join(" ");
  };
  const tmplPath = kind === "kpi" ? "/perf/templates/kpi-actuals" : "/perf/templates/line-actuals";
  const importPath = kind === "kpi" ? "/perf/import/kpi-actuals" : "/perf/import/line-actuals";

  return (
    <div className="card" style={{ padding: 0 }}>
      <div className="ag-bar">
        <div className="ag-group">
          <span className="muted">Show</span>
          <div className="seg">
            <button className={scope === "manual" ? "on" : ""} onClick={() => setScope("manual")}>Typed-in only</button>
            <button className={scope === "all" ? "on" : ""} onClick={() => setScope("all")}>All (system ones read-only)</button>
          </div>
          {siteList.length > 1 && <select value={site} onChange={(e) => setSite(e.target.value)} style={{ maxWidth: 260 }}>
            <option value="">{kind === "kpi" ? "All sites / sections" : "All sections"}</option>
            {siteList.map((x) => <option key={x} value={x}>{x || "Other"}</option>)}
          </select>}
          <input type="search" placeholder="Find…" value={q} onChange={(e) => setQ(e.target.value)} style={{ width: 160 }} />
        </div>
        <div className="ag-group">
          <label className="f inline">Template for
            <select value={tmonth} onChange={(e) => setTmonth(e.target.value)}>
              {months.map((m, i) => <option key={m} value={m}>{MONTHS[i]} {m.slice(0, 4)}</option>)}
              <option value="">Whole year</option>
            </select>
          </label>
          <button className="secondary" onClick={() => download(`${tmplPath}?${qs({ dept, fy, month: tmonth || undefined, site: kind === "kpi" ? site || undefined : undefined })}`)}>
            <Icon name="download" size={15} /> Download template</button>
          <ImportButton label={tmonth ? `Import ${MONTHS[months.indexOf(tmonth)]}` : "Import"} path={importPath}
            fields={{ fy, dept, month: tmonth || undefined }} onDone={d.reload} />
        </div>
      </div>
      {tmonth && filled.of > 0 && (
        <div className="ag-progress">
          <div className="bar"><span style={{ width: `${(100 * filled.n) / filled.of}%` }} /></div>
          <span className="muted">{MONTHS[months.indexOf(tmonth)]} {tmonth.slice(0, 4)}: <b>{filled.n}</b> of {filled.of} typed-in {kind === "kpi" ? "indicators" : "lines"} have a figure</span>
        </div>
      )}
      <ErrorBox error={d.error} />
      {!d.data ? <Loading /> : (
        <div className="tbl-wrap ag-tbl" style={{ opacity: busy ? 0.6 : 1 }}>
          <table>
            <thead><tr>
              <th className="l">{kind === "kpi" ? "Indicator" : "Budget line"}</th>{kind === "kpi" && <th>Unit</th>}
              {months.map((m, i) => <th key={m} className={i === rmi ? "rm" : ""}>{MONTHS[i]}<br /><span className="muted">{m.slice(0, 4)}</span></th>)}
              <th>{kind === "kpi" ? "Target" : "Budget YTD"}</th>
            </tr></thead>
            <tbody>
              {sections.map(([s, rs]) => [
                <tr key={`s-${s}`} className="sec-row"><td colSpan={kind === "kpi" ? 15 : 14} className="l">{s || "Other"}</td></tr>,
                ...rs.map((r) => (
                  <tr key={r.code}>
                    <td className="l ind" title={r.code}>
                      {r.ref && <span className="ref">{r.ref}</span>}{r.name}
                      {kind === "kpi" ? <KindTag kind={r.manual ? "entered" : r.kind ?? "auto"} /> : !r.manual && <KindTag kind="auto" />}
                    </td>
                    {kind === "kpi" && <td className="muted">{normalizeUnit(r.unit)}</td>}
                    {months.map((_, i) => {
                      const on = editing && editing.code === r.code && editing.i === i;
                      const editable = r.manual;          // system-worked rows are read-only
                      return (
                        <td key={i} className={cellClass(r, i)}
                          title={!r.manual ? "Worked out by the system - cannot be typed in" : r.daily[i] ? `${r.daily[i]} daily figure(s); typing a monthly figure overrides them` : r.entered[i] !== null ? "Typed in / imported" : "Click to type the figure"}
                          onClick={() => editable && !on && setEditing({ code: r.code, i, v: r.entered[i] === null || r.entered[i] === undefined ? "" : String(kind === "kpi" && isPct(r.unit) ? +(Number(r.entered[i]) * 100).toFixed(6) : r.entered[i]) })}>
                          {on ? (
                            <input autoFocus className="ag-input" value={editing!.v} placeholder={kind === "kpi" && isPct(r.unit) ? "%" : ""}
                              onChange={(e) => setEditing({ ...editing!, v: e.target.value })}
                              onBlur={() => save(r, i, editing!.v)}
                              onKeyDown={(e) => {
                                if (e.key === "Enter") (e.target as HTMLInputElement).blur();
                                if (e.key === "Escape") setEditing(null);
                              }} />
                          ) : <>{shown(r, i)}{r.daily[i] > 0 && r.entered[i] === null && <sup className="dmark">d</sup>}</>}
                        </td>
                      );
                    })}
                    <td className="muted">{kind === "kpi"
                      ? fmtv(r.target?.[Math.max(rmi, 0)], r.unit)
                      : Math.round((r.budget ?? []).slice(0, Math.max(rmi, 0) + 1).reduce((a, x) => a + (x || 0), 0)).toLocaleString("en-KE")}</td>
                  </tr>)),
              ])}
              {!rows.length && <tr><td colSpan={15} className="l muted">Nothing to enter{scope === "manual" ? " — every figure here is worked out by the system." : "."}</td></tr>}
            </tbody>
          </table>
        </div>
      )}
      <div className="ag-legend muted">
        <span><i className="sw ent" /> typed in / imported</span>
        <span><i className="sw in" /> waiting for a figure</span>
        <span><i className="sw day" /> added up from daily figures <sup className="dmark">d</sup></span>
        <span><i className="sw sys" /> worked out by the system (locked)</span>
        <span>Click a cell to type; clear it and press Enter to remove the figure.{kind === "kpi" && " Percentages are typed as 95 for 95%."}
          {" "}The template's month decides which month an import fills; figures for other months in the file are left out.</span>
      </div>
    </div>
  );
}
