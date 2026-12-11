/* v4.26: assets on the staff app. Scan a QR label (camera) or type the tag: the asset's cost, age, book value, where it should
   be and its last maintenance. During a verification count, record it as seen with the GPS position, a photo and its condition —
   saved on the phone when there is no network. */
import { useEffect, useRef, useState } from "react";
import { get } from "../api";
import { n0 } from "../format";
import { PhotoInput, position } from "./common";

declare const BarcodeDetector: any;

export function Scanner({ onCode, onClose, formats = ["qr_code"] }: { onCode: (s: string) => void; onClose: () => void; formats?: string[] }) {
  const video = useRef<HTMLVideoElement>(null);
  const [err, setErr] = useState("");
  useEffect(() => {
    let stream: MediaStream | null = null, stop = false;
    (async () => {
      try {
        if (typeof BarcodeDetector === "undefined") throw new Error("This phone's browser cannot read QR codes here: type the tag instead");
        const ok = await BarcodeDetector.getSupportedFormats?.().catch(() => null);
        const det = new BarcodeDetector({ formats: ok ? formats.filter((f) => ok.includes(f)) : formats });
        stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment" } });
        if (!video.current) return;
        video.current.srcObject = stream;
        await video.current.play();
        while (!stop) {
          const codes = await det.detect(video.current).catch(() => []);
          if (codes.length) { onCode(codes[0].rawValue); return; }
          await new Promise((r) => setTimeout(r, 250));
        }
      } catch (e: any) { setErr(e.message || "No camera"); }
    })();
    return () => { stop = true; stream?.getTracks().forEach((t) => t.stop()); };
  }, []);
  return <div>
    {err ? <div className="callout warn">{err}</div> : <video ref={video} playsInline muted style={{ width: "100%", borderRadius: 12, background: "#000" }} />}
    <button className="secondary" style={{ width: "100%", marginTop: 8 }} onClick={onClose}>Close the camera</button>
  </div>;
}

export function tagOf(s: string) {
  const t = s.trim();
  if (t.includes("asset=")) return t.split("asset=")[1].split("&")[0];
  return t.replace(/^FA:/i, "");
}

export default function FieldAssets({ send, initial }: { send: (u: string, b: any, l: string) => Promise<any>; initial?: string | null }) {
  const [tag, setTag] = useState(initial ?? "");
  const [cam, setCam] = useState(false);
  const [card, setCard] = useState<any>(null);
  const [err, setErr] = useState("");
  const [counts, setCounts] = useState<any[]>([]);
  const look = async (t: string, retry = 2): Promise<void> => {
    setErr(""); setCard(null);
    try { setCard(await get(`/fixed-assets/scan/${encodeURIComponent(tagOf(t))}`)); }
    catch (e: any) {                                     // opened straight from a label: the phone may still be registering
      if (retry && (e.status === 428 || e.status === 403)) { await new Promise((r) => setTimeout(r, 1200)); return look(t, retry - 1); }
      setErr(e.message);
    }
  };
  useEffect(() => { if (initial) look(initial); get<any[]>("/fixed-assets/counts?status=OPEN").then(setCounts).catch(() => {}); }, []);
  return <>
    {cam ? <Scanner onCode={(c) => { setCam(false); setTag(tagOf(c)); look(c); }} onClose={() => setCam(false)} /> : <>
      <button className="big" style={{ width: "100%" }} onClick={() => setCam(true)}>Scan a QR label</button>
      <div style={{ display: "flex", gap: 8, marginTop: 8 }}><input value={tag} onChange={(e) => setTag(e.target.value.toUpperCase())} placeholder="or type the tag: FA-000123" style={{ flex: 1 }} />
        <button className="secondary" disabled={!tag} onClick={() => look(tag)}>Look up</button></div></>}
    {err && <div className="err">{err}</div>}
    {card && <AssetCard c={card} counts={counts} send={send} />}
  </>;
}

function AssetCard({ c, counts, send }: { c: any; counts: any[]; send: (u: string, b: any, l: string) => Promise<any> }) {
  const a = c.asset;
  const open = c.counts?.length ? c.counts : counts;
  return <div className="card" style={{ marginTop: 12 }}>
    <div className="small-note mono">{a.asset_no}</div><h2 style={{ margin: "2px 0" }}>{a.name}</h2>
    <div className="small-note">{a.class_name}{a.serial_no ? ` · ${a.serial_no}` : ""}{a.make_model ? ` · ${a.make_model}` : ""}</div>
    {a.status !== "ACTIVE" && <div className="callout warn">This asset is {a.status.toLowerCase().replace("_", " ")} in the register: tell the asset office.</div>}
    <div className="grid g2" style={{ margin: "10px 0", gap: 8 }}>
      <div className="stat"><div className="small-note">Cost</div><b>KES {n0(c.cost)}</b></div>
      <div className="stat"><div className="small-note">Book value</div><b>KES {n0(c.book_value)}</b></div>
      <div className="stat"><div className="small-note">Age</div><b>{c.age || "—"}</b><div className="small-note">in use from {a.in_service_on}</div></div>
      <div className="stat"><div className="small-note">Depreciated</div><b>KES {n0(c.accumulated)}</b>{c.life_left_months != null && <div className="small-note">{Math.floor(c.life_left_months / 12)} y {c.life_left_months % 12} m of life left</div>}</div>
    </div>
    <div className="small-note">Should be at <b>{a.location_name ?? "—"}</b>{a.custodian ? ` · with ${a.custodian}` : ""}{a.condition ? ` · last condition ${a.condition.toLowerCase()}` : ""}{a.last_seen_at ? ` · seen ${a.last_seen_at.slice(0, 10)}` : " · never verified"}</div>
    {a.parent_no && <div className="small-note">Part of {a.parent_no} {a.parent_name}</div>}
    {c.maintenance.length > 0 && <><h3>Maintenance</h3><ul className="field-list">{c.maintenance.map((m: any) => <li key={m.id}><div><b>{m.done_on}</b> · {m.kind.toLowerCase()}<div>{m.description}</div><div className="small-note">KES {n0(m.cost)} {m.ref ?? ""}</div></div></li>)}</ul></>}
    {a.status === "ACTIVE" && open.length > 0 && <Verify a={a} counts={open} send={send} />}
  </div>;
}

function Verify({ a, counts, send }: { a: any; counts: any[]; send: (u: string, b: any, l: string) => Promise<any> }) {
  const [cid, setCid] = useState<number>(counts[0]?.id);
  const [photo, setPhoto] = useState<string | null>(null);
  const [cond, setCond] = useState("GOOD");
  const [note, setNote] = useState("");
  const [gps, setGps] = useState<GeolocationPosition | null>(null);
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => { position().then(setGps); }, []);
  const save = async () => {
    setBusy(true); setMsg("");
    try {
      const r = await send(`/fixed-assets/counts/${cid}/scan`, { tag: a.asset_no, latitude: gps!.coords.latitude, longitude: gps!.coords.longitude, gps_accuracy: gps!.coords.accuracy,
        photo, condition: cond, note }, `${a.asset_no} seen`);
      setMsg(r.queued ? "Saved on the phone: it will be sent when you are back online." : `Recorded.${r.far ? ` ${n0(r.distance_m)} m from where the register has it: the office will check.` : ""}${r.expected === false ? " It was not expected in this count." : ""}${r.positioned ? " Its position is now recorded." : ""}`);
    } catch (e: any) { setMsg(e.message); }
    setBusy(false);
  };
  return <div style={{ marginTop: 12 }}><h3>Verify it</h3>
    <label className="f">Count<select value={cid} onChange={(e) => setCid(Number(e.target.value))}>{counts.map((c: any) => <option key={c.id} value={c.id}>{c.count_no} {c.name}</option>)}</select></label>
    <label className="f">Condition<select value={cond} onChange={(e) => setCond(e.target.value)}>{["GOOD", "FAIR", "POOR", "UNSERVICEABLE"].map((k) => <option key={k}>{k}</option>)}</select></label>
    <PhotoInput label="Photo — the asset with its label" value={photo} onChange={setPhoto} />
    <label className="f">Note<input value={note} onChange={(e) => setNote(e.target.value)} /></label>
    <div className="small-note" style={{ margin: "6px 0" }}>{gps ? `GPS ±${Math.round(gps.coords.accuracy)} m — stand at the asset` : "Getting GPS position…"} <button className="ghost small" onClick={() => position().then(setGps)}>Retry</button></div>
    {msg && <div className="callout info">{msg}</div>}
    <button className="big" disabled={busy || !photo || !gps || !cid} onClick={save}>Record as seen</button>
  </div>;
}
