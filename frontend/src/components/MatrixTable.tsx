import { monthShort, n0, n2 } from "../format";

export type MatrixRow = { label: string; values: (number | null)[] };

export function MatrixTable({ title, months, rows, total, decimals = 0, firstCol = "" }: {
  title?: string; months: string[]; rows: MatrixRow[]; total?: (number | null)[]; decimals?: number; firstCol?: string;
}) {
  const f = decimals ? n2 : n0;
  return (
    <>
      {title && <h3>{title}</h3>}
      <div className="tbl-wrap" style={{ maxHeight: "none", marginBottom: 6 }}>
        <table>
          <thead><tr><th className="l">{firstCol}</th>{months.map((m) => <th key={m}>{monthShort(m)}</th>)}</tr></thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.label}><td className="l">{r.label}</td>{r.values.map((v, i) => <td key={i}>{f(v)}</td>)}</tr>
            ))}
            {total && <tr className="total"><td>Total</td>{total.map((v, i) => <td key={i}>{f(v)}</td>)}</tr>}
          </tbody>
        </table>
      </div>
    </>
  );
}
