import { useEffect, useMemo, useState } from "react";
import { Link, Navigate, useSearchParams } from "react-router-dom";
import { get, openTab, post, put, qs } from "../api";
import { useAuth } from "../auth";
import { ErrorBox, Loading, PageHeader, Tabs, useApi } from "../components/ui";
import { dateTime, kes, n0, n2 } from "../format";
import { Icon } from "../icons";
import { useNotify } from "../notify";
import { MapBox, Modal, Photo, UserBox } from "./common";
import { Att, DocPicker, PointPicker } from "./pickers";
import { connectionServices, serviceWith, useRefData } from "../refdata";

const FLOW: [string, string][] = [["SUBMITTED", "Registered"], ["SURVEY", "Survey"], ["SURVEYED", "Approval"], ["APPROVED", "Awaiting payment"], ["PAID", "Paid — store"], ["INSTALLING", "Installing"], ["ACTIVE", "Active"]];
const lower = (s?: string | null) => (s ?? "").replace(/_/g, " ").toLowerCase();

/** Where a connection is, in the order it moves (v3.13). */
export const STAGES: [string, string][] = [["INITIATED", "Initiated"], ["PENDING_SURVEY", "Pending survey"], ["PENDING_APPROVAL_1", "Pending approval 1"],
  ["PENDING_APPROVAL_2", "Pending approval 2"], ["PENDING_PAYMENT", "Pending payment"], ["STORE_ISSUING", "Store issuing"],
  ["GROUND_INSTALLATION", "Ground installation"], ["SEWER_INSTALLATION", "Sewer installation"], ["METERED", "Metered"], ["CONNECTED", "Connected"]];
const STAGE_TONE: Record<string, string> = { INITIATED: "", PENDING_SURVEY: "info", PENDING_APPROVAL_1: "warn", PENDING_APPROVAL_2: "warn", PENDING_PAYMENT: "warn",
  STORE_ISSUING: "info", GROUND_INSTALLATION: "info", SEWER_INSTALLATION: "info", METERED: "ok", CONNECTED: "ok", REJECTED: "bad", CANCELLED: "bad" };
export const StageBadge = ({ s, label }: { s: string; label?: string }) => <span className={`badge stage ${STAGE_TONE[s] ?? ""}`}>{label ?? STAGES.find(([k]) => k === s)?.[1] ?? lower(s)}</span>;
export const SEWER_BASIS: Record<string, string> = { WATER_METER: "% of the water meter reading", HOUSES: "Number of houses / units", AVERAGE: "Average (assessed) monthly volume",
  OWN_METER: "Own sewer meter (read monthly)", BOREHOLE: "Metered borehole / other water source" };
export const OWNERSHIP_PROOF = ["TITLE_DEED", "SALE_AGREEMENT", "ALLOTMENT_LETTER"];

/** The documents a new connection needs (same rules as the server). OWNERSHIP = title deed, sale agreement or allotment letter. */
export function requiredDocs(applicantType: string, hasSewer: boolean, basis?: string): [string, string][] {
  const tenant = applicantType === "TENANT";
  const out: [string, string][] = [["ID", tenant ? "Tenant's ID / passport" : "Applicant's ID / passport"],
    ["OWNERSHIP", tenant ? "Landlord's proof of ownership — title deed, sale agreement or allotment letter" : "Proof of ownership — title deed, sale agreement or allotment letter"]];
  if (tenant) out.push(["CONSENT", "Landlord's consent"], ["LEASE", "Tenancy agreement"], ["LANDLORD_ID", "Landlord's ID / passport"]);
  if (hasSewer) out.push(["DRAWING", "Technical drawing of the sewer connection (plan, ground & invert levels)"]);
  if (basis === "BOREHOLE") out.push(["BOREHOLE_PERMIT", "Borehole permit / WRA approval"]);
  return out;
}

/** Checklist of the required documents: each row shows whether it is attached and takes the file directly. */
export function DocChecklist({ required, kinds, value, onChange, have = [] }: { required: [string, string][]; kinds: Record<string, string>; value: Att[]; onChange: (v: Att[]) => void; have?: string[] }) {
  const [own, setOwn] = useState("TITLE_DEED");
  const add = async (kind: string, f?: File | null) => {
    if (!f) return;
    const [{ shrink }, { toDataUrl }] = await Promise.all([import("./common"), import("./pickers")]);
    const data = f.type.startsWith("image/") ? await shrink(f) : await toDataUrl(f);
    onChange([...value, { kind, name: f.name, data }]);
  };
  const got = (k: string) => [...value.map((v) => v.kind), ...have].some((x) => x === k || (k === "OWNERSHIP" && OWNERSHIP_PROOF.includes(x)));
  const done = required.filter(([k]) => got(k)).length;
  return (
    <div className="doc-check">
      <div className="doc-check-head"><b>Required documents</b><span className={`badge ${done === required.length ? "ok" : "warn"}`}>{done} of {required.length}</span></div>
      {required.map(([k, l]) => <div key={k} className={`doc-row ${got(k) ? "have" : ""}`}>
        <span className="tick">{got(k) ? "✓" : "•"}</span><span className="lbl">{l}{got(k) && <span className="small-note"> — {value.filter((v) => v.kind === k || (k === "OWNERSHIP" && OWNERSHIP_PROOF.includes(v.kind))).map((v) => `${kinds[v.kind] ?? v.kind}: ${v.name}`).join(", ") || "on file"}</span>}</span>
        {k === "OWNERSHIP" && !got(k) && <select value={own} onChange={(e) => setOwn(e.target.value)}>{OWNERSHIP_PROOF.map((x) => <option key={x} value={x}>{kinds[x] ?? lower(x)}</option>)}</select>}
        <label className="file-btn small">{got(k) ? "Add another" : "Attach"}<input type="file" accept="application/pdf,image/*" onChange={(e) => { add(k === "OWNERSHIP" ? own : k, e.target.files?.[0]); e.target.value = ""; }} /></label>
      </div>)}
    </div>
  );
}

export default function Connections() {
  const [sp, setSp] = useSearchParams();
  const tab = sp.get("tab") ?? "list";
  const { can } = useAuth();
  const approver = ["nc_water_1", "nc_water_2", "nc_sewer_1", "nc_sewer_2"].some((m) => can(m, "approve"));
  return (
    <>
      <PageHeader title="New connections"
        sub="Water and sewer applications from the portal, the counter and marketing leads — documents, survey, approvals, payment with the reference, account number, store and installation."
        actions={<UserBox />} />
      <Tabs value={tab} onChange={(t) => setSp(t === "list" ? {} : { tab: t })} tabs={[["list", "Applications"], ...(approver ? [["approvals", "Approvals"]] as [string, string][] : [])]} />
      {tab === "set" ? <Navigate to="/settings?tab=connections" replace /> : tab === "approvals" ? <Approvals /> : <List />}
    </>
  );
}

/** Approval queue shared by level 1 and level 2 approvers: each person sees what their water / sewer rights let them decide. */
function Approvals() {
  const [scope, setScope] = useState("MINE");
  const [q, setQ] = useState("");
  const d = useApi<any>(`/cis/connections/approvals?scope=${scope}`, [scope]);
  const [open, setOpen] = useState<number | null>(null);
  const rows = (d.data?.rows ?? []).filter((r: any) => !q || `${r.app_no} ${r.name} ${r.phone} ${r.zone} ${r.plot_no}`.toLowerCase().includes(q.toLowerCase()));
  const need = d.data?.needed ?? 2;
  const RIGHT: Record<string, string> = { nc_water_1: "Water L1", nc_water_2: "Water L2", nc_sewer_1: "Sewer L1", nc_sewer_2: "Sewer L2" };
  return (
    <>
      <div className="toolbar">
        <div className="seg"><button className={scope === "MINE" ? "on" : ""} onClick={() => setScope("MINE")}>Waiting for me</button><button className={scope === "ALL" ? "on" : ""} onClick={() => setScope("ALL")}>All pending approval</button></div>
        <label className="f">Search<input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Reference, name, zone" /></label>
        <span className="spacer" />
        {d.data && <span className="small-note">Your rights: {d.data.my_rights.map((m: string) => <span key={m} className="badge" style={{ marginLeft: 4 }}>{RIGHT[m] ?? m}</span>)}</span>}
      </div>
      <ErrorBox error={d.error} />
      <div className="card" style={{ padding: 0 }}><div className="tbl-wrap"><table>
        <thead><tr><th className="l">Reference</th><th className="l">Applicant</th><th className="l">Premises</th><th className="l">Service</th><th className="l">Progress</th><th className="l">You can decide</th><th>Waiting</th><th>Quotation</th></tr></thead>
        <tbody>{!d.data ? <tr><td colSpan={8}><Loading /></td></tr> : !rows.length ? <tr><td colSpan={8} className="muted">{scope === "MINE" ? "Nothing waiting for you." : "Nothing pending approval."}</td></tr> : rows.map((r: any) => (
          <tr key={r.id} className="clickable" onClick={() => setOpen(r.id)}>
            <td className="l mono">{r.app_no}</td><td className="l"><b>{r.name}</b><div className="small-note">{r.phone} · {lower(r.applicant_type ?? "owner")}</div></td>
            <td className="l">{r.plot_no} {r.landmark}<div className="small-note">{r.zone ?? "–"} / {r.route ?? "–"}</div></td>
            <td className="l">{lower(r.service)}{r.sewer_basis && r.sewer_basis !== "WATER_METER" && <div className="small-note">sewer: {lower(r.sewer_basis)}</div>}</td>
            <td className="l">{r.components.map((c: string) => <span key={c} className={`part-chip ${r.approvals_by_part[c] >= need ? "done" : ""}`}>{c === "WATER" ? "Water" : "Sewer"} {r.approvals_by_part[c]}/{need}</span>)}</td>
            <td className="l">{r.my_actions.length ? r.my_actions.map((x: any) => <span key={x.component} className="badge warn" style={{ marginRight: 4 }}>{x.component === "WATER" ? "Water" : "Sewer"} level {x.level}</span>) : <span className="small-note">{r.waiting.map((w: any) => `${lower(w.component)} L${w.level}`).join(", ") || "–"}</span>}</td>
            <td>{r.survey_at ? `${Math.max(0, Math.round((Date.now() - new Date(r.survey_at).getTime()) / 864e5))} d` : "–"}</td>
            <td>{r.quote_amount ? n0(r.quote_amount) : "–"}</td></tr>))}</tbody>
      </table></div></div>
      <p className="small-note">Water and sewer parts are approved separately, each to {need} level(s) by different people. Level 1 and level 2 rights (water and sewer) are set per profile under Admin → Users & rights.</p>
      {open !== null && <View id={open} onClose={() => setOpen(null)} onChanged={d.reload} />}
    </>
  );
}

function List() {
  const { can } = useAuth();
  const [sp] = useSearchParams();
  const [stage, setStage] = useState("OPEN");
  const [svc, setSvc] = useState("");
  const [q, setQ] = useState("");
  const d = useApi<any>(`/cis/connections/stages?${qs({ stage, q, service: svc })}`, [stage, q, svc]);
  const [open, setOpen] = useState<number | null>(null);
  const [reg, setReg] = useState<any>(null);
  useEffect(() => { const lead = sp.get("lead"); if (lead) get(`/cis/marketing/leads/${lead}/convert`).then((c) => c.kind === "APPLICATION" && setReg(c.prefill)).catch(() => null); }, []);
  const c = d.data?.stage_counts ?? {};
  const openN = STAGES.slice(0, 8).reduce((s, [k]) => s + (c[k] ?? 0), 0);
  return (
    <>
      <div className="pipeline stages">
        <button className={stage === "OPEN" ? "on" : ""} onClick={() => setStage("OPEN")}>In progress<b>{n0(openN)}</b></button>
        {STAGES.map(([k, l], i) => <span key={k} style={{ display: "contents" }}>{i > 0 && i !== 9 && <span className="arrow">→</span>}<button className={stage === k ? "on" : ""} onClick={() => setStage(k)}>{l}<b>{n0(c[k] ?? 0)}</b></button></span>)}
        <button className={stage === "REJECTED" ? "on" : ""} onClick={() => setStage("REJECTED")} style={{ marginLeft: "auto" }}>Rejected<b>{n0(c.REJECTED ?? 0)}</b></button>
        <button className={stage === "CANCELLED" ? "on" : ""} onClick={() => setStage("CANCELLED")}>Cancelled<b>{n0(c.CANCELLED ?? 0)}</b></button>
      </div>
      <div className="toolbar"><label className="f">Search<input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Reference / payment tag, name, phone, ID, account" /></label>
        <div className="seg">{[["", "All"], ["WATER", "Water"], ["SEWER", "Sewer"]].map(([k, l]) => <button key={k} className={svc === k ? "on" : ""} onClick={() => setSvc(k)}>{l}</button>)}</div>
        <span className="spacer" />
        {can("customers", "add") && <button onClick={() => setReg({})}><Icon name="plus" size={15} /> Register application</button>}</div>
      <ErrorBox error={d.error} />
      <div className="card" style={{ padding: 0 }}><div className="tbl-wrap"><table>
        <thead><tr><th className="l">Payment tag</th><th className="l">Applicant</th><th className="l">Premises</th><th className="l">Service</th><th className="l">Surveyor</th><th>Docs</th><th className="l">Approvals</th><th>Pay now</th><th>Paid</th><th className="l">Account</th><th className="l">Stage</th></tr></thead>
        <tbody>{!d.data ? <tr><td colSpan={11}><Loading /></td></tr> : !d.data.rows.length ? <tr><td colSpan={11} className="muted">Nothing here.</td></tr> : d.data.rows.map((a: any) => (
          <tr key={a.id} className="clickable" onClick={() => setOpen(a.id)}>
            <td className="l mono">{a.pay_tag ?? a.app_no}</td><td className="l"><b>{a.name}</b><div className="small-note">{a.phone} · {a.applicant_type === "TENANT" ? "tenant" : a.applicant_type === "COMPANY" ? "company" : "owner"}{a.campaign_name ? ` · ${a.campaign_name}` : ""}</div></td>
            <td className="l">{a.plot_no} {a.landmark}<div className="small-note">{a.zone ?? "–"} / {a.route ?? "–"} · {a.category}</div></td>
            <td className="l small-note">{lower(a.service)}{a.sewer_basis && a.sewer_basis !== "WATER_METER" ? ` · ${lower(a.sewer_basis)}` : ""}</td>
            <td className="l">{a.surveyor ?? "–"}</td><td>{a.docs}</td>
            <td className="l">{a.status === "SURVEYED" || Number(a.approvals) ? a.components.map((p: string) => <span key={p} className={`part-chip ${a.approvals_by_part[p] >= (a.approvals_needed ?? d.data.approvals_needed) ? "done" : ""}`}>{p === "WATER" ? "W" : "S"} {a.approvals_by_part[p]}/{a.approvals_needed ?? d.data.approvals_needed}</span>) : "–"}</td>
            <td>{a.upfront_amount ? n0(a.upfront_amount) : "–"}</td><td>{Number(a.paid) ? n0(a.paid) : "–"}</td>
            <td className="l mono">{a.acc_no ?? "–"}</td><td className="l"><StageBadge s={a.stage} label={a.stage_label} /></td></tr>))}</tbody>
      </table></div></div>
      {open !== null && <View id={open} onClose={() => setOpen(null)} onChanged={d.reload} />}
      {reg && <Register lead={reg} onClose={() => setReg(null)} onDone={(id) => { setReg(null); d.reload(); setOpen(id); }} />}
    </>
  );
}

export function Register({ onClose, onDone, lead }: { onClose: () => void; onDone: (id: number) => void; lead?: any }) {
  const notify = useNotify();
  const opts = useApi<any>("/cis/requests/settings");
  const cats = useApi<any>("/cis/lookup/categories");
  const cs = useApi<any>("/cis/connections/settings");
  const staff = useApi<any[]>("/cis/staff?module=customers&action=edit");
  const camps = useApi<any>("/cis/marketing/options");
  const tariff = useApi<any>("/cis/charges");
  const ref = useRefData();
  const L = lead ?? {};
  const [f, setF] = useState<any>({ opening_reason: "", accounts_requested: 1, applicant_type: L.applicant_type ?? "OWNER", expected_m3: "", name: L.name ?? "", phone: L.phone ?? "", gender: "", email: L.email ?? "", id_no: "", kra_pin: "",
    plot_no: L.plot_no ?? "", postal_address: "", landlord_name: "", landlord_phone: "", landlord_id_no: "", landlord_kra_pin: "", landlord_email: "", same_as_landlord: false, tenant_kra_pin: "",
    scheme: L.scheme ?? "", zone: L.zone ?? "", route: L.route ?? "", landmark: L.landmark ?? L.location ?? "",
    category: L.category ?? "Residential(individual)", service: L.service ?? "", households: L.households ?? 1, survey_type: "", survey_fee: "", surveyor: "", send_message: true, reason: "",
    sewer_basis: "", sewer_houses: "", sewer_avg_m3: "", sewer_source_acc: "",
    latitude: L.latitude ?? null, longitude: L.longitude ?? null, lead_id: L.lead_id ?? L.id, campaign_id: L.campaign_id ?? "", crm_id: L.crm_id ?? "",
    finance_materials: false, finance_months: 6, channel: L.lead_id || L.id ? "LEAD" : "WALK_IN" });
  const [docs, setDocs] = useState<Att[]>([]);
  const [busy, setBusy] = useState(false);
  useEffect(() => { if (ref && !f.service) setF((x: any) => ({ ...x, service: L.interest === "BOTH" ? serviceWith(ref, true, true, "WATER_AND_SEWER") : L.interest === "SEWER" ? serviceWith(ref, false, true, "SEWER_ONLY") : serviceWith(ref, true, false, "WATER_ONLY") })); }, [ref]);
  const sv = (ref?.services ?? []).find((x: any) => x.code === f.service) ?? {};
  const sewerOnly = !!sv.sewer && !sv.water;
  const basis = sv.sewer ? (sv.water ? "WATER_METER" : f.sewer_basis) : "";
  const sameSvcOwnership = (cs.data?.reason_purpose?.[f.opening_reason] === "OWNERSHIP") && f.service && f.service === f.__exService;
  const req = useMemo(() => requiredDocs(f.applicant_type, !!sv.sewer && !sameSvcOwnership, sameSvcOwnership ? "" : basis), [f.applicant_type, sv.sewer, basis, sameSvcOwnership]);
  const MIRROR: [string, string][] = [["name", "landlord_name"], ["phone", "landlord_phone"], ["id_no", "landlord_id_no"], ["kra_pin", "landlord_kra_pin"], ["email", "landlord_email"]];
  const set = (k: string, v: any) => setF((x: any) => {
    const n = { ...x, [k]: v };
    if (k === "same_as_landlord") MIRROR.forEach(([c, l]) => { n[l] = v ? (n[c] ?? "") : ""; });       // ticked: copy the customer; unticked: clear
    else if (n.same_as_landlord) MIRROR.forEach(([c, l]) => { if (k === c) n[l] = v; });
    if (k === "applicant_type" && v === "TENANT" && x.same_as_landlord) { n.same_as_landlord = false; MIRROR.forEach(([, l]) => { n[l] = ""; }); }
    if (k === "applicant_type" && (v === "COMPANY" || v === "GOVERNMENT")) n.gender = "COMPANY";
    if (k === "applicant_type" && v === "GOVERNMENT" && (cats.data?.categories ?? []).includes("GOVERNMENT")) { n.category = "GOVERNMENT"; n.deposit_class = ""; }
    if (k === "category") { n.deposit_class = ""; n.__depType = ""; }
    return n;
  });
  const purpose = cs.data?.reason_purpose?.[f.opening_reason] ?? "NEW";
  const linked = ["ADDITIONAL", "OWNERSHIP", "REOPEN"].includes(purpose);
  const [ex, setEx] = useState<any>(null);
  const [exBusy, setExBusy] = useState(false);
  const lookup = async () => {
    setExBusy(true);
    try {
      const r = await get(`/cis/connections/existing?${qs({ acc_no: f.existing_acc_no, purpose })}`);
      setEx(r);
      const p = Object.fromEntries(Object.entries(r.prefill).filter(([, v]) => v !== null && v !== undefined && v !== ""));
      const z = (ref?.zones ?? []).find((x: any) => x.zone === p.zone);
      setF((x: any) => ({ ...x, ...p, __exService: r.account.service, scheme: p.scheme ?? z?.scheme ?? x.scheme, ...(purpose === "OWNERSHIP" ? { name: "", phone: "", id_no: "", kra_pin: "", email: "" } : {}) }));
      notify({ tone: r.problems.length ? "warning" : "success", title: r.problems[0] ?? `Account ${r.account.acc_no} loaded — check and update anything that has changed` });
    } catch (e: any) { setEx(null); notify({ tone: "error", title: "Not found", text: e.message }); }
    finally { setExBusy(false); }
  };
  const save = async () => {
    setBusy(true);
    try {
      const body = { ...f, sewer_basis: basis || null, documents: docs, campaign_id: f.campaign_id || null, existing_acc_no: linked ? f.existing_acc_no : null };
      const r = await post("/cis/connections", body);
      if (r.kind === "REQUEST") {
        notify({ tone: "success", title: `Change of ownership sent for approval — ${r.ref}`, text: `Same service, so it goes to Requests as a change of account details (${r.levels} approval level${r.levels > 1 ? "s" : ""}). The previous owner's data is archived when it is approved.` });
        onClose(); return;
      }
      notify({ tone: "success", title: `${r.ref} registered`, text: `Payment tag ${r.ref} sent to the applicant by SMS.${f.surveyor ? ` Survey sent to ${f.surveyor}${f.send_message ? " (SMS sent)" : ""}.` : ""}` }); onDone(r.id);
    }
    catch (e: any) { notify({ tone: "error", title: "Not registered", text: e.message }); }
    finally { setBusy(false); }
  };
  const routes: any[] = ref?.routes ?? [];
  const zones: any[] = (ref?.zones ?? []).filter((z: any) => z.scheme !== "UNMAPPED" && (!f.scheme || z.scheme === f.scheme));
  const zRoutes = routes.filter((r) => r.active && r.zone === f.zone);
  const R = <span className="req">*</span>;
  const fld = (k: string, l: any, p: any = {}) => <label className="f" key={k}>{l}<input value={f[k] ?? ""} onChange={(e) => set(k, e.target.value)} {...p} /></label>;
  const types: any[] = cs.data?.survey_types ?? [];
  const tenant = f.applicant_type === "TENANT";
  const tcls = Object.entries(tariff.data?.categories ?? {}).find(([, cs]: any) => (cs as string[]).some((c) => c.toUpperCase() === String(f.category).toUpperCase()))?.[0] ?? "other";
  const depOpts: any[] = (tariff.data?.charges ?? []).filter((c: any) => c.group === "DEPOSIT" && c.active !== false && (!c.classes?.length || c.classes.includes(tcls)));
  const haveKinds = [...docs.map((d) => d.kind), ...(ex?.docs_count ? ex.docs_on_file : [])];
  const missing = req.filter(([k]) => !haveKinds.some((d: string) => d === k || (k === "OWNERSHIP" && OWNERSHIP_PROOF.includes(d))));
  return (
    <Modal wide title="New connection application" onClose={onClose}>
      <div className="grid" style={{ gridTemplateColumns: "minmax(0,1.55fr) minmax(0,1fr)", gap: 16 }}>
        <div>
          <div className="form-sec"><h4>1 · Who is applying</h4>
            <div className="seg" style={{ marginBottom: 10 }}>{Object.entries({ OWNER: "Owner", TENANT: "Tenant (landlord's consent)", COMPANY: "Company / institution", GOVERNMENT: "Government agency" }).map(([k, v]: any) =>
              <button key={k} type="button" className={f.applicant_type === k ? "on" : ""} onClick={() => set("applicant_type", k)}>{v}</button>)}</div>
            <div className="form-grid two">
              <label className="f"><span>Account opening reason {R}</span><select value={f.opening_reason} onChange={(e) => set("opening_reason", e.target.value)}><option value="">Choose…</option>{(cs.data?.opening_reasons ?? []).map((r: string) => <option key={r}>{r}</option>)}</select></label>
              {fld("accounts_requested", "Number of accounts", { type: "number", min: 1 })}
            </div>
            {linked && <div className="existing-box">
              <div style={{ display: "flex", gap: 8, alignItems: "end", flexWrap: "wrap" }}>
                <label className="f" style={{ flex: 1, minWidth: 200 }}><span>{purpose === "REOPEN" ? "Closed account number" : "Existing account number"} {R}</span>
                  <input value={f.existing_acc_no ?? ""} onChange={(e) => { set("existing_acc_no", e.target.value.trim()); setEx(null); }} onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); lookup(); } }} placeholder="e.g. 10102128" /></label>
                <button type="button" className="secondary" disabled={!f.existing_acc_no || exBusy} onClick={lookup}><Icon name="search" size={14} /> Look up</button>
              </div>
              <div className="small-note" style={{ marginTop: 4 }}>{purpose === "ADDITIONAL" ? "A new account on the same plot: the owner's details and documents on file are copied in — update anything that has changed."
                : purpose === "OWNERSHIP" ? "The premises come from the account; enter the new owner and attach their ID and proof of ownership. Same service → a change of account details for approval; adding water / sewer → the connection steps for the added part."
                : "Details on file are filled in: correct what no longer matches (phone, ID, KRA PIN, tariff) and attach any missing documents. It then goes through survey, approvals and payment for the service being re-activated."}</div>
              {ex && <div className={`existing-card ${ex.problems.length ? "bad" : ""}`}>
                <div><b>{ex.account.acc_no}</b> · {ex.account.name} <span className="badge">{ex.status_label ?? ex.account.status}</span> <span className="badge info">{lower(ex.account.service)}</span></div>
                <div className="small-note">{[ex.account.plot_no, ex.account.zone, ex.account.route, ex.account.category].filter(Boolean).join(" · ")} · meter {ex.account.meter_no ?? "–"} · balance <b>KES {n0(ex.balance)}</b></div>
                <div className="small-note">Documents on file: {ex.docs_on_file.length ? ex.docs_on_file.map(lower).join(", ") : "none"}{ex.docs_count ? " (they count for this application)" : purpose === "OWNERSHIP" ? " (not used: the new owner's documents are needed)" : ""}</div>
                {purpose === "OWNERSHIP" && ex.add_service && <div className="small-note">Can also add <b>{lower(ex.add_service)}</b>: choose “{lower(ex.service_with_addition)}” as the service to connect it with the change of ownership.</div>}
                {[...ex.problems.map((p: string) => <div key={p} className="bad-text">{p}</div>), ...ex.notes.map((n: string) => <div key={n} className="small-note">• {n}</div>)]}
              </div>}
            </div>}
          </div>

          <div className="form-sec"><h4>2 · Customer {tenant ? "(tenant)" : ""}</h4>
            <div className="form-grid two">
              {fld("name", <span>Customer name {R}</span>)}{fld("phone", <span>Primary mobile {R}</span>, { placeholder: "07xx xxx xxx" })}
              {fld("id_no", <span>{tenant ? "Tenant's ID / passport" : f.applicant_type === "COMPANY" ? "Registration no" : f.applicant_type === "GOVERNMENT" ? "Authorised officer's ID" : "National ID / passport"} {R}</span>)}
              {tenant ? fld("tenant_kra_pin", "Tenant's KRA PIN (tenant applying)", { placeholder: "A00…" }) : fld("kra_pin", "KRA PIN")}
              <label className="f">Gender<select value={f.gender} onChange={(e) => set("gender", e.target.value)}><option value="">–</option>{Object.entries(cs.data?.genders ?? {}).map(([k, v]: any) => <option key={k} value={k}>{v}</option>)}</select></label>
              {fld("email", "Email")}
              {fld("postal_address", <span>Postal address {R}</span>, { placeholder: "P.O. Box …" })}
              <label className="f"><span>Customer type (tariff category) {R}</span><select value={f.category} onChange={(e) => set("category", e.target.value)}>{Object.keys(cats.data?.deposits ?? {}).filter((k) => k !== "_default").concat((cats.data?.categories ?? []).filter((c: string) => !(c in (cats.data?.deposits ?? {})))).map((c) => <option key={c}>{c}</option>)}</select></label>
              <DepositPick opts={depOpts} tariffRef={tariff.data?.tariff?.reference} f={f} setF={setF} />
            </div></div>

          <div className="form-sec"><h4>3 · Landlord / property owner</h4>
            {!tenant && <label className="check" style={{ marginBottom: 8 }}><input type="checkbox" checked={f.same_as_landlord} onChange={(e) => set("same_as_landlord", e.target.checked)} /> The customer is the landlord / property owner — fill this in from the customer's details</label>}
            <div className="form-grid two">
              {fld("landlord_name", <span>Landlord name {tenant && R}</span>, { disabled: f.same_as_landlord })}{fld("landlord_phone", <span>Landlord phone {tenant && R}</span>, { placeholder: "07xx xxx xxx", disabled: f.same_as_landlord })}
              {fld("landlord_id_no", <span>Landlord ID no {tenant && R}</span>, { disabled: f.same_as_landlord })}{fld("landlord_kra_pin", "Landlord KRA PIN", { disabled: f.same_as_landlord })}
            </div>
            {f.same_as_landlord && <div className="small-note" style={{ marginTop: 4 }}>Kept in step with the customer's details. Untick to enter a different landlord (the fields are cleared).</div>}
          </div>

          <div className="form-sec"><h4>4 · Premises and service</h4>
            <div className="form-grid two">
              {fld("plot_no", <span>Plot no {R}</span>)}{fld("landmark", "Estate / landmark")}
              <label className="f"><span>Scheme / region {R}</span><select value={f.scheme} onChange={(e) => setF({ ...f, scheme: e.target.value, zone: "", route: "" })}><option value="">Choose…</option>{(ref?.schemes ?? []).filter((x: string) => x !== "UNMAPPED").map((x: string) => <option key={x}>{x}</option>)}</select></label>
              <label className="f"><span>Zone {R}</span><select value={f.zone} onChange={(e) => { const z = zones.find((x) => x.zone === e.target.value); setF({ ...f, zone: e.target.value, scheme: z?.scheme ?? f.scheme, route: "" }); }}><option value="">Choose…</option>{zones.map((z) => <option key={z.zone} value={z.zone}>{z.zone}</option>)}</select></label>
              <label className="f">Route<select value={f.route} disabled={!f.zone} onChange={(e) => set("route", e.target.value)}><option value="">– (surveyor confirms)</option>{zRoutes.map((r) => <option key={r.id} value={r.route}>{r.route}</option>)}</select></label>
              <label className="f"><span>Service {R}</span><select value={f.service} onChange={(e) => set("service", e.target.value)}>{connectionServices(ref).filter((x: any) => x.code !== "SEWER_METERED").map((x) => <option key={x.code} value={x.code}>{x.label}</option>)}</select></label>
              {fld("households", "Households / units", { type: "number" })}
            </div>
            {sv.sewer && !sameSvcOwnership && <div className="callout" style={{ marginTop: 8 }}>
              <b>How the sewer will be billed</b>
              {sv.water ? <div className="small-note">Water and sewer: a percentage of the water meter reading (set in the tariff).</div> :
                <><div className="basis-grid">{["HOUSES", "AVERAGE", "OWN_METER", "BOREHOLE"].map((k) => <label key={k} className={`basis-card ${f.sewer_basis === k ? "on" : ""}`}><input type="radio" checked={f.sewer_basis === k} onChange={() => set("sewer_basis", k)} /><b>{SEWER_BASIS[k]}</b></label>)}</div>
                  <div className="form-grid two" style={{ marginTop: 6 }}>
                    {f.sewer_basis === "HOUSES" && fld("sewer_houses", <span>Houses / units connected {R}</span>, { type: "number", min: 1 })}
                    {f.sewer_basis === "AVERAGE" && fld("sewer_avg_m3", <span>Average monthly volume (m³) {R}</span>, { type: "number", min: 0 })}
                    {f.sewer_basis === "BOREHOLE" && fld("sewer_source_acc", <span>Borehole permit no / meter account {R}</span>)}
                    {f.sewer_basis === "OWN_METER" && fld("sewer_source_acc", "Meter make / serial (if known)")}
                  </div>
                  {(f.sewer_basis === "OWN_METER" || f.sewer_basis === "BOREHOLE") && <div className="small-note">A meter job is raised with the account; the meter is read monthly and the sewer is billed on its volume.</div>}</>}
            </div>}
          </div>

          <div className="form-sec"><h4>5 · Survey, terms and source</h4>
            <div className="form-grid two">
              <label className="f">Survey type<select value={f.survey_type} onChange={(e) => { const t = types.find((x) => x.code === e.target.value); setF({ ...f, survey_type: e.target.value, survey_fee: t ? t.fee : "" }); }}><option value="">–</option>{types.map((t) => <option key={t.code} value={t.code}>{t.label}</option>)}</select></label>
              {fld("survey_fee", "Survey fee (KES)", { type: "number", min: 0 })}
              <label className="f">Select surveyor<select value={f.surveyor} onChange={(e) => set("surveyor", e.target.value)}><option value="">– assign later</option>{(staff.data ?? []).map((u) => <option key={u.username} value={u.username}>{u.full_name} ({u.profile})</option>)}</select></label>
              <label className="check" style={{ alignSelf: "end" }}><input type="checkbox" checked={f.send_message} disabled={!f.surveyor} onChange={(e) => set("send_message", e.target.checked)} /> <span className="req-text">Send message to the surveyor</span></label>
              <label className="f">Channel<select value={f.channel} onChange={(e) => set("channel", e.target.value)}><option value="WALK_IN">Walk-in</option><option value="LEAD">Marketing lead</option><option value="PHONE">Phone</option><option value="FIELD">Field</option></select></label>
              <label className="f">Campaign<select value={f.campaign_id ?? ""} onChange={(e) => set("campaign_id", e.target.value ? Number(e.target.value) : "")}><option value="">–</option>{(camps.data?.campaigns ?? []).filter((c: any) => c.status !== "CLOSED" || c.id === f.campaign_id).map((c: any) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></label>
              <label className="f" style={{ gridColumn: "1 / -1" }}>Reason / enquiry<textarea rows={2} value={f.reason} onChange={(e) => set("reason", e.target.value)} placeholder="What the customer asked for, anything the surveyor should know" /></label>
              <label className="check" style={{ gridColumn: "1 / -1" }}><input type="checkbox" checked={f.finance_materials} onChange={(e) => set("finance_materials", e.target.checked)} /> Materials in monthly instalments
                {f.finance_materials && <input type="number" min={2} max={cs.data?.finance_max_months ?? 6} value={f.finance_months} onChange={(e) => set("finance_months", Number(e.target.value))} style={{ width: 60, marginLeft: 8 }} />}{f.finance_materials && " months"}</label>
            </div></div>
        </div>
        <div>
          {opts.data && <DocChecklist required={req} kinds={opts.data.document_kinds} value={docs} onChange={setDocs} have={ex?.docs_count ? ex.docs_on_file : []} />}
          <details style={{ marginTop: 8 }}><summary className="small-note">Other documents (signed application form, KRA PIN, photos…)</summary>
            {opts.data && <DocPicker kinds={opts.data.document_kinds} value={docs} onChange={setDocs} />}</details>
          <div style={{ marginTop: 12 }}><b>GPS point of the premises</b> {R}<PointPicker lat={f.latitude} lon={f.longitude} onChange={(la, lo) => setF({ ...f, latitude: la, longitude: lo })} height={300} /></div>
          <div className="small-note" style={{ marginTop: 8 }}>The application reference is the customer's <b>payment tag</b>: survey fee, connection fee, deposit and materials are paid with it on Paybill until the account number is issued — and payments with it still reach the account afterwards.</div>
        </div>
      </div>
      <div style={{ display: "flex", gap: 8, justifyContent: "flex-end", alignItems: "center", marginTop: 12 }}>
        {missing.length > 0 && cs.data?.docs_at_registration && <span className="small-note" style={{ marginRight: "auto", color: "var(--warn)" }}>Attach {missing.length} more required document{missing.length > 1 ? "s" : ""} to save</span>}
        <button className="secondary" onClick={onClose}>Cancel</button><button disabled={f.latitude == null || busy} onClick={save}>{f.surveyor ? "Save and send to survey" : "Save"}</button></div>
    </Modal>
  );
}

export function SurveyForm({ app, materials, schemes, outlets, onSubmit, busy }: { app: any; materials: any[]; schemes: any[]; outlets: string[]; onSubmit: (b: any) => void; busy?: boolean }) {
  const s0 = app.survey ?? {};
  const [f, setF] = useState<any>({ feasible: s0.feasible ?? true, outlet_size: app.pipe_size ?? "0.5", main_size: s0.main_size ?? "", main_material: s0.main_material ?? "uPVC", distance_m: app.distance_m ?? "",
    service_pipe: s0.service_pipe ?? "HDPE 20 mm", road_crossing: s0.road_crossing ?? "NONE", crossing_length_m: s0.crossing_length_m ?? "", elevation_m: s0.elevation_m ?? "", relative_to_main: s0.relative_to_main ?? "LEVEL",
    sewer_line_size: s0.sewer_line_size ?? "", sewer_gradient_ok: s0.sewer_gradient_ok ?? true, drawing_matches: s0.drawing_matches ?? true, inspection_chamber: s0.inspection_chamber ?? true, road_reserve_permit: s0.road_reserve_permit ?? false,
    pressure_ok: s0.pressure_ok ?? true, storage_tank: s0.storage_tank ?? false, meter_location: s0.meter_location ?? "", sewer_manhole_distance_m: s0.sewer_manhole_distance_m ?? "", sewer_invert_depth_m: s0.sewer_invert_depth_m ?? "",
    soil: s0.soil ?? "", existing_connection: s0.existing_connection ?? "NONE", notes: app.survey_note ?? "", scheme: app.scheme ?? "", zone: app.zone ?? "", route: app.route ?? "",
    latitude: app.latitude, longitude: app.longitude, gps_accuracy: null });
  const [bom, setBom] = useState<any[]>((app.bom ?? []).map((b: any) => ({ code: b.code, qty: b.qty })));
  const [photos, setPhotos] = useState<string[]>([]);
  const set = (k: string, v: any) => setF({ ...f, [k]: v });
  const zones = [...new Set(schemes.filter((s) => !f.scheme || s.scheme === f.scheme).map((s) => s.zone))];
  const routes = schemes.filter((s) => (!f.scheme || s.scheme === f.scheme) && (!f.zone || s.zone === f.zone));
  const mat = (c: string) => materials.find((m) => m.code === c);
  const total = bom.reduce((s, b) => s + Number(b.qty || 0) * Number(mat(b.code)?.unit_price ?? 0), 0);
  const suggest = () => {
    const sz = f.outlet_size === "0.75" ? "25" : f.outlet_size === "1" ? "32" : "20";
    const d = Number(f.distance_m || 0);
    const list = [[`SADDLE-${sz === "20" ? "63-20" : "90-25"}`, 1], [`FERRULE-20`, 1], [`PE-${sz}`, Math.ceil(d * 1.05)], [`GV-${sz}`, 1], ["METER-BOX", 1], ["ADPT-M-20", 2], ["ELBOW-20", 2], ["TAPE", 2]] as [string, number][];
    if (f.road_crossing !== "NONE" && f.crossing_length_m) list.push(["SLEEVE-50", Math.ceil(Number(f.crossing_length_m))]);
    setBom(list.filter(([c]) => mat(c)).map(([code, qty]) => ({ code, qty })));
  };
  const sel = (k: string, l: string, opts: [string, string][]) => <label className="f">{l}<select value={String(f[k])} onChange={(e) => set(k, e.target.value === "true" ? true : e.target.value === "false" ? false : e.target.value)}>{opts.map(([v, t]) => <option key={v} value={v}>{t}</option>)}</select></label>;
  const num = (k: string, l: string) => <label className="f">{l}<input inputMode="decimal" value={f[k] ?? ""} onChange={(e) => set(k, e.target.value)} /></label>;
  return (
    <div>
      <div className="form-grid survey-grid">
        {sel("feasible", "Connection feasible", [["true", "Yes"], ["false", "No"]])}
        <label className="f">Outlet (connection) size<select value={f.outlet_size} onChange={(e) => set("outlet_size", e.target.value)}>{outlets.map((o) => <option key={o} value={o}>{o}"</option>)}</select></label>
        {num("distance_m", "Distance from the main (m)")}
        {num("main_size", "Main line size")}
        {sel("main_material", "Main line material", [["uPVC", "uPVC"], ["HDPE", "HDPE"], ["GI", "GI"], ["AC", "Asbestos cement"], ["DI", "Ductile iron"], ["OTHER", "Other"]])}
        <label className="f">Service pipe<input value={f.service_pipe} onChange={(e) => set("service_pipe", e.target.value)} /></label>
        {sel("road_crossing", "Road crossing", [["NONE", "None"], ["MURRAM", "Murram road"], ["TARMAC", "Tarmac (boring / permit)"], ["DRAINAGE", "Drainage / culvert"]])}
        {f.road_crossing !== "NONE" && num("crossing_length_m", "Crossing length (m)")}
        {num("elevation_m", "Elevation of the premises (m above sea level)")}
        {sel("relative_to_main", "Premises compared with the main", [["LEVEL", "About level"], ["ABOVE", "Above (pressure risk)"], ["BELOW", "Below"]])}
        {sel("pressure_ok", "Pressure adequate", [["true", "Yes"], ["false", "No — booster / tank needed"]])}
        {sel("storage_tank", "Storage tank recommended", [["false", "No"], ["true", "Yes"]])}
        {sel("existing_connection", "Existing / illegal connection found", [["NONE", "None"], ["LEGAL", "Legal (other account)"], ["ILLEGAL", "Illegal — report"]])}
        <label className="f">Meter position<input value={f.meter_location} onChange={(e) => set("meter_location", e.target.value)} placeholder="e.g. outside the gate, left" /></label>
        {(app.service ?? "").includes("SEWER") && <>{num("sewer_manhole_distance_m", "Distance to sewer manhole (m)")}{num("sewer_invert_depth_m", "Manhole invert depth (m)")}
          {num("sewer_line_size", "Public sewer size (mm)")}{sel("sewer_gradient_ok", "Fall to the sewer adequate", [["true", "Yes"], ["false", "No — pump / re-route"]])}
          {sel("drawing_matches", "Site matches the technical drawing", [["true", "Yes"], ["false", "No — note the differences"]])}{sel("inspection_chamber", "Inspection chamber at the boundary", [["true", "Yes"], ["false", "To be built"]])}
          {sel("road_reserve_permit", "Road reserve opening permit needed", [["false", "No"], ["true", "Yes"]])}</>}
        {sel("soil", "Ground", [["", "–"], ["SOIL", "Soil"], ["MURRAM", "Murram"], ["ROCK", "Rock"], ["PAVED", "Paved"]])}
        <label className="f">Scheme<select value={f.scheme} onChange={(e) => setF({ ...f, scheme: e.target.value, zone: "", route: "" })}><option value="">–</option>{[...new Set(schemes.map((s) => s.scheme))].map((s) => <option key={s}>{s}</option>)}</select></label>
        <label className="f">Zone<select value={f.zone} onChange={(e) => setF({ ...f, zone: e.target.value, route: "" })}><option value="">–</option>{zones.map((z) => <option key={z}>{z}</option>)}</select></label>
        <label className="f">Route<select value={f.route} onChange={(e) => { const r = routes.find((x) => x.route === e.target.value); setF({ ...f, route: e.target.value, zone: r?.zone ?? f.zone, scheme: r?.scheme ?? f.scheme }); }}><option value="">–</option>{routes.map((r) => <option key={r.id} value={r.route}>{r.route}</option>)}</select></label>
      </div>
      <div style={{ marginTop: 10 }}><div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}><b>Materials and fittings (bill of quantities)</b>
        <button type="button" className="ghost small" onClick={suggest}>Suggest from size and distance</button></div>
        <table className="bom"><tbody>{bom.map((b, i) => <tr key={i}>
          <td className="l"><select value={b.code} onChange={(e) => setBom(bom.map((x, j) => j === i ? { ...x, code: e.target.value } : x))}>{materials.map((m) => <option key={m.code} value={m.code}>{m.name}</option>)}</select></td>
          <td><input inputMode="decimal" value={b.qty} onChange={(e) => setBom(bom.map((x, j) => j === i ? { ...x, qty: e.target.value } : x))} style={{ width: 70 }} /> {mat(b.code)?.unit}</td>
          <td>{n0(Number(b.qty || 0) * Number(mat(b.code)?.unit_price ?? 0))}</td><td><button type="button" className="ghost small" onClick={() => setBom(bom.filter((_, j) => j !== i))}>×</button></td></tr>)}
          <tr><td className="l"><button type="button" className="ghost small" onClick={() => setBom([...bom, { code: materials[0]?.code, qty: 1 }])}>+ add item</button></td><td className="muted">materials</td><td><b>{n0(total)}</b></td><td></td></tr></tbody></table></div>
      <div className="form-grid" style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10, marginTop: 10 }}>
        <label className="f">Notes {!f.feasible && "(why not feasible — required)"}<textarea rows={3} value={f.notes} onChange={(e) => set("notes", e.target.value)} /></label>
        <label className="f">Site photos (up to 4)<input type="file" accept="image/*" capture="environment" multiple onChange={async (e) => { const { shrink } = await import("./common"); const fs = Array.from(e.target.files ?? []).slice(0, 4); setPhotos(await Promise.all(fs.map(shrink))); }} />
          {photos.length > 0 && <span className="small-note">{photos.length} photo(s)</span>}</label>
      </div>
      <div style={{ marginTop: 8 }}><b>Meter point GPS</b><PointPicker lat={f.latitude} lon={f.longitude} onChange={(la, lo, acc) => setF({ ...f, latitude: la, longitude: lo, gps_accuracy: acc ?? null })} height={220} /></div>
      <button style={{ marginTop: 10 }} disabled={busy} onClick={() => onSubmit({ ...f, bom, photos })}>Submit survey</button>
    </div>
  );
}

function View({ id, onClose, onChanged }: { id: number; onClose: () => void; onChanged: () => void }) {
  const notify = useNotify();
  const { can, me } = useAuth();
  const d = useApi<any>(`/cis/connections/${id}`, [id]);
  const staff = useApi<any[]>("/cis/staff?module=customers&action=edit");
  const ref = useRefData();
  const opts = useApi<any>("/cis/requests/settings");
  const [mode, setMode] = useState<string | null>(null);
  const [f, setF] = useState<any>({});
  const [docs, setDocs] = useState<Att[]>([]);
  const [svData, setSvData] = useState<any>(null);
  const a = d.data?.application;
  useEffect(() => { if (mode === "survey" && !svData) Promise.all([get("/cis/meters/materials"), get("/settings/reference"), get("/cis/connections/settings")]).then(([m, s, st]) => setSvData({ m: m.filter((x: any) => x.active), s: s.routes, o: st.outlets })); }, [mode]);
  const act = async (fn: () => Promise<any>, msg: (r: any) => string) => { try { const r = await fn(); notify({ tone: "success", title: msg(r) }); setMode(null); d.reload(); onChanged(); } catch (e: any) { notify({ tone: "error", title: "Not done", text: e.message }); } };
  const due = a ? Math.max(0, Number(a.upfront_amount ?? 0) - d.data.paid) : 0;
  const st = d.data?.stage;
  const need = d.data?.approvals_needed ?? 2;
  // the parts (water / sewer) this user can approve now: their right for the part's next level, and not already approved by them
  const myParts: { component: string; level: number }[] = !st || a?.status !== "SURVEYED" ? [] : st.components.flatMap((c: string) => {
    const done = st.approvals_by_part[c] ?? 0; if (done >= need) return [];
    const lvl = done + 1; const mod = `nc_${c.toLowerCase()}_${lvl <= 1 ? 1 : 2}`;
    const already = d.data.approvals.some((x: any) => x.decision === "APPROVED" && (x.component ?? st.components[0]) === c && x.by_user?.toLowerCase() === me?.username?.toLowerCase());
    const conflict = [a.survey_by, a.source !== "PORTAL" ? a.created_by : null].some((u) => u && u.toLowerCase() === me?.username?.toLowerCase());
    return can(mod, "approve") && !already && !conflict ? [{ component: c, level: lvl }] : [];
  });
  const stIdx = st ? STAGES.findIndex(([k]) => k === st.stage) : -1;
  const steps = STAGES.filter(([k]) => !(k === "SEWER_INSTALLATION" && !st?.components?.includes("SEWER")) && !(k === "STORE_ISSUING" && st && !a?.job_id && ["PAID", "INSTALLING", "ACTIVE"].includes(a?.status)) && !(k === "GROUND_INSTALLATION" && st && !a?.job_id && ["PAID", "INSTALLING", "ACTIVE"].includes(a?.status)) && k !== (a?.job_id || st?.components?.includes("WATER") ? "CONNECTED" : "METERED"));
  return (
    <Modal wide title={a ? <>{a.app_no} · {a.name} {st && <StageBadge s={st.stage} label={st.stage_label} />}</> : "Application"} onClose={onClose}>
      <ErrorBox error={d.error} />
      {!a ? <Loading /> : <div className="grid" style={{ gridTemplateColumns: "minmax(0,1.35fr) minmax(0,1fr)", gap: 16 }}>
        <div>
          {st && !["REJECTED", "CANCELLED"].includes(st.stage) ? <ol className="steps">{steps.map(([k, l]) => { const i = STAGES.findIndex(([x]) => x === k); return <li key={k} className={i < stIdx ? "done" : i === stIdx ? "now" : ""}>{l}</li>; })}</ol>
            : st && <div className="callout bad" style={{ marginBottom: 8 }}>{st.stage_label}{a.decision_note ? ` — ${a.decision_note}` : ""}</div>}
          <div className="tag-strip"><span>Payment tag</span><b className="mono">{a.pay_tag ?? a.app_no}</b><span className="small-note">Paybill {d.data.company?.paybill} · account <b>{a.pay_tag ?? a.app_no}</b>{a.acc_no ? ` — now also account ${a.acc_no}` : " until the account number is issued"}</span></div>
          <table className="kv-wrap"><tbody>{[["Applicant", `${a.name} · ${a.applicant_type === "TENANT" ? "tenant" : a.applicant_type === "COMPANY" ? "company" : "owner"} · ID ${a.id_no ?? "–"} · KRA ${a.tenant_kra_pin ?? a.kra_pin ?? "–"} · ${a.phone ?? ""} ${a.email ?? ""}${a.gender ? " · " + lower(a.gender) : ""}${a.postal_address ? " · " + a.postal_address : ""}`],
            ...(a.opening_reason || a.reason ? [["Request", `${a.opening_reason ?? ""}${a.accounts_requested > 1 ? ` · ${a.accounts_requested} accounts` : ""}${a.reason ? " — " + a.reason : ""}`]] : []),
            ...(a.landlord_name || a.landlord_phone ? [["Landlord", `${a.landlord_name ?? ""} ${a.landlord_phone ?? ""}${a.landlord_id_no ? " · ID " + a.landlord_id_no : ""}${a.landlord_kra_pin ? " · KRA " + a.landlord_kra_pin : ""}${a.same_as_landlord ? " · the customer is the landlord" : ""}`]] : []),
            ...(a.sewer_basis ? [["Sewer billing", `${SEWER_BASIS[a.sewer_basis] ?? a.sewer_basis}${a.sewer_houses ? ` · ${a.sewer_houses} houses` : ""}${a.sewer_avg_m3 ? ` · ${n0(a.sewer_avg_m3)} m³ a month` : ""}${a.sewer_source_acc ? ` · ${a.sewer_source_acc}` : ""}`]] : []),
            ...(a.survey_type || Number(a.survey_fee) > 0 ? [["Survey type", `${a.survey_type ?? "–"} · fee ${kes(a.survey_fee ?? 0)}${a.returned_count ? ` · returned ${a.returned_count}×` : ""}`]] : []),
            ["Premises", `${a.plot_no ?? ""} ${a.landmark ?? ""} · ${a.scheme ?? "–"} / ${a.zone ?? "–"} / ${a.route ?? "–"}`],
            ["Connection", `${a.category} · ${lower(a.service)} · ${a.households ?? 1} household(s) · ${lower(a.source)}`],
            ["Payment terms", a.finance_materials ? `materials over ${a.finance_months} months` : "all at once"],
            ...(a.surveyor ? [["Survey", `${a.surveyor}${a.survey_at ? ` · done ${dateTime(a.survey_at)} · outlet ${a.pipe_size}" · ${n0(a.distance_m)} m · ${a.feasible ? "feasible" : "NOT feasible"}` : " · waiting"}`]] : []),
            ...(a.acc_no ? [["Account", <Link key="x" to={`/cis/accounts/${a.acc_no}`}>{a.acc_no}</Link>]] : []),
            ...(d.data.job ? [["Meter job", `${d.data.job.job_no} · ${lower(d.data.job.status)} ${d.data.job.technician ? "· " + d.data.job.technician : ""} ${d.data.job.new_meter_no ? "· meter " + d.data.job.new_meter_no : ""}`]] : []),
            ...(d.data.requisition ? [["Store", `${d.data.requisition.req_no} · ${lower(d.data.requisition.status)}`]] : []),
            ...(d.data.sewer_job ? [["Sewer works", <span key="sj">{d.data.sewer_job.job_no} · {lower(d.data.sewer_job.status)}{d.data.sewer_job.crew ? ` · ${d.data.sewer_job.crew}` : ""} · <Link to="/cis/sewer-works">open Sewer works</Link></span>]] : []),
            ...(d.data.plan ? [["Materials plan", `${d.data.plan.plan_no} · ${d.data.plan.installments} × ${kes(d.data.plan.installment)} · ${lower(d.data.plan.status)}`]] : []),
          ].map(([k, v]: any) => <tr key={k}><td className="l muted" style={{ width: 120 }}>{k}</td><td className="l">{v}</td></tr>)}</tbody></table>

          {a.existing_acc_no && <div className="existing-card" style={{ marginTop: 10 }}><b>{({ ADDITIONAL: "Additional connection on the plot of", OWNERSHIP: "Change of ownership of", REOPEN: "Re-opening of" } as any)[a.purpose] ?? "Linked to"} account <Link to={`/cis/accounts/${a.existing_acc_no}`}>{a.existing_acc_no}</Link></b>
            {d.data.existing && <div className="small-note">{d.data.existing.account.name} · {d.data.existing.status_label} · {lower(d.data.existing.account.service)} · balance KES {n0(d.data.existing.balance)}{a.purpose === "OWNERSHIP" ? " · the previous owner's data is archived when the account changes hands" : ""}</div>}</div>}
          {d.data.missing_docs.length > 0 && <div className="callout warn" style={{ marginTop: 10 }}>Documents missing: {d.data.missing_docs.map((m: string) => (d.data.required_docs ?? []).find((x: any) => x.code === m)?.label ?? lower(m)).join("; ")}</div>}

          {/* actions by stage */}
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginTop: 12 }}>
            {["SUBMITTED", "SURVEY"].includes(a.status) && can("customers", "edit") && <button onClick={() => { setMode("assign"); setF({ surveyor: a.surveyor ?? "", send_message: true }); }}>{a.surveyor ? "Re-assign survey" : "Assign survey"}</button>}
            {["SURVEY", "SURVEYED"].includes(a.status) && can("customers", "edit") && !d.data.approvals.length && <button className="secondary" onClick={() => setMode("survey")}>Record survey (office)</button>}
            {myParts.length > 0 && <><button onClick={() => { const c = d.data.charges ?? {}; setMode("decide"); setF({ component: myParts[0].component, note: "", scheme: a.scheme ?? "", zone: a.zone ?? "", route: a.route ?? "", deposit: c.deposit ?? "", connection_fee: c.connection_fee ?? "", sewer_connection: c.sewer_connection ?? "", materials: c.materials ?? "", connectable: a.feasible !== false, close: false, send_message: true }); }}>Survey approval</button></>}
            {a.status === "APPROVED" && can("payments", "add") && <button onClick={() => { setMode("pay"); setF({ amount: due, method: "MPESA", reference: "", payer: a.name }); }}>Record payment</button>}
            {["SUBMITTED", "SURVEY", "SURVEYED", "APPROVED"].includes(a.status) && can("customers", "edit") && <button className="secondary" onClick={() => { setMode("terms"); setF({ months: a.finance_months ?? "" }); }}>Payment terms</button>}
            {d.data.quote && <button className="secondary" onClick={() => openTab(`/cis/connections/${id}/proforma.pdf`)}>Quotation PDF</button>}
            {["SUBMITTED", "SURVEY", "SURVEYED", "APPROVED"].includes(a.status) && can("customers", "edit") && <button className="ghost" onClick={() => { const r = window.prompt("Why cancel?"); if (r) act(() => put(`/cis/connections/${id}/cancel`, { reason: r }), () => "Cancelled"); }}>Cancel</button>}
          </div>
          {mode === "assign" && <div className="card" style={{ margin: "10px 0 0" }}><b>Assign the site survey</b><div style={{ display: "flex", gap: 8, marginTop: 8, alignItems: "end" }}>
            <label className="f" style={{ flex: 1 }}>Plumber / surveyor<select value={f.surveyor} onChange={(e) => setF({ ...f, surveyor: e.target.value })}><option value="">Choose…</option>{(staff.data ?? []).map((u) => <option key={u.username} value={u.username}>{u.full_name} ({u.profile})</option>)}</select></label>
            <label className="check"><input type="checkbox" checked={f.send_message} onChange={(e) => setF({ ...f, send_message: e.target.checked })} /> <span className="req-text">Send message</span></label>
            <button disabled={!f.surveyor} onClick={() => act(() => put(`/cis/connections/${id}/survey-assign`, f), (r) => `Assigned to ${f.surveyor} — on their phone app${r.sms ? ", SMS sent" : f.send_message ? " (no phone number on their user, no SMS)" : ""}`)}>Assign</button></div></div>}
          {mode === "survey" && <div className="card" style={{ margin: "10px 0 0" }}>{!svData ? <Loading /> : <SurveyForm app={a} materials={svData.m} schemes={svData.s} outlets={svData.o} onSubmit={(b) => act(() => put(`/cis/connections/${id}/survey`, b), (r) => `Survey saved — total ${kes(r.quote.total)}`)} />}</div>}
          {mode === "decide" && <Approval a={a} d={d.data} f={f} setF={setF} ref_={ref} parts={myParts} onCancel={() => setMode(null)}
            onSave={() => {
              if (!f.note?.trim()) { notify({ tone: "warning", title: f.close ? "Write the reason for closing (it goes to the customer)" : "Write your remarks" }); return; }
              if (f.close) return act(() => post(`/cis/connections/${id}/reject`, { note: f.note, component: f.component }), () => "Ticket closed — SMS sent to the customer");
              if (!f.connectable) { notify({ tone: "warning", title: "Not connectable: use Return to survey, or tick Close the ticket" }); return; }
              const changes = { deposit_class: f.deposit_class || undefined, scheme: f.scheme, zone: f.zone, route: f.route, deposit: f.deposit, connection_fee: f.connection_fee, sewer_connection: f.sewer_connection, materials: f.materials, connectable: f.connectable };
              act(() => post(`/cis/connections/${id}/approve`, { note: f.note, changes, component: f.component }), (r) => r.status === "APPROVED" ? "Approved — SMS sent with the amount and the payment tag"
                : r.restarted ? `Changes saved (${r.changed.join(", ")}): approvals restart — ${lower(r.part)} level 1 of ${r.needed} done` : `${r.part === "SEWER" ? "Sewer" : "Water"} level ${r.level} of ${r.needed} approved`);
            }}
            onReturn={() => { if (!f.note?.trim()) { notify({ tone: "warning", title: "Write in Remarks what the surveyor must check again" }); return; }
              act(() => post(`/cis/connections/${id}/return`, { note: f.note, send_message: f.send_message }), () => "Returned to survey"); }} />}
          {mode === "pay" && <div className="card" style={{ margin: "10px 0 0" }}><b>Payment against {a.app_no}</b><div style={{ display: "flex", gap: 8, marginTop: 8, flexWrap: "wrap", alignItems: "end" }}>
            <label className="f">Amount<input type="number" value={f.amount} onChange={(e) => setF({ ...f, amount: e.target.value })} /></label>
            <label className="f">Method<select value={f.method} onChange={(e) => setF({ ...f, method: e.target.value })}>{["MPESA", "CASH", "BANK", "CHEQUE"].map((m) => <option key={m}>{m}</option>)}</select></label>
            <label className="f">Reference<input value={f.reference} onChange={(e) => setF({ ...f, reference: e.target.value.toUpperCase() })} /></label>
            <button onClick={() => act(() => post("/cis/payments", { ...f, application_id: id }), (r) => r.account_opened ? `Paid — account ${r.account_opened.acc_no} opened, ${r.account_opened.job_no} raised` : `Receipt ${r.receipt_no}`)}>Save receipt</button></div>
            <div className="small-note">M-Pesa paybill payments with the reference {a.app_no} are receipted automatically once M-Pesa is connected.</div></div>}
          {mode === "terms" && <div className="card" style={{ margin: "10px 0 0" }}><b>Materials payment terms</b><div style={{ display: "flex", gap: 8, marginTop: 8, alignItems: "end" }}>
            <label className="f">Months (empty = all at once)<input type="number" min={2} max={6} value={f.months} onChange={(e) => setF({ months: e.target.value })} /></label>
            <button onClick={() => act(() => put(`/cis/connections/${id}/terms`, { finance_months: f.months ? Number(f.months) : null }), () => "Terms saved")}>Save</button></div></div>}

          {d.data.quote && <div className="card" style={{ margin: "12px 0 0" }}><b>Quotation (proforma — not a sale until paid)</b>
            <table style={{ marginTop: 6 }}><tbody>{d.data.quote.lines.map((l: any, i: number) => <tr key={i}><td className="l">{l.description}</td><td>{n2(l.qty * l.rate)}</td></tr>)}
              <tr><td className="l"><b>Total</b></td><td><b>{n2(d.data.quote.total)}</b></td></tr>
              {d.data.quote.finance_months && <tr><td className="l">Pay now (materials {d.data.quote.finance_months} × {n0(d.data.quote.instalment)})</td><td><b>{n2(d.data.quote.upfront)}</b></td></tr>}
              <tr><td className="l">Paid</td><td>{n2(d.data.paid)}</td></tr></tbody></table>
            {d.data.quote.bom.length > 0 && <details style={{ marginTop: 6 }}><summary className="small-note">{d.data.quote.bom.length} materials</summary>
              <table><tbody>{d.data.quote.bom.map((b: any) => <tr key={b.code}><td className="l">{b.name}</td><td>{n2(b.qty)} {b.unit}</td><td>{n0(b.amount)}</td></tr>)}</tbody></table></details>}</div>}
          {a.survey && <div className="card" style={{ margin: "12px 0 0" }}><b>Survey findings</b>
            <div className="kv-grid">{Object.entries(a.survey).filter(([k]) => !["photos", "lat", "lon", "surveyed_by", "surveyed_at"].includes(k) && a.survey[k] !== "" && a.survey[k] != null).map(([k, v]: any) => <div key={k}><span>{lower(k)}</span><b>{String(v)}</b></div>)}</div>
            {(a.survey.photos ?? []).map((p: string) => <Photo key={p} src={p} label="site" />)}</div>}
        </div>
        <div>
          <MapBox lat={a.latitude} lon={a.longitude} height={200} />
          <h3 style={{ marginBottom: 4 }}>Documents</h3>
          <ul className="req-docs">{(d.data.required_docs ?? []).map((r: any) => <li key={r.code} className={d.data.missing_docs.includes(r.code) ? "miss" : "ok"}>{d.data.missing_docs.includes(r.code) ? "✗" : "✓"} {r.label}</li>)}</ul>
          <ul className="trail">{d.data.documents.map((x: any) => <li key={x.id}><a href={`/api/cis/documents/${x.id}`} target="_blank" rel="noreferrer">{opts.data?.document_kinds?.[x.kind] ?? x.kind}</a> · {x.filename} · {x.uploaded_by}</li>)}</ul>
          {opts.data && can("customers", "edit") && <><DocPicker kinds={opts.data.document_kinds} value={docs} onChange={setDocs} />
            {docs.length > 0 && <button className="small" onClick={() => act(() => post(`/cis/connections/${id}/documents`, { files: docs }).then((r) => { setDocs([]); return r; }), (r) => `${r.added} document(s) added`)}>Upload</button>}</>}
          <h3 style={{ marginBottom: 4 }}>Approvals {st && st.components.map((c: string) => <span key={c} className={`part-chip ${st.approvals_by_part[c] >= need ? "done" : ""}`}>{c === "WATER" ? "Water" : "Sewer"} {st.approvals_by_part[c]}/{need}</span>)}</h3>
          <ul className="trail">{d.data.approvals.map((x: any, i: number) => <li key={i} style={{ opacity: x.decision === "SUPERSEDED" ? 0.55 : 1 }}>{x.decision === "RETURNED" ? "Returned to survey" : <>{x.component ? (x.component === "SEWER" ? "Sewer" : "Water") + " · " : ""}level {x.level} · <b>{lower(x.decision)}</b></>} by {x.by_user} · {dateTime(x.at)}{x.note ? ` — ${x.note}` : ""}
              {x.changes && Object.keys(x.changes).length > 0 && <div className="small-note">changed: {Object.entries(x.changes).map(([k, v]: any) => `${lower(k)} ${typeof v.from === "number" ? n0(v.from) : v.from} → ${typeof v.to === "number" ? n0(v.to) : v.to}`).join("; ")}</div>}
              {x.decision === "SUPERSEDED" && <span className="small-note"> (no longer counts)</span>}</li>)}{!d.data.approvals.length && <li className="muted">none yet</li>}</ul>
          {d.data.payments.length > 0 && <><h3 style={{ marginBottom: 4 }}>Payments</h3><ul className="trail">{d.data.payments.map((p: any) => <li key={p.receipt_no}>{p.receipt_no} · {kes(p.amount)} {p.method} {p.reference ?? ""}</li>)}</ul></>}
          <h3 style={{ marginBottom: 4 }}>Trail</h3>
          <ul className="trail">{d.data.trail.map((t: any) => <li key={t.id}><b>{lower(t.action)}</b> by {t.by_user} · {dateTime(t.at)}</li>)}</ul>
        </div>
      </div>}
    </Modal>
  );
}

/** Survey approval form: what the surveyor found, the approver's corrections and remarks, connectable or not. */
function Approval({ a, d, f, setF, ref_, parts, onSave, onReturn, onCancel }: { a: any; d: any; f: any; setF: (v: any) => void; ref_: any; parts: { component: string; level: number }[]; onSave: () => void; onReturn: () => void; onCancel: () => void }) {
  const lvl = parts.find((p) => p.component === f.component)?.level ?? 1;
  const std = d.charges?.standard ?? {};
  const routes: any[] = (ref_?.routes ?? []).filter((r: any) => r.active);
  const zones: any[] = (ref_?.zones ?? []).filter((z: any) => z.scheme !== "UNMAPPED" && (!f.scheme || z.scheme === f.scheme));
  const ro = (l: string, v: any) => <label className="f ro">{l}<input value={v ?? ""} readOnly /></label>;
  const money = (k: string, l: string) => d.charges?.[k] == null ? null : <label className="f">{l}{Number(f[k]) !== Number(std[k]) && <span className="small-note"> (standard {n0(std[k])})</span>}
    <input type="number" min={0} value={f[k]} onChange={(e) => setF({ ...f, [k]: e.target.value })} /></label>;
  const s = a.survey ?? {};
  return (
    <div className="card" style={{ margin: "10px 0 0" }}>
      <div style={{ display: "flex", gap: 10, alignItems: "center", flexWrap: "wrap" }}><b>Survey approval — {f.component === "SEWER" ? "sewer" : "water"} part, level {lvl} of {d.approvals_needed}</b>
        {parts.length > 1 && <div className="seg">{parts.map((p) => <button key={p.component} type="button" className={f.component === p.component ? "on" : ""} onClick={() => setF({ ...f, component: p.component })}>{p.component === "SEWER" ? "Sewer" : "Water"} · L{p.level}</button>)}</div>}</div>
      {f.component === "SEWER" && <div className="small-note" style={{ marginTop: 4 }}>Check the technical drawing (Documents) against the survey: manhole distance {a.survey?.sewer_manhole_distance_m ?? "–"} m, invert depth {a.survey?.sewer_invert_depth_m ?? "–"} m{a.sewer_basis ? `; billed on ${SEWER_BASIS[a.sewer_basis]?.toLowerCase()}` : ""}.</div>}
      <div className="appr-form" style={{ marginTop: 8 }}>
        {ro("Name", a.name)}{ro("Primary mobile", a.phone)}
        {ro("Latitude", a.latitude)}{ro("Longitude", a.longitude)}
        {ro("National ID", a.id_no)}{ro("KRA PIN", a.kra_pin)}
        {ro("Plot / land no", a.plot_no)}{ro("Customer type", a.category)}
        <label className="f">Scheme<select value={f.scheme} onChange={(e) => setF({ ...f, scheme: e.target.value, zone: "", route: "" })}>{(ref_?.schemes ?? []).filter((x: string) => x !== "UNMAPPED").map((x: string) => <option key={x}>{x}</option>)}</select></label>
        <label className="f">Zone<select value={f.zone} onChange={(e) => setF({ ...f, zone: e.target.value, route: "" })}><option value="">–</option>{zones.map((z) => <option key={z.zone}>{z.zone}</option>)}</select></label>
        <label className="f">Route<select value={f.route} onChange={(e) => setF({ ...f, route: e.target.value })}><option value="">–</option>{routes.filter((r) => r.zone === f.zone).map((r) => <option key={r.id} value={r.route}>{r.zone}-{r.route}</option>)}</select></label>
        {ro("Meter / outlet size", a.pipe_size ? `${a.pipe_size}"` : "")}
        {(d.deposit_options ?? []).length > 1 && <label className="f" style={{ gridColumn: "1 / -1" }}>Deposit class (tariff)<select value={f.deposit_class ?? a.deposit_class ?? ""} onChange={(e) => { const o = d.deposit_options.find((x: any) => x.code === e.target.value); setF({ ...f, deposit_class: e.target.value, deposit: o ? o.amount : f.deposit }); }}>
          <option value="">–</option>{d.deposit_options.map((o: any) => <option key={o.code} value={o.code}>{o.name} — KES {n0(o.amount)}</option>)}</select></label>}
        {money("deposit", "Deposit")}{money("connection_fee", "Connection fee")}
        {money("sewer_connection", "Sewer connection fee")}{money("materials", "Fittings fee (materials)")}
        <label className="f ro" style={{ gridColumn: "1 / -1" }}>Enquiry reason<textarea rows={2} readOnly value={[a.opening_reason, a.reason].filter(Boolean).join(" — ")} /></label>
        <label className="f ro" style={{ gridColumn: "1 / -1" }}>Surveyor's remarks ({a.survey_by ?? "–"}: {a.feasible === false ? "NOT feasible" : "feasible"}, {n0(a.distance_m)} m from the main{s.pressure_ok === false ? ", low pressure" : ""})<textarea rows={2} readOnly value={a.survey_note ?? ""} /></label>
        <label className="f" style={{ gridColumn: "1 / -1" }}><span>Your remarks <span className="req">*</span></span><textarea rows={3} value={f.note} onChange={(e) => setF({ ...f, note: e.target.value })} placeholder="Required. If closing the ticket, this is the reason the customer receives by SMS." /></label>
        <div style={{ display: "flex", gap: 18, alignItems: "center" }}><span>Is connectable? <span className="req">*</span></span>
          <label className="check"><input type="checkbox" checked={f.connectable} onChange={() => setF({ ...f, connectable: true })} /> YES</label>
          <label className="check"><input type="checkbox" checked={!f.connectable} onChange={() => setF({ ...f, connectable: false })} /> NO</label></div>
        <label className="check"><input type="checkbox" checked={f.close} onChange={(e) => setF({ ...f, close: e.target.checked })} /> <span className="req-text">Close the ticket (reject — the customer gets an SMS)</span></label>
      </div>
      <p className="small-note">Changing the route or a fee re-prices the quotation. If an earlier level already approved, approvals start again so every approver sees the same figures.
        Return to survey sends it back to {a.surveyor ?? a.survey_by ?? "the surveyor"} with your remarks <label className="check" style={{ display: "inline-flex" }}><input type="checkbox" checked={f.send_message} onChange={(e) => setF({ ...f, send_message: e.target.checked })} /> by SMS</label>.</p>
      <div style={{ display: "flex", gap: 8, justifyContent: "flex-end" }}>
        <button className="ghost" onClick={onCancel}>Cancel</button>
        <button className="secondary" onClick={onReturn}>Return to survey</button>
        <button onClick={onSave}>{f.close ? "Close the ticket" : "Save (approve)"}</button>
      </div>
    </div>
  );
}

export function ConnectionSettings() {
  const notify = useNotify();
  const { can } = useAuth();
  const d = useApi<any>("/cis/connections/settings");
  const tariff = useApi<any>("/cis/charges");
  const mats = useApi<any[]>("/cis/meters/materials");
  const [f, setF] = useState<any>(null);
  useEffect(() => { if (d.data) setF(JSON.parse(JSON.stringify(d.data))); }, [d.data]);
  if (!f) return <Loading />;
  const save = async () => {
    try { await put("/cis/settings/connections", { fees: { free_metres: f.fees.free_metres, per_metre: f.fees.per_metre }, finance_max_months: f.finance_max_months,
        require_ownership_doc: f.require_ownership_doc, opening_reasons: f.opening_reasons, survey_types: f.survey_types, docs_at_registration: f.docs_at_registration,
        archive_days: f.archive_days, reason_purpose: f.reason_purpose });
      notify({ tone: "success", title: "Saved" }); d.reload(); }
    catch (e: any) { notify({ tone: "error", title: "Not saved", text: e.message }); }
  };
  const ed = can("config", "edit");
  const ch: any[] = tariff.data?.charges ?? [];
  const group = (title: string, rows: any[]) => rows.length > 0 && <><tr className="grp"><td className="l" colSpan={2}><b>{title}</b></td></tr>
    {rows.map((c) => <tr key={c.code}><td className="l">{c.name.replace(/^[^—]+— /, "")}<div className="small-note">{c.applies}</div></td><td className="nowrap"><b>{n0(c.amount)}</b></td></tr>)}</>;
  return (
    <div className="grid" style={{ gridTemplateColumns: "minmax(0,1fr) minmax(0,1fr)", gap: 14 }}>
      <div>
        <div className="card" style={{ padding: 0 }}>
          <div className="drill-bar"><b>Connection fees (from the tariff)</b><span className="spacer" />{can("config", "view") && <Link to="/settings?tab=charges">Change in Settings → Tariff charges</Link>}</div>
          {!tariff.data ? <Loading /> : <div className="tbl-wrap" style={{ maxHeight: 420 }}><table className="kv-wrap"><tbody>
            {group("New water connection — by outlet size (from the survey)", ch.filter((c) => c.group === "CONNECTION"))}
            {group("Sewer connection — by category", ch.filter((c) => c.bill_type === "SEWER_CONNECTION"))}
            {group("Deposit — by deposit class (chosen at registration, changeable at approval)", ch.filter((c) => c.group === "DEPOSIT"))}
          </tbody></table></div>}
          <div className="small-note" style={{ padding: "8px 14px" }}>{tariff.data?.tariff?.name} · {tariff.data?.tariff?.reference}. Quotations price from this tariff only; an approver can still change a fee on one application (with remarks).</div>
        </div>
        <div className="card"><h2 style={{ marginTop: 0 }}>Pipe when no bill of materials is recorded</h2><table><tbody>
          <tr><td className="l">Pipe included in the connection fee (m)</td><td><input type="number" disabled={!ed} value={f.fees.free_metres} onChange={(e) => setF({ ...f, fees: { ...f.fees, free_metres: Number(e.target.value) } })} style={{ width: 90 }} /></td></tr>
          <tr><td className="l">Per extra metre (KES)</td><td><input type="number" disabled={!ed} value={f.fees.per_metre} onChange={(e) => setF({ ...f, fees: { ...f.fees, per_metre: Number(e.target.value) } })} style={{ width: 90 }} /></td></tr>
        </tbody></table><div className="small-note">Used only when the surveyor records no materials; otherwise the materials are priced from the catalogue.</div></div>
        <div className="card"><h2 style={{ marginTop: 0 }}>Survey types and survey fees</h2>
        <table><thead><tr><th className="l">Code</th><th className="l">Name</th><th>Fee (KES)</th><th></th></tr></thead><tbody>
          {f.survey_types.map((t: any, i: number) => <tr key={i}>
            <td className="l"><input disabled={!ed} value={t.code} onChange={(e) => setF({ ...f, survey_types: f.survey_types.map((x: any, j: number) => j === i ? { ...x, code: e.target.value.toUpperCase() } : x) })} style={{ width: 120 }} /></td>
            <td className="l"><input disabled={!ed} value={t.label} onChange={(e) => setF({ ...f, survey_types: f.survey_types.map((x: any, j: number) => j === i ? { ...x, label: e.target.value } : x) })} /></td>
            <td><input type="number" min={0} disabled={!ed} value={t.fee} onChange={(e) => setF({ ...f, survey_types: f.survey_types.map((x: any, j: number) => j === i ? { ...x, fee: Number(e.target.value) } : x) })} style={{ width: 90 }} /></td>
            <td>{ed && <button className="ghost small" onClick={() => setF({ ...f, survey_types: f.survey_types.filter((_: any, j: number) => j !== i) })}>×</button>}</td></tr>)}
          {ed && <tr><td className="l" colSpan={4}><button className="ghost small" onClick={() => setF({ ...f, survey_types: [...f.survey_types, { code: "", label: "", fee: 0 }] })}>+ add survey type</button></td></tr>}
        </tbody></table>
        <div className="small-note">The fee fills in on the registration form (it can be changed there) and is added to the quotation.</div></div>
      </div>
      <div>
        <div className="card"><h2 style={{ marginTop: 0 }}>Account opening reasons</h2>
          <table><tbody>{f.opening_reasons.map((r: string, i: number) => <tr key={i}>
            <td className="l"><input disabled={!ed} value={r} onChange={(e) => { const old = f.opening_reasons[i]; const rp = { ...(f.reason_purpose ?? {}) }; if (old in rp) { rp[e.target.value] = rp[old]; delete rp[old]; }
              setF({ ...f, opening_reasons: f.opening_reasons.map((x: string, j: number) => j === i ? e.target.value : x), reason_purpose: rp }); }} style={{ width: "100%" }} /></td>
            <td><select disabled={!ed} value={f.reason_purpose?.[r] ?? "NEW"} onChange={(e) => setF({ ...f, reason_purpose: { ...(f.reason_purpose ?? {}), [r]: e.target.value } })}>
              {Object.entries(f.purposes ?? {}).map(([k, v]: any) => <option key={k} value={k}>{v}</option>)}</select></td>
            <td>{ed && <button className="ghost small" onClick={() => setF({ ...f, opening_reasons: f.opening_reasons.filter((_: string, j: number) => j !== i) })}>×</button>}</td></tr>)}
            {ed && <tr><td className="l" colSpan={3}><button className="ghost small" onClick={() => setF({ ...f, opening_reasons: [...f.opening_reasons, ""] })}>+ add reason</button></td></tr>}</tbody></table>
          <div className="small-note">What each reason does: additional connection, change of ownership and re-opening ask for the existing account number and fill the form from it.</div></div>
        <div className="card"><h2 style={{ marginTop: 0 }}>Documents and terms</h2><table className="kv-wrap"><tbody>
          <tr><td className="l">Proof of ownership required (title deed, sale agreement or allotment letter)</td><td><input type="checkbox" disabled={!ed} checked={f.require_ownership_doc} onChange={(e) => setF({ ...f, require_ownership_doc: e.target.checked })} /></td></tr>
          <tr><td className="l">Required documents must be attached at registration (counter too)</td><td><input type="checkbox" disabled={!ed} checked={f.docs_at_registration} onChange={(e) => setF({ ...f, docs_at_registration: e.target.checked })} /></td></tr>
          <tr><td className="l">Longest materials instalment plan (months)</td><td><input type="number" min={2} max={24} disabled={!ed} value={f.finance_max_months} onChange={(e) => setF({ ...f, finance_max_months: Number(e.target.value) })} style={{ width: 70 }} /></td></tr>
          <tr><td className="l">Keep a previous owner's personal data and documents for (days), then delete</td><td><input type="number" min={30} max={365} disabled={!ed} value={f.archive_days ?? 90} onChange={(e) => setF({ ...f, archive_days: Number(e.target.value) })} style={{ width: 70 }} /></td></tr>
          <tr><td className="l">Approvals: water and sewer parts, each</td><td><b>{f.approvals}</b> level{f.approvals > 1 ? "s" : ""}{can("config", "view") && <div className="small-note"><Link to="/settings?tab=approvals">Approval levels</Link></div>}</td></tr>
        </tbody></table>{ed && <button onClick={save} style={{ marginTop: 10 }}>Save</button>}</div>
        <ArchiveCard />
        <div className="card" style={{ padding: 0 }}><div className="drill-bar"><b>Materials catalogue</b><span className="spacer" /><Link to="/cis/meters">Prices and stock in Meter management → Store</Link></div>
          <div className="tbl-wrap" style={{ maxHeight: 300 }}><table><tbody>{(mats.data ?? []).map((m) => <tr key={m.code}><td className="l">{m.name}</td><td>{n0(m.unit_price)} / {m.unit}</td><td className="small-note">{n0(m.stock_qty)} in stock</td></tr>)}</tbody></table></div></div>
      </div>
    </div>
  );
}

/** Previous owners' data kept after a change of ownership, and when it is deleted (Data Protection Act). */
function ArchiveCard() {
  const notify = useNotify();
  const { can } = useAuth();
  const d = useApi<any>("/cis/data-archive");
  if (!d.data) return null;
  return (
    <div className="card" style={{ padding: 0 }}><div className="drill-bar"><b>Previous owners' data</b><span className="small-note">kept {d.data.retention_days} days, then deleted</span><span className="spacer" />
      {can("admin", "add") && <button className="small ghost" onClick={() => post("/cis/data-archive/purge", {}).then((r) => { notify({ tone: "success", title: `${r.purged} archive(s) deleted` }); d.reload(); })}>Delete what is due now</button>}</div>
      <div className="tbl-wrap" style={{ maxHeight: 240 }}><table><thead><tr><th className="l">Archive</th><th className="l">Account</th><th className="l">Previous owner</th><th>Docs</th><th className="l">Delete on</th></tr></thead>
        <tbody>{d.data.rows.map((r: any) => <tr key={r.id}><td className="l mono">{r.arc_no}<div className="small-note">{r.source_ref}</div></td><td className="l mono">{r.acc_no}</td>
          <td className="l">{r.purged_at ? <span className="muted">deleted {dateTime(r.purged_at)}</span> : r.name}</td><td>{r.documents}</td><td className="l">{r.purge_after}</td></tr>)}
          {!d.data.rows.length && <tr><td colSpan={5} className="muted">Nothing archived.</td></tr>}</tbody></table></div></div>
  );
}

/** Deposit class from the tariff in force: only the classes allowed for the customer type are offered; one class is chosen
 *  for you; where the tariff splits by premises and expected monthly use, pick the premises and the band follows the use. */
export function DepositPick({ opts, tariffRef, f, setF }: { opts: any[]; tariffRef?: string; f: any; setF: (fn: (x: any) => any) => void }) {
  const types = [...new Set(opts.map((o) => o.customer_class ?? o.name))];
  const band = (o: any): [number, number] => { const u = /under (\d+)/i.exec(o.name), v = /over (\d+)/i.exec(o.name), b = /(\d+) to (\d+)/i.exec(o.name);
    return b ? [+b[1], +b[2]] : u ? [0, +u[1]] : v ? [+v[1], Infinity] : [0, Infinity]; };
  const type = f.__depType || (opts.find((o) => o.code === f.deposit_class)?.customer_class ?? (types.length === 1 ? types[0] : ""));
  const inType = opts.filter((o) => (o.customer_class ?? o.name) === type);
  useEffect(() => {
    let pick = "";
    if (opts.length === 1) pick = opts[0].code;
    else if (inType.length === 1) pick = inType[0].code;
    else if (inType.length > 1) { const m = Number(f.expected_m3); pick = (f.expected_m3 !== "" && isFinite(m) ? inType.find((o) => { const [a, b] = band(o); return m >= a && m <= b; }) : null)?.code ?? ""; }
    if (pick && pick !== f.deposit_class) setF((x: any) => ({ ...x, deposit_class: pick }));
  }, [opts.map((o) => o.code).join(), type, f.expected_m3]);
  if (!opts.length) return <div className="f small-note" style={{ alignSelf: "end" }}>The tariff{tariffRef ? ` (${tariffRef})` : ""} has no deposit for this customer type.</div>;
  const chosen = opts.find((o) => o.code === f.deposit_class);
  return (
    <>
      {types.length > 1 ? <label className="f"><span>Premises type (tariff {tariffRef ?? ""})</span><select value={type} onChange={(e) => setF((x: any) => ({ ...x, __depType: e.target.value, deposit_class: "" }))}>
        <option value="">Choose…</option>{types.map((t) => <option key={t}>{t}</option>)}</select></label>
        : <div className="f"><span>Deposit class (tariff {tariffRef ?? ""})</span><div className="dep-auto">{chosen ? <><b>{chosen.name}</b> — KES {n0(chosen.amount)}</> : "–"}<span className="badge ok">from the tariff</span></div></div>}
      {inType.length > 1 && <label className="f"><span>Expected monthly use (m³)</span><input type="number" min={0} value={f.expected_m3 ?? ""} onChange={(e) => setF((x: any) => ({ ...x, expected_m3: e.target.value }))} placeholder="sets the band" /></label>}
      {types.length > 1 && <label className="f" style={{ gridColumn: "1 / -1" }}><span>Deposit class</span><select value={f.deposit_class ?? ""} onChange={(e) => setF((x: any) => ({ ...x, deposit_class: e.target.value }))}>
        <option value="">{type ? "Choose the band…" : "Choose the premises type first…"}</option>{(type ? inType : opts).map((c) => <option key={c.code} value={c.code}>{c.name} — KES {n0(c.amount)}</option>)}</select></label>}
    </>
  );
}
