/* v4.32: my role's numbers on the phone (the MD at 7:00: collections, NRW, payroll cost against budget). */
import { useState } from "react";
import { RoleDashboard } from "../pages/Insight";

export default function FieldDashboard() {
  const [role, setRole] = useState("MD");
  return <>
    <div style={{ display: "flex", gap: 6, overflowX: "auto", marginBottom: 8 }}>{[["MD", "MD"], ["FINANCE", "Finance"], ["COMMERCIAL", "Commercial"], ["TECHNICAL", "Technical"], ["HR", "HR"]].map(([k, l]) =>
      <button key={k} className={k === role ? "small" : "secondary small"} onClick={() => setRole(k)}>{l}</button>)}</div>
    <RoleDashboard role={role} compact />
  </>;
}
