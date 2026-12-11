/* Public customer website (v4.4, port 8001): pay with confirmation of payee, report a problem, track it,
   service interruptions, tariffs and charges, receipt verification, and the signed-in self-service portal at /portal.
   Nothing personal is shown without a sign-in or a one-time code. */
import { lazy, Suspense, useEffect, useMemo, useState } from "react";
import { Link, NavLink, Route, Routes, useLocation, useNavigate, useSearchParams } from "react-router-dom";
import { get, post } from "../api";
import { dateTime, kes } from "../format";

const VerifyReceipt = lazy(() => import("../cis/Integrity").then((m) => ({ default: m.VerifyReceipt })));
const PayerConsent = lazy(() => import("../cis/Integrity").then((m) => ({ default: m.PayerConsent })));

type SiteInfo = { company: any; outages: any[]; hours: string; offices: { name: string; where: string; phone: string }[] };

function useLinks() {
  const [l, setL] = useState<any>(null);
  useEffect(() => { get("/public/links").then(setL).catch(() => undefined); }, []);
  return l;
}

function useSite() {
  const [s, setS] = useState<SiteInfo | null>(null);
  useEffect(() => { get<SiteInfo>("/public/site").then(setS).catch(() => undefined); }, []);
  return s;
}

const short = (c: any) => (c?.short || "").replace(/ (AND|&) SANITATION COMPANY LTD/i, "").replace(/ WATER$/i, "") || "Naivasha";
const title = (s: string) => s.toLowerCase().replace(/(^|\s)\S/g, (m) => m.toUpperCase());

/** Offer to install the customer app on phones that support it. */
function InstallPrompt() {
  const [ev, setEv] = useState<any>(null);
  useEffect(() => {
    const h = (e: any) => { e.preventDefault(); setEv(e); };
    window.addEventListener("beforeinstallprompt", h);
    return () => window.removeEventListener("beforeinstallprompt", h);
  }, []);
  if (!ev) return null;
  return <button className="site-install" onClick={() => { ev.prompt(); setEv(null); }}>Install the app</button>;
}

function Header({ s }: { s: SiteInfo | null }) {
  const [open, setOpen] = useState(false);
  const loc = useLocation();
  useEffect(() => setOpen(false), [loc.pathname]);
  return (
    <header className="site-head">
      <div className="site-wrap site-head-in">
        <Link to="/" className="site-brand" aria-label="Home">
          <img src="/app-icon.svg" alt="" width={36} height={36} />
          <span><b>{title(short(s?.company))} Water</b><small>{s?.company?.slogan || "With you forever"}</small></span>
        </Link>
        <button className="site-burger" aria-label="Menu" aria-expanded={open} onClick={() => setOpen(!open)}>☰</button>
        <nav className={`site-nav ${open ? "open" : ""}`}>
          <NavLink to="/pay">Pay</NavLink>
          <NavLink to="/report">Report a problem</NavLink>
          <NavLink to="/track">Track</NavLink>
          <NavLink to="/outages">Interruptions</NavLink>
          <NavLink to="/tariffs">Tariffs</NavLink>
          <a href="/portal" className="site-cta">My account</a>
        </nav>
      </div>
    </header>
  );
}

function OutageBanner({ list }: { list: any[] }) {
  if (!list?.length) return null;
  const o = list[0];
  return (
    <Link to="/outages" className="site-outage" role="status">
      <span className="dot" aria-hidden />
      <span><b>{o.kind === "PLANNED" ? "Planned interruption" : "Supply interruption"}</b> in {o.zones?.join(", ")} — {o.cause}
        {o.eta && <> · expected back {dateTime(o.eta)}</>}{list.length > 1 && <> · and {list.length - 1} more</>}</span>
      <span className="go">Details →</span>
    </Link>
  );
}

/* ------------------------------------------------------------------ pay (confirmation of payee + M-Pesa prompt) */
function PayCard({ compact }: { compact?: boolean }) {
  const [params] = useSearchParams();
  const [acc, setAcc] = useState(params.get("acc") || "");
  const [who, setWho] = useState<any>(null);
  const [phone, setPhone] = useState("");
  const [amount, setAmount] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [done, setDone] = useState<any>(null);
  const lookup = async (e?: React.FormEvent) => {
    e?.preventDefault(); setErr(""); setWho(null); setDone(null); setBusy(true);
    try { setWho(await post("/public/site/pay/lookup", { acc_no: acc.trim() })); } catch (x: any) { setErr(x.message); } finally { setBusy(false); }
  };
  const pay = async (e: React.FormEvent) => {
    e.preventDefault(); setErr(""); setBusy(true);
    try { setDone(await post("/public/site/pay/stk", { acc_no: acc.trim(), phone, amount: Number(amount) })); } catch (x: any) { setErr(x.message); } finally { setBusy(false); }
  };
  return (
    <div className={`site-pay ${compact ? "compact" : ""}`}>
      <h2>Pay your water bill</h2>
      {!who && (
        <form onSubmit={lookup}>
          <label>Account or new-connection number
            <input inputMode="text" autoComplete="off" value={acc} onChange={(e) => setAcc(e.target.value)} placeholder="e.g. 10200029" required />
          </label>
          <button className="site-btn" disabled={busy || acc.trim().length < 4}>{busy ? "Checking…" : "Continue"}</button>
        </form>
      )}
      {who && !done && (
        <form onSubmit={pay}>
          <div className="site-payee">
            <small>Paying to</small>
            <b>{who.name || "New-connection application"}</b>
            <span>Account {who.acc_no || acc.toUpperCase()}</span>
            {who.closed && <em>This account is closed. Payments go to the final bill.</em>}
            <button type="button" className="site-link" onClick={() => { setWho(null); setDone(null); }}>Not you? Change</button>
          </div>
          <label>M-Pesa phone number<input inputMode="tel" autoComplete="tel" value={phone} onChange={(e) => setPhone(e.target.value)} placeholder="07xx xxx xxx" required /></label>
          <label>Amount (KES)<input inputMode="numeric" value={amount} onChange={(e) => setAmount(e.target.value.replace(/[^\d.]/g, ""))} placeholder="e.g. 1500" required /></label>
          <button className="site-btn" disabled={busy}>{busy ? "Sending…" : "Send M-Pesa prompt"}</button>
          <p className="site-fine">We only show part of the name so you can confirm you are paying the right account. Your balance is in <a href="/portal">My account</a>.</p>
        </form>
      )}
      {done && (
        <div className={`site-result ${done.status === "SENT" ? "ok" : ""}`}>
          <b>{done.status === "SENT" ? "Prompt sent" : "Pay with the Paybill"}</b>
          <p>{done.message}</p>
          <button className="site-link" onClick={() => { setDone(null); setWho(null); setAmount(""); }}>Make another payment</button>
        </div>
      )}
      {err && <p className="site-err" role="alert">{err}</p>}
    </div>
  );
}

function HowToPay({ paybill }: { paybill?: string }) {
  return (
    <section className="site-sec">
      <h2>Other ways to pay</h2>
      <div className="site-grid3">
        <div className="site-card"><h3>M-Pesa Paybill</h3><ol><li>Lipa na M-Pesa → Paybill</li><li>Business number <b>{paybill || "—"}</b></li><li>Account number: your water account</li><li>Enter the amount and your PIN</li></ol></div>
        <div className="site-card"><h3>At our offices</h3><p>Pay at any cash office with your account number. Always ask for a printed receipt — every receipt has a code you can check on this site.</p><Link to="/verify">Check a receipt →</Link></div>
        <div className="site-card"><h3>Paid to the wrong account?</h3><p>Report it under <b>Bill query → Paid to the wrong account</b>. We move payments only with the consent of both account holders, and you get an SMS at each step.</p><Link to="/report?c=BIL-WRONGACC">Report it →</Link></div>
      </div>
    </section>
  );
}

function PayPage({ s }: { s: SiteInfo | null }) {
  return (
    <div className="site-wrap site-page">
      <div className="site-two"><PayCard /><HowToPay paybill={s?.company?.paybill} /></div>
    </div>
  );
}

/* ------------------------------------------------------------------ report a problem */
function Report() {
  const [params] = useSearchParams();
  const [cats, setCats] = useState<any[]>([]);
  const [parent, setParent] = useState<any>(null);
  const [sub, setSub] = useState<any>(null);
  const [f, setF] = useState<Record<string, any>>({ language: "en" });
  const [fields, setFields] = useState<Record<string, any>>({});
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [done, setDone] = useState<any>(null);
  useEffect(() => {
    get<any[]>("/public/crm/categories").then((c) => {
      setCats(c);
      const want = params.get("c");
      if (want) for (const p of c) { const x = p.subs.find((y: any) => y.code === want); if (x) { setParent(p); setSub(x); } }
    }).catch((x) => setErr(x.message));
  }, []); // eslint-disable-line react-hooks/exhaustive-deps
  const locate = () => navigator.geolocation?.getCurrentPosition((p) => setF((o) => ({ ...o, latitude: p.coords.latitude, longitude: p.coords.longitude })));
  const submit = async (e: React.FormEvent) => {
    e.preventDefault(); setErr(""); setBusy(true);
    try { setDone(await post("/public/crm/report", { ...f, subcategory: sub.code, fields })); } catch (x: any) { setErr(x.message); } finally { setBusy(false); }
  };
  if (done) return (
    <div className="site-wrap site-page narrow">
      <div className="site-result ok big">
        <b>Thank you — we have it.</b>
        <p>Your reference is <span className="site-ref">{done.ref}</span>. We have sent it to your phone by SMS.</p>
        {done.resolution_due && <p>We aim to sort this out by <b>{dateTime(done.resolution_due)}</b>.</p>}
        <Link className="site-btn" to={`/track?ref=${done.ref}`}>Track it</Link>
      </div>
    </div>
  );
  return (
    <div className="site-wrap site-page narrow">
      <h1>Report a problem</h1>
      <p className="site-lead">Leaks, no water, sewer blockages, billing questions — tell us once and we keep you updated by SMS.</p>
      {!parent && <div className="site-choices">{cats.map((c) => <button key={c.id} className="site-choice" onClick={() => setParent(c)}>{c.public_name}<small>{c.subs.length} options</small></button>)}</div>}
      {parent && !sub && (
        <>
          <button className="site-link" onClick={() => setParent(null)}>← {parent.public_name}</button>
          <div className="site-choices">{parent.subs.map((c: any) => <button key={c.id} className="site-choice" onClick={() => setSub(c)}>{c.public_name}</button>)}</div>
        </>
      )}
      {sub && (
        <form className="site-form" onSubmit={submit}>
          <button type="button" className="site-link" onClick={() => setSub(null)}>← {parent.public_name} · <b>{sub.public_name}</b></button>
          <label>Account number <small>(if you have one)</small><input value={f.acc_no || ""} onChange={(e) => setF({ ...f, acc_no: e.target.value })} /></label>
          <label>What is happening?<input required maxLength={140} value={f.short_message || ""} onChange={(e) => setF({ ...f, short_message: e.target.value })} placeholder="One line, e.g. Burst pipe outside the school gate" /></label>
          <label>More detail <small>(optional)</small><textarea rows={3} value={f.detailed_message || ""} onChange={(e) => setF({ ...f, detailed_message: e.target.value })} /></label>
          {sub.fields.map((x: any) => (
            <label key={x.key}>{x.label}{!x.required && <small> (optional)</small>}
              <input type={x.type === "number" ? "number" : x.type === "date" ? "date" : "text"} required={x.required} value={fields[x.key] || ""} onChange={(e) => setFields({ ...fields, [x.key]: e.target.value })} />
            </label>
          ))}
          <label>Where? <small>(landmark)</small><input value={f.landmark || ""} onChange={(e) => setF({ ...f, landmark: e.target.value })} placeholder="e.g. Opposite Kenol petrol station" /></label>
          <button type="button" className="site-link" onClick={locate}>{f.latitude ? `📍 Location added (${Number(f.latitude).toFixed(4)}, ${Number(f.longitude).toFixed(4)})` : "📍 Use my current location"}</button>
          <div className="site-two tight">
            <label>Your name<input value={f.contact_name || ""} onChange={(e) => setF({ ...f, contact_name: e.target.value })} /></label>
            <label>Phone number<input required inputMode="tel" value={f.contact_phone || ""} onChange={(e) => setF({ ...f, contact_phone: e.target.value })} placeholder="07xx xxx xxx" /></label>
          </div>
          {sub.required_docs?.length > 0 && <p className="site-fine">This needs a document ({sub.required_docs.join(", ").toLowerCase()}). Sign in to <a href="/portal/complaints/new">My account</a> to attach it, or bring it to our office.</p>}
          <button className="site-btn" disabled={busy}>{busy ? "Sending…" : "Send report"}</button>
          {err && <p className="site-err" role="alert">{err}</p>}
        </form>
      )}
      {err && !sub && <p className="site-err">{err}</p>}
    </div>
  );
}

/* ------------------------------------------------------------------ track (reference + last 4 digits + SMS code) */
function Track() {
  const [params] = useSearchParams();
  const [ref, setRef] = useState(params.get("ref") || "");
  const [last4, setLast4] = useState("");
  const [sent, setSent] = useState<any>(null);
  const [code, setCode] = useState("");
  const [t, setT] = useState<any>(null);
  const [err, setErr] = useState("");
  const start = async (e: React.FormEvent) => {
    e.preventDefault(); setErr("");
    try { const r = await post("/public/crm/track", { ref: ref.trim(), last4 }); setSent(r); if (r.code) setCode(r.code); } catch (x: any) { setErr(x.message); }
  };
  const verify = async (e: React.FormEvent) => {
    e.preventDefault(); setErr("");
    try { setT(await post("/public/crm/track/verify", { ref: ref.trim(), code })); } catch (x: any) { setErr(x.message); }
  };
  return (
    <div className="site-wrap site-page narrow">
      <h1>Track a report</h1>
      {!sent && (
        <form className="site-form" onSubmit={start}>
          <label>Reference<input required value={ref} onChange={(e) => setRef(e.target.value.toUpperCase())} placeholder="TK2026-00016" /></label>
          <label>Last 4 digits of the phone you gave us<input required inputMode="numeric" maxLength={4} value={last4} onChange={(e) => setLast4(e.target.value.replace(/\D/g, ""))} /></label>
          <button className="site-btn">Send me a code</button>
        </form>
      )}
      {sent && !t && (
        <form className="site-form" onSubmit={verify}>
          <p>We sent a 6-digit code to {sent.to}.{sent.code && <span className="site-fine"> (Test mode: the code is filled in for you.)</span>}</p>
          <label>Code<input required inputMode="numeric" maxLength={6} value={code} onChange={(e) => setCode(e.target.value.replace(/\D/g, ""))} /></label>
          <button className="site-btn">Show my report</button>
        </form>
      )}
      {t && (
        <div className="site-track">
          <div className="site-track-head">
            <div><small>{t.ref}</small><h2>{t.category}</h2><p>{t.short_message}</p></div>
            <span className={`site-status s-${String(t.status).toLowerCase()}`}>{t.status_public}</span>
          </div>
          <dl className="site-dl">
            <dt>Reported</dt><dd>{dateTime(t.created_at)}</dd>
            {t.resolution_due && !t.resolved_at && <><dt>Target</dt><dd>{dateTime(t.resolution_due)}</dd></>}
            {t.officer && <><dt>Handled by</dt><dd>{t.officer}</dd></>}
            {t.resolved_at && <><dt>Resolved</dt><dd>{dateTime(t.resolved_at)}</dd></>}
            {t.resolution_public && <><dt>Outcome</dt><dd>{t.resolution_public}</dd></>}
          </dl>
          <ol className="site-timeline">{t.timeline.map((x: any, i: number) => <li key={i}><b>{x.status}</b><small>{dateTime(x.at)}</small></li>)}</ol>
          <p className="site-fine">To add a photo, reply or reopen, sign in to <a href="/portal/complaints">My account</a>.</p>
        </div>
      )}
      {err && <p className="site-err" role="alert">{err}</p>}
    </div>
  );
}

/* ------------------------------------------------------------------ interruptions, tariffs */
function Outages({ s }: { s: SiteInfo | null }) {
  return (
    <div className="site-wrap site-page narrow">
      <h1>Supply interruptions</h1>
      {!s ? <p>Loading…</p> : s.outages.length === 0 ? <div className="site-result ok"><b>No interruptions right now.</b><p>Water is flowing normally in all zones. If you have no water, <Link to="/report">report it</Link>.</p></div> :
        s.outages.map((o) => (
          <div key={o.ref} className="site-card outage">
            <div className="site-track-head"><div><small>{o.ref}</small><h3>{o.zones?.join(", ")}</h3></div><span className={`site-status ${o.kind === "PLANNED" ? "s-planned" : "s-open"}`}>{o.kind === "PLANNED" ? "Planned" : "Unplanned"}</span></div>
            <p>{o.cause}</p>
            <dl className="site-dl"><dt>Since</dt><dd>{dateTime(o.starts_at)}</dd>{o.eta && <><dt>Expected back</dt><dd>{dateTime(o.eta)}</dd></>}</dl>
          </div>
        ))}
      <p className="site-fine">Registered customers in affected zones get an SMS when an interruption starts and when supply is restored.</p>
    </div>
  );
}

const CAT_LABEL: Record<string, string> = { domestic: "Domestic", commercial: "Commercial / industrial", school: "Schools & institutions", default: "Other" };

function Tariffs() {
  const [t, setT] = useState<any>(null);
  const [group, setGroup] = useState("DEPOSIT");
  useEffect(() => { get("/public/site/tariffs").then(setT).catch(() => undefined); }, []);
  const groups = useMemo(() => Array.from(new Set((t?.charges || []).map((c: any) => c.group))) as string[], [t]);
  if (!t) return <div className="site-wrap site-page"><p>Loading…</p></div>;
  const band = (blocks: [number | null, number][]) => {
    let lo = 0;
    return blocks.map(([size, rate]) => { const from = lo; lo = size == null ? lo : lo + size; return { label: size == null ? `Over ${from} m³` : `${from === 0 ? 0 : from + 1}–${lo} m³`, rate }; });
  };
  return (
    <div className="site-wrap site-page">
      <h1>Tariffs & charges</h1>
      <p className="site-lead">{t.tariff?.name}{t.tariff?.reference && <> · {t.tariff.reference}</>}{t.tariff?.effective_from && <> · in force from {t.tariff.effective_from}</>}</p>
      <div className="site-grid3">
        {Object.entries(t.water.blocks).filter(([k]) => k !== "default").map(([k, b]) => (
          <div key={k} className="site-card">
            <h3>{CAT_LABEL[k] || title(k)}</h3>
            <table className="site-table"><thead><tr><th>Monthly use</th><th>KES per m³</th></tr></thead>
              <tbody>{band(b as any).map((r) => <tr key={r.label}><td>{r.label}</td><td>{r.rate}</td></tr>)}</tbody></table>
          </div>
        ))}
        <div className="site-card">
          <h3>Flat rates & sewer</h3>
          <table className="site-table"><tbody>
            {Object.entries(t.water.flat).map(([k, v]) => <tr key={k}><td>{title(k.replace(/_/g, " "))}</td><td>{v as number} / m³</td></tr>)}
            <tr><td>Sewer (metered)</td><td>{Math.round(t.water.sewer_ratio * 100)}% of water</td></tr>
            <tr><td>Sewer (per house, unmetered)</td><td>{kes(t.water.sewer_per_house)}</td></tr>
            <tr><td>Sanitation levy</td><td>{Math.round(t.water.sanitation_levy_rate * 100)}%</td></tr>
          </tbody></table>
        </div>
      </div>
      <section className="site-sec">
        <h2>Other charges</h2>
        <div className="site-tabs" role="tablist">{groups.map((g) => <button key={g} role="tab" aria-selected={g === group} className={g === group ? "on" : ""} onClick={() => setGroup(g)}>{title(g.replace(/_/g, " "))}</button>)}</div>
        <table className="site-table wide"><thead><tr><th>Charge</th><th>Applies to</th><th className="num">Amount</th></tr></thead>
          <tbody>{t.charges.filter((c: any) => c.group === group).map((c: any) => (
            <tr key={c.code}><td>{c.name}</td><td>{c.applies || "—"}</td><td className="num">{c.basis === "PERCENT" ? `${c.percent}%` : kes(c.amount)}{c.unit && c.unit !== "each" ? ` / ${c.unit}` : ""}</td></tr>
          ))}</tbody></table>
      </section>
    </div>
  );
}

/* ------------------------------------------------------------------ home */
const FAQ = [
  ["Why is my bill estimated?", "We could not read the meter (locked gate, buried or broken meter). The next actual reading corrects it automatically. Send us a photo of your meter under Report a problem → Wrong meter reading."],
  ["How do I get a new connection?", "Sign in to My account → New connection. Upload your ID and plot documents, pay the quoted fee and we schedule the survey and installation. You can follow every step online."],
  ["I was disconnected. How do I get reconnected?", "Pay the arrears (or agree a payment plan in My account) plus the reconnection fee. Reconnection is ordered automatically once the payment is received."],
  ["Can I pay in instalments?", "Yes. Signed-in customers can request a payment plan for arrears. You get the terms by SMS and the plan starts once you accept."],
  ["How do I know a receipt is genuine?", "Every receipt carries a verification code and QR. Enter the code under Check a receipt to confirm the amount, account and date."],
];

function Home({ s }: { s: SiteInfo | null }) {
  const nav = useNavigate();
  const links = useLinks();
  return (
    <>
      <section className="site-hero">
        <div className="site-wrap site-hero-in">
          <div className="site-hero-copy">
            <h1>Water services, <span>without the queue.</span></h1>
            <p>Pay your bill, see your statement, report a leak or apply for a new connection — from your phone, any time.</p>
            <div className="site-hero-actions">
              <a className="site-btn light" href="/portal">Sign in to My account</a>
              <Link className="site-btn ghost" to="/report">Report a problem</Link>
            </div>
            <ul className="site-trust"><li>Paybill <b>{s?.company?.paybill || "—"}</b></li><li>Call <b>{s?.company?.phone || "—"}</b></li><li>{s?.hours}</li></ul>
          </div>
          <PayCard compact />
        </div>
      </section>
      <div className="site-wrap"><OutageBanner list={s?.outages || []} /></div>
      <section className="site-wrap site-sec">
        <div className="site-tiles">
          {[
            ["📄", "Bills & statements", "Download any bill, see payments and your balance", "/portal"],
            ["🚰", "New connection", "Apply, upload documents and pay online", "/portal/connections/new"],
            ["🛠️", "Report a problem", "Leaks, no water, sewer or billing", "/report"],
            ["🔎", "Track a report", "Follow progress with your reference", "/track"],
            ["⚠️", "Interruptions", "Planned works and outages near you", "/outages"],
            ["🧾", "Check a receipt", "Confirm a receipt is genuine", "/verify"],
          ].map(([icon, h, p, to]) => (
            <button key={h} className="site-tile" onClick={() => (to.startsWith("/portal") ? (window.location.href = to) : nav(to))}>
              <span className="ic" aria-hidden>{icon}</span><b>{h}</b><small>{p}</small>
            </button>
          ))}
        </div>
      </section>
      <div className="site-wrap"><HowToPay paybill={s?.company?.paybill} /></div>
      <section className="site-wrap site-sec">
        <h2>Questions customers ask</h2>
        <div className="site-faq">{FAQ.map(([q, a]) => <details key={q}><summary>{q}</summary><p>{a}</p></details>)}</div>
      </section>
      <section className="site-band">
        <div className="site-wrap site-band-in">
          <div><h2>Take us with you</h2><p>Open the customer app on your phone and add it to your home screen for bills, payments, meter readings and alerts — no app store needed.</p></div>
          <InstallPrompt />
          {links?.customer_app && <a className="site-btn light" href={links.customer_app}>Get the mobile app</a>}
          <a className="site-btn ghost" href="/portal">Open My account</a>
        </div>
      </section>
    </>
  );
}

function Footer({ s }: { s: SiteInfo | null }) {
  const c = s?.company || {};
  return (
    <footer className="site-foot">
      <div className="site-wrap site-foot-in">
        <div><b>{c.name}</b><p>{c.po_box}, {c.town}</p><p>{s?.hours}</p></div>
        <div><b>Contact</b><p>{c.phone}{c.phone_2 && <> · {c.phone_2}</>}</p><p><a href={`mailto:${c.email}`}>{c.email}</a></p></div>
        <div><b>Services</b><p><Link to="/pay">Pay a bill</Link> · <Link to="/report">Report</Link> · <Link to="/track">Track</Link></p><p><Link to="/tariffs">Tariffs</Link> · <Link to="/verify">Check a receipt</Link></p></div>
      </div>
      <div className="site-wrap site-fine">Regulated by WASREB. Never share your M-Pesa PIN or portal password — our staff will never ask for them.</div>
    </footer>
  );
}

export default function Site() {
  const s = useSite();
  const loc = useLocation();
  useEffect(() => { window.scrollTo(0, 0); }, [loc.pathname]);
  return (
    <div className="site">
      <Header s={s} />
      <main>
        <Routes>
          <Route index element={<Home s={s} />} />
          <Route path="pay" element={<PayPage s={s} />} />
          <Route path="report" element={<Report />} />
          <Route path="track" element={<Track />} />
          <Route path="outages" element={<Outages s={s} />} />
          <Route path="tariffs" element={<Tariffs />} />
          <Route path="verify/:code?" element={<Suspense fallback={null}><div className="site-wrap site-page narrow site-embed"><VerifyReceipt /></div></Suspense>} />
          <Route path="consent/:token" element={<Suspense fallback={null}><div className="site-wrap site-page narrow site-embed"><PayerConsent /></div></Suspense>} />
          <Route path="*" element={<div className="site-wrap site-page narrow"><h1>Page not found</h1><Link to="/">Go to the home page</Link></div>} />
        </Routes>
      </main>
      <Footer s={s} />
    </div>
  );
}
