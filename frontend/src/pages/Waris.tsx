import { useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { download, qs } from "../api";
import { ErrorBox, Loading, PageHeader, PeriodSelect, useApi } from "../components/ui";
import { monthShort, n0, n2 } from "../format";

export const WARIS_LINKS: [string, string][] = [
  ["revenue", "Revenue (sales)"], ["collections", "Collections"], ["adjustments", "Adjustments"],
  ["volume", "Volume billed"], ["billing_sales", "Billing sales"], ["water_coverage", "Water coverage"],
  ["sewer_coverage", "Sewer coverage"], ["active", "Active connections"],
];

/** Default range: the financial year (July-June) that contains the latest month available. */
function fyRange(months: string[]): [string, string] {
  const last = months[months.length - 1];
  const d = new Date(last + "T00:00:00");
  const fyStartYear = d.getMonth() >= 6 ? d.getFullYear() : d.getFullYear() - 1;
  const start = `${fyStartYear}-07-01`;
  return [months.includes(start) ? start : months[Math.max(0, months.length - 12)], last];
}

export default function Waris() {
  const { key = "revenue" } = useParams();
  const nav = useNavigate();
  const list = useApi<any[]>("/waris");
  const zones = useApi<any[]>("/settings/zones");
  const info = list.data?.find((r) => r.key === key);
  const [range, setRange] = useState<[string, string] | null>(null);
  const [zone, setZone] = useState("");
  const [scheme, setScheme] = useState("");

  useEffect(() => { if (info?.months?.length) setRange(fyRange(info.months)); }, [info?.key, list.data]);
  const q = range ? qs({ start: range[0], end: range[1], zone, scheme }) : "";
  const rep = useApi<any>(range ? `/waris/${key}?${q}` : null, [key, q]);
  const schemes = Array.from(new Set((zones.data ?? []).map((z) => z.scheme))).sort();

  return (
    <>
      <PageHeader title={info?.title ?? "WARIS / WASREB"}
        sub="WARIS / WASREB reporting, rebuilt from the loaded data for any month range (same layout as the 25.26 workbooks)."
        actions={<button disabled={!range} onClick={() => download(`/waris/${key}/export?${q}`)}>Export Excel</button>} />
      <div className="tabs">
        {WARIS_LINKS.map(([k, l]) => <button key={k} className={k === key ? "on" : ""} onClick={() => nav(`/waris/${k}`)}>{l}</button>)}
      </div>
      <ErrorBox error={list.error} />
      {info && range && (
        <div className="toolbar">
          <PeriodSelect label="From" value={range[0]} options={info.months} onChange={(v) => setRange([v, range[1]])} />
          <PeriodSelect label="To" value={range[1]} options={info.months} onChange={(v) => setRange([range[0], v])} />
          <label className="f">Scheme
            <select value={scheme} onChange={(e) => setScheme(e.target.value)}>
              <option value="">All schemes</option>{schemes.map((s) => <option key={s}>{s}</option>)}
            </select>
          </label>
          <label className="f">Zone
            <select value={zone} onChange={(e) => setZone(e.target.value)}>
              <option value="">All zones</option>{(zones.data ?? []).map((z) => <option key={z.zone}>{z.zone}</option>)}
            </select>
          </label>
        </div>
      )}
      {info && !info.months.length && <div className="info">No data loaded yet for this report.</div>}
      <ErrorBox error={rep.error} />
      {range && !rep.data && !rep.error && <Loading />}
      {rep.data && rep.data.tables.map((t: any) => <WTable key={t.title} t={t} months={rep.data.months} />)}
      {rep.data && <ul className="notes">{rep.data.notes.map((n: string) => <li key={n}>{n}</li>)}</ul>}
    </>
  );
}

function WTable({ t, months }: { t: any; months: string[] }) {
  const f = t.unit === "count" ? n0 : t.unit === "m3" ? n2 : n2;
  const bold = new Set(t.bold ?? []);
  return (
    <div className="card">
      <h2>{t.title} <span className="muted" style={{ fontWeight: 400 }}>({t.unit})</span></h2>
      <div className="tbl-wrap" style={{ maxHeight: "none" }}>
        <table>
          <thead><tr><th className="l"></th>{months.map((m) => <th key={m}>{monthShort(m)}</th>)}
            <th>{t.kind === "flow" ? "Total" : "Latest"}</th></tr></thead>
          <tbody>
            {t.rows.map((r: any) => (
              <tr key={r.label} className={bold.has(r.label) ? "bold" : ""}>
                <td className="l">{r.label}</td>{r.values.map((v: number, i: number) => <td key={i}>{f(v)}</td>)}
                <td><b>{f(r.total)}</b></td>
              </tr>
            ))}
            {t.total && <tr className="total"><td>Total</td>{t.total.values.map((v: number, i: number) => <td key={i}>{f(v)}</td>)}
              <td>{f(t.total.total)}</td></tr>}
          </tbody>
        </table>
      </div>
    </div>
  );
}
