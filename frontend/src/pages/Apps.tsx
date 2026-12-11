/* v4.7 Apps & portals: where each front door of the system lives. Four ports, one system: every app reads and writes the same
   database through the same rules, so a payment, reading or ticket made in one is in all the others at once. */
import { useEffect, useState } from "react";
import { get } from "../api";
import { PageHeader } from "../components/ui";
import { UserBox } from "../cis/common";

const INFO: Record<string, { who: string; what: string[]; install?: string; path?: string }> = {
  main: { who: "Staff at the office (keep on the office network / VPN)", what: ["Billing, customers, payments, collections, revenue integrity", "Customer care, reports, budget, administration"] },
  portal: { who: "The public and customers, on a computer or phone browser", path: "/portal",
    what: ["Website: pay a bill (with payee check), report a problem, track it, interruptions, tariffs, check a receipt", "My account (/portal): bills, statement, payments, readings, tickets, payment plans"] },
  customer_app: { who: "Customers on their phones", install: "Open on the phone → browser menu → Add to Home screen. It then opens like an app.",
    what: ["My accounts with balance and pay-by date", "Pay with M-Pesa and get the receipt in the app", "Read my meter with a photo, bills explained, messages and alerts"] },
  staff: { who: "Meter readers, technicians, plumbers, officers and managers whose profile has the mobile-app right", install: "Open on the work phone → Add to Home screen → sign in with the staff username. The phone is registered and can be blocked by the administrator.",
    what: ["Route book and readings (works offline)", "Jobs, disconnections and reconnections, collection visits, customer-care tasks", "Approvals on the go, account look-up, map"] },
};
const ORDER = ["main", "portal", "customer_app", "staff"];

export default function Apps() {
  const [u, setU] = useState<any>(null);
  useEffect(() => { get("/public/access-points").then(setU).catch(() => undefined); }, []);
  const local = ["localhost", "127.0.0.1"].includes(window.location.hostname);
  return <>
    <PageHeader title="Apps & portals" sub="One system, four front doors on their own ports. They share the same database and rules, so whatever is done in one shows in the others at once." actions={<UserBox />} />
    {local && <div className="callout warn" style={{ marginBottom: 12 }}>You opened the system as <b>{window.location.hostname}</b>. Phones cannot reach that address: open the back office with the server's network address (e.g. http://192.168.1.20:8000) and the links and QR codes below will use it, or set MAIN_URL, PORTAL_URL, STAFF_APP_URL and CUSTOMER_APP_URL in .env.</div>}
    <div className="apps-grid">{ORDER.map((k) => {
      const a = u?.[k], info = INFO[k];
      const href = a ? a.url + (info.path ?? "") : "";
      return <div key={k} className="card apps-card">
        <div className="apps-head"><div><span className="badge">port {a?.port ?? "…"}</span><h3>{a?.label ?? k}</h3></div>
          {a && k !== "main" && <img src={`/api/public/access-points/qr.svg?u=${encodeURIComponent(href)}`} alt={`QR code for ${a.label}`} width={96} height={96} />}</div>
        <a className="apps-url mono" href={href} target={k === "main" ? undefined : "_blank"} rel="noreferrer">{href || "…"}</a>
        <p className="small-note"><b>For:</b> {info.who}</p>
        <ul className="small-note">{info.what.map((w) => <li key={w}>{w}</li>)}</ul>
        {info.install && <p className="small-note"><b>Install:</b> {info.install}</p>}
      </div>;
    })}</div>
  </>;
}
