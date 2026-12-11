"""KRA eTIMS (v4.21).

  item map     every item the system sells (bill types, connection fees, sundries) is mapped to a KRA item code, class and tax
               type; the mapping is proposed by one person and approved by another (the tax adviser) before anything is signed
               with it. A refundable deposit is EXCLUDED (not a supply).
  sources      the selling modules register a feed of their documents (the customer system: invoices, debit / credit notes,
               cancellations). From the go-live date set under Integrations, each new document becomes an eTIMS document:
               QUEUED (to sign), HELD (an item not mapped and approved, or a credit note whose original is not signed yet),
               EXCLUDED (nothing in it is a supply). Earlier documents are never sent.
  signing      through the hub's outbox: VSCU for bill runs, OSCU for counter invoices, each the other's fallback; an outage
               queues and drains in order; a refusal is shown with KRA's reason. A credit note always carries its original
               invoice's KRA number. Our invoice numbers at KRA (invcNo) are one sequence, given once and kept on retries.
  never unsigned   bills are not sent to customers until signed (billing.dispatch holds them); the bill shows the control
               unit, receipt number and QR; anything unsigned after an hour raises an alert.
  purchases    the invoices suppliers signed to us, fetched from KRA for payables to check supplier invoices against.
  reconciliation   our signed sales against the eTIMS sales schedule downloaded from iTax, every month.
  certification   KRA's test script run against the sandbox (or the simulator), with the evidence kept as a document.
"""
from __future__ import annotations

import io
import json
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Callable

from fastapi import HTTPException

from .. import db
from ..approvals import service as approvals
from ..hub import core as hub
from ..hub.core import Connector, Rejected, Unavailable
from . import client

APPROVAL = "etims_item"


def _q(v) -> Decimal:
    return Decimal(str(v or 0)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


# ------------------------------------------------------------------------------------------------ connectors
_SETTINGS = {"tin": "Our KRA PIN", "bhf_id": "Branch id (00 = head office)", "dvc_srl_no": "Device serial number (from KRA)",
             "base_url": "Address (blank = KRA's sandbox / production by mode)", "start_date": "Go-live: sign documents dated from (YYYY-MM-DD)",
             "hold_unsigned_bills": "Do not send bills until signed (true / false)", "simulate_down": "Simulator only: pretend to be down",
             "timeout": "Seconds to wait for an answer"}
_DEFAULTS = {"bhf_id": "00", "hold_unsigned_bills": True, "simulate_down": False, "timeout": 30}


def _send(c: Connector, s: dict, payload: dict, op: str):
    return client.request(c.key, s, payload["endpoint"], payload.get("body") or {})


hub.register(Connector("etims_vscu", "KRA eTIMS — VSCU (bill runs)", "TAX", "etims", secrets=("ETIMS_CMC_KEY_VSCU",), settings=_SETTINGS,
                       defaults=_DEFAULTS, send=_send, test=lambda c, ctx: init_device(c.key, ctx["user"]["username"]),
                       note="The virtual sales control unit installed on our server: signs bill runs in bulk."))
hub.register(Connector("etims_oscu", "KRA eTIMS — OSCU (counter invoices, fallback)", "TAX", "etims", secrets=("ETIMS_CMC_KEY_OSCU",), settings=_SETTINGS,
                       defaults=_DEFAULTS, send=_send, test=lambda c, ctx: init_device(c.key, ctx["user"]["username"]),
                       note="KRA's online unit: counter invoices, and bill runs when the VSCU is down."))


def settings() -> dict:
    """The eTIMS settings in force: the first switched-on eTIMS connector's (the VSCU's when both are on)."""
    for k in ("etims_vscu", "etims_oscu"):
        st = hub.state(k)
        if st["enabled"]:
            return {**st["settings"], "_connector": k, "_mode": st["mode"]}
    return {**hub.state("etims_vscu")["settings"], "_connector": None, "_mode": "OFF"}


def enabled() -> bool:
    return settings()["_connector"] is not None


def start_date() -> date | None:
    v = settings().get("start_date")
    try:
        return date.fromisoformat(str(v)[:10]) if v else None
    except ValueError:
        return None


def call(endpoint: str, body: dict, prefer: str | None = None) -> tuple[str, dict]:
    return hub.dispatch("etims", endpoint, {"endpoint": endpoint, "body": body}, prefer=prefer)


# ------------------------------------------------------------------------------------------------ tax rates (dated)
def rate(tax_ty_cd: str, on: date | None = None) -> Decimal:
    r = db.fetch_one("SELECT rate FROM etims_tax_rates WHERE tax_ty_cd=%s AND valid_from <= %s ORDER BY valid_from DESC LIMIT 1",
                     (tax_ty_cd, on or date.today()))
    return Decimal(str(r["rate"])) if r else Decimal("0")


# ------------------------------------------------------------------------------------------------ the item map
def items() -> list[dict]:
    return db.fetch_all("SELECT * FROM etims_items ORDER BY status, item_key")


def _item_code(cls_cd: str | None) -> str:
    """KRA item code: country (KE) + type (3 = service) + packing unit (NT) + quantity unit (U) + a 7-digit number."""
    n = db.fetch_one("SELECT count(*) + 1 n FROM etims_items WHERE item_cd IS NOT NULL")["n"]
    return f"KE3NTU{n:07d}"


def propose_item(key: str, body: dict, by: str) -> dict:
    by = approvals._user(by)
    cur = db.fetch_one("SELECT * FROM etims_items WHERE item_key=%s", (key,))
    f = {k: body.get(k, (cur or {}).get(k)) for k in ("description", "treatment", "item_cd", "item_cls_cd", "tax_ty_cd", "pkg_unit_cd", "qty_unit_cd", "note")}
    if not (f["description"] or "").strip():
        raise HTTPException(400, "Describe the item")
    f["treatment"] = (f["treatment"] or "SUPPLY").upper()
    if f["treatment"] == "SUPPLY":
        if f["tax_ty_cd"] not in ("A", "B", "C", "D", "E"):
            raise HTTPException(400, "Choose the tax type: A exempt, B 16%, C zero-rated, D non-VAT, E 8%")
        if not (f["item_cls_cd"] or "").strip():
            raise HTTPException(400, "Give KRA's item classification code (from the item class list)")
    db.execute("""INSERT INTO etims_items (item_key, description, treatment, item_cd, item_cls_cd, tax_ty_cd, pkg_unit_cd, qty_unit_cd, note, status, proposed_by, proposed_at)
                  VALUES (%s,%s,%s,%s,%s,%s,coalesce(%s,'NT'),coalesce(%s,'U'),%s,'DRAFT',%s,now())
                  ON CONFLICT (item_key) DO UPDATE SET description=EXCLUDED.description, treatment=EXCLUDED.treatment, item_cd=EXCLUDED.item_cd,
                     item_cls_cd=EXCLUDED.item_cls_cd, tax_ty_cd=EXCLUDED.tax_ty_cd, pkg_unit_cd=EXCLUDED.pkg_unit_cd, qty_unit_cd=EXCLUDED.qty_unit_cd,
                     note=EXCLUDED.note, status='DRAFT', proposed_by=EXCLUDED.proposed_by, proposed_at=now(), approved_by=NULL, approved_at=NULL, registered=FALSE""",
               (key, f["description"].strip(), f["treatment"], f["item_cd"], f["item_cls_cd"], f["tax_ty_cd"] if f["treatment"] == "SUPPLY" else None,
                f["pkg_unit_cd"], f["qty_unit_cd"], f["note"], by))
    approvals.reset(APPROVAL, key, by, "the mapping changed")
    approvals.log(APPROVAL, key, "PROPOSED", by, {k: f[k] for k in ("treatment", "item_cls_cd", "tax_ty_cd")})
    return db.fetch_one("SELECT * FROM etims_items WHERE item_key=%s", (key,))


def approve_item(key: str, by: str, note: str | None = None) -> dict:
    it = db.fetch_one("SELECT * FROM etims_items WHERE item_key=%s", (key,))
    if not it:
        raise HTTPException(404, "Unknown item")
    if it["status"] == "APPROVED":
        raise HTTPException(400, "Already approved")

    def go():
        code = it["item_cd"] or (_item_code(it["item_cls_cd"]) if it["treatment"] == "SUPPLY" else None)
        db.execute("UPDATE etims_items SET status='APPROVED', item_cd=%s, approved_by=%s, approved_at=now() WHERE item_key=%s", (code, by, key))
        if it["treatment"] == "SUPPLY" and enabled():
            hub.enqueue("etims", "ITEM", {"item_key": key}, f"etims:item:{key}:{code}", "ETIMS_ITEM", key, by)
        release_held()
        return db.fetch_one("SELECT * FROM etims_items WHERE item_key=%s", (key,))
    return approvals.gated(APPROVAL, key, by, go, note=note, maker=it["proposed_by"], what="proposed this item mapping")


# ------------------------------------------------------------------------------------------------ sources of documents to sign
@dataclass
class Source:
    key: str
    label: str
    feed: Callable[[str | None, date, int], tuple[list[dict], str | None]]   # (cursor, start date, limit) -> (documents, new cursor)


SOURCES: dict[str, Source] = {}


def source(key: str, label: str):
    def deco(fn):
        SOURCES[key] = Source(key, label, fn)
        return fn
    return deco


def sync(limit: int = 5000) -> dict:
    """Turn new documents from every source into eTIMS documents (from the go-live date only)."""
    sd = start_date()
    if not enabled() or not sd:
        return {"note": "eTIMS is off or has no go-live date: nothing is sent"}
    out = {}
    for s in SOURCES.values():
        cur = (db.fetch_one("SELECT cursor FROM etims_cursors WHERE source=%s", (s.key,)) or {}).get("cursor")
        docs, new_cur = s.feed(cur, sd, limit)
        made = 0
        for d in docs:
            if _create(s.key, d):
                made += 1
        if new_cur is not None and new_cur != cur:
            db.execute("""INSERT INTO etims_cursors (source, cursor) VALUES (%s,%s) ON CONFLICT (source) DO UPDATE SET cursor=EXCLUDED.cursor, at=now()""",
                       (s.key, new_cur))
        out[s.key] = made
    release_held()
    return out


def _create(src: str, d: dict) -> bool:
    """d: {ref, kind SALE|CREDIT_NOTE, channel, date, acc_no, cust_pin, cust_name, lines:[{item_key, name, qty, price, amount}],
    original: (source, ref) for a credit note}. Returns True when a new document was made."""
    if db.fetch_one("SELECT 1 FROM etims_docs WHERE source=%s AND source_ref=%s", (src, d["ref"])):
        return False
    orig_id = None
    if d["kind"] == "CREDIT_NOTE" and d.get("original"):
        o = db.fetch_one("SELECT id FROM etims_docs WHERE source=%s AND source_ref=%s", tuple(d["original"]))
        orig_id = o["id"] if o else None
    r = db.fetch_one("""INSERT INTO etims_docs (source, source_ref, kind, channel, original_id, doc_date, acc_no, cust_pin, cust_name, lines, total, status)
                        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'HELD') RETURNING id""",
                     (src, d["ref"], d["kind"], d.get("channel") or "VSCU", orig_id, d["date"], d.get("acc_no"), d.get("cust_pin"),
                      (d.get("cust_name") or "")[:100] or None, json.dumps(d["lines"], default=str), sum(_q(x["amount"]) for x in d["lines"])))
    if d["kind"] == "CREDIT_NOTE" and d.get("original") and not orig_id:
        db.execute("UPDATE etims_docs SET hold_reason=%s WHERE id=%s", (f"original {d['original'][1]} is not an eTIMS invoice (dated before go-live?)", r["id"]))
    _evaluate(r["id"])
    return True


def _evaluate(doc_id: int) -> str:
    """Decide whether a HELD document can be queued, and queue it."""
    d = db.fetch_one("SELECT * FROM etims_docs WHERE id=%s", (doc_id,))
    if d["status"] not in ("HELD", "FAILED"):
        return d["status"]
    lines = d["lines"]
    keys = {x["item_key"] for x in lines}
    its = {r["item_key"]: r for r in db.fetch_all("SELECT * FROM etims_items WHERE item_key = ANY(%s)", (list(keys),))}
    missing = [k for k in keys if k not in its]
    draft = [k for k in keys if k in its and its[k]["status"] != "APPROVED"]
    supplies = [x for x in lines if its.get(x["item_key"], {}).get("treatment") != "EXCLUDED"]
    if not missing and not draft and not supplies:
        db.execute("UPDATE etims_docs SET status='EXCLUDED', hold_reason='nothing in it is a supply (e.g. a deposit)' WHERE id=%s", (doc_id,))
        return "EXCLUDED"
    why = None
    if missing:
        why = "items not in the eTIMS item map: " + ", ".join(sorted(missing))
    elif draft:
        why = "item mapping waiting for the tax adviser's approval: " + ", ".join(sorted(draft))
    elif d["kind"] == "CREDIT_NOTE":
        if not d["original_id"]:
            why = d["hold_reason"] or "no original invoice"
        else:
            o = db.fetch_one("SELECT status FROM etims_docs WHERE id=%s", (d["original_id"],))
            if o["status"] != "SIGNED":
                why = "waiting for the original invoice to be signed"
    if why:
        db.execute("UPDATE etims_docs SET status='HELD', hold_reason=%s WHERE id=%s", (why, doc_id))
        return "HELD"
    db.execute("UPDATE etims_docs SET status='QUEUED', hold_reason=NULL WHERE id=%s", (doc_id,))
    hub.enqueue("etims", "SIGN", {"doc_id": doc_id}, f"etims:doc:{doc_id}:{d['attempts']}", "ETIMS_DOC", str(doc_id))
    return "QUEUED"


def release_held(limit: int = 5000) -> int:
    n = 0
    for r in db.fetch_all("SELECT id FROM etims_docs WHERE status='HELD' ORDER BY id LIMIT %s", (limit,)):
        if _evaluate(r["id"]) == "QUEUED":
            n += 1
    return n


# ------------------------------------------------------------------------------------------------ the sale / credit note payload
def build(d: dict) -> dict:
    """saveTrnsSalesOsdc body (KRA OSCU/VSCU specification), amounts tax-inclusive by tax type A–E."""
    s = settings()
    its = {r["item_key"]: r for r in db.fetch_all("SELECT * FROM etims_items WHERE item_key = ANY(%s)", ([x["item_key"] for x in d["lines"]],))}
    on = d["doc_date"]
    tot = {t: {"taxbl": Decimal("0"), "tax": Decimal("0")} for t in "ABCDE"}
    items_out = []
    for i, x in enumerate([x for x in d["lines"] if its[x["item_key"]]["treatment"] == "SUPPLY"], 1):
        it = its[x["item_key"]]
        amt = _q(x["amount"])
        t = it["tax_ty_cd"]
        r = rate(t, on)
        tax = _q(amt * r / (100 + r)) if r else Decimal("0.00")
        tot[t]["taxbl"] += amt
        tot[t]["tax"] += tax
        qty = Decimal(str(x.get("qty") or 1))
        items_out.append({"itemSeq": i, "itemCd": it["item_cd"], "itemClsCd": it["item_cls_cd"], "itemNm": (x.get("name") or it["description"])[:200],
                          "bcd": None, "pkgUnitCd": it["pkg_unit_cd"], "pkg": float(qty), "qtyUnitCd": it["qty_unit_cd"], "qty": float(qty),
                          "prc": float(_q(amt / qty)) if qty else float(amt), "splyAmt": float(amt), "dcRt": 0, "dcAmt": 0,
                          "isrccCd": None, "isrccNm": None, "isrcRt": None, "isrcAmt": None,
                          "taxTyCd": t, "taxblAmt": float(amt), "taxAmt": float(tax), "totAmt": float(amt)})
    total = sum(v["taxbl"] for v in tot.values())
    now = datetime.now()
    org = 0
    if d["kind"] == "CREDIT_NOTE":
        o = db.fetch_one("SELECT inv_no FROM etims_docs WHERE id=%s", (d["original_id"],))
        org = int(o["inv_no"])
    body = {"invcNo": int(d["inv_no"]), "orgInvcNo": org, "custTin": d["cust_pin"] or None, "custNm": d["cust_name"] or None,
            "salesTyCd": "N", "rcptTyCd": "R" if d["kind"] == "CREDIT_NOTE" else "S", "pmtTyCd": "02", "salesSttsCd": "02",
            "cfmDt": now.strftime("%Y%m%d%H%M%S"), "salesDt": on.strftime("%Y%m%d"), "stockRlsDt": None, "cnclReqDt": None, "cnclDt": None,
            "rfdDt": now.strftime("%Y%m%d%H%M%S") if d["kind"] == "CREDIT_NOTE" else None, "rfdRsnCd": "05" if d["kind"] == "CREDIT_NOTE" else None,
            "totItemCnt": len(items_out),
            **{f"taxblAmt{t}": float(tot[t]["taxbl"]) for t in "ABCDE"}, **{f"taxRt{t}": float(rate(t, on)) for t in "ABCDE"},
            **{f"taxAmt{t}": float(tot[t]["tax"]) for t in "ABCDE"},
            "totTaxblAmt": float(total), "totTaxAmt": float(sum(v["tax"] for v in tot.values())), "totAmt": float(total),
            "prchrAcptcYn": "N", "remark": f"{d['source']} {d['source_ref']}"[:400], "regrId": "system", "regrNm": "system", "modrId": "system", "modrNm": "system",
            "receipt": {"custTin": d["cust_pin"] or None, "custMblNo": None, "rptNo": None, "trdeNm": s.get("trade_name") or None, "adrs": None,
                        "topMsg": None, "btmMsg": None, "prchrAcptcYn": "N"},
            "itemList": items_out}
    return body


@hub.handler("etims")
def _handle(row: dict):
    op = row["operation"]
    p = row["payload"]
    if op == "ITEM":
        it = db.fetch_one("SELECT * FROM etims_items WHERE item_key=%s", (p["item_key"],))
        if not it or it["status"] != "APPROVED":
            raise Rejected("the item is no longer approved")
        provider, res = call("saveItem", {"itemCd": it["item_cd"], "itemClsCd": it["item_cls_cd"], "itemTyCd": "3", "itemNm": it["description"][:200],
                                          "orgnNatCd": "KE", "pkgUnitCd": it["pkg_unit_cd"], "qtyUnitCd": it["qty_unit_cd"], "taxTyCd": it["tax_ty_cd"],
                                          "dftPrc": 0, "isrcAplcbYn": "N", "useYn": "Y", "regrId": "system", "regrNm": "system", "modrId": "system", "modrNm": "system"})
        db.execute("UPDATE etims_items SET registered=TRUE WHERE item_key=%s", (p["item_key"],))
        return {"provider": provider, "resultCd": res.get("resultCd")}
    d = db.fetch_one("SELECT * FROM etims_docs WHERE id=%s", (p["doc_id"],))
    if not d or d["status"] == "SIGNED":
        return {"provider": None, "note": "already signed"}
    if d["status"] not in ("QUEUED", "FAILED"):
        raise Rejected(f"the document is {d['status'].lower()}: {d['hold_reason'] or ''}")
    if not d["inv_no"]:                                           # given once, kept on every retry
        db.execute("UPDATE etims_docs SET inv_no=nextval('etims_inv_seq') WHERE id=%s AND inv_no IS NULL", (d["id"],))
        d = db.fetch_one("SELECT * FROM etims_docs WHERE id=%s", (d["id"],))
    body = build(d)
    prefer = "etims_vscu" if d["channel"] == "VSCU" else "etims_oscu"
    db.execute("UPDATE etims_docs SET attempts=attempts+1, request=%s WHERE id=%s", (json.dumps(body, default=str), d["id"]))
    try:
        provider, res = call("saveTrnsSalesOsdc", body, prefer=prefer)
    except Rejected as e:
        db.execute("UPDATE etims_docs SET status='FAILED', last_error=%s WHERE id=%s", (str(e)[:500], d["id"]))
        hub.raise_alert("ETIMS_REFUSED", "etims", "CRITICAL", f"KRA refused {d['source']} {d['source_ref']}: {e}")
        raise
    except Unavailable as e:
        db.execute("UPDATE etims_docs SET last_error=%s WHERE id=%s", (str(e)[:500], d["id"]))
        raise
    data = res.get("data") or {}
    db.execute("""UPDATE etims_docs SET status='SIGNED', rcpt_no=%s, tot_rcpt_no=%s, intrl_data=%s, rcpt_sign=%s, sdc_id=%s, mrc_no=%s,
                  signed_at=now(), signed_via=%s, response=%s, last_error=NULL, hold_reason=NULL WHERE id=%s""",
               (data.get("rcptNo"), data.get("totRcptNo"), data.get("intrlData"), data.get("rcptSign"), data.get("sdcId"), data.get("mrcNo"),
                provider, json.dumps(res, default=str), d["id"]))
    for r in db.fetch_all("SELECT id FROM etims_docs WHERE original_id=%s AND status='HELD'", (d["id"],)):   # credit notes waiting for it
        _evaluate(r["id"])
    return {"provider": provider, "rcptNo": data.get("rcptNo")}


def resend(doc_id: int, by: str) -> dict:
    d = db.fetch_one("SELECT * FROM etims_docs WHERE id=%s", (doc_id,))
    if not d:
        raise HTTPException(404, "Not found")
    if d["status"] not in ("FAILED", "HELD"):
        raise HTTPException(400, "Only a refused or held document can be sent again")
    db.execute("UPDATE etims_docs SET status='HELD' WHERE id=%s", (doc_id,))
    hub.audit(by, "RETRY", "etims", {"doc": doc_id})
    st = _evaluate(doc_id)
    return {**doc(doc_id), "result": st}


# ------------------------------------------------------------------------------------------------ what the bill shows, what may be sent
def verify_url(d: dict) -> str | None:
    if not d.get("rcpt_sign"):
        return None
    s = settings()
    host = "https://etims.kra.go.ke" if s.get("_mode") == "LIVE" else "https://etims-sbx.kra.go.ke"
    return f"{host}/common/link/etims/receipt/indexEtimsReceiptData?Data={s.get('tin') or ''}{s.get('bhf_id') or '00'}{d['rcpt_sign']}"


def signature(src: str, ref: str) -> dict | None:
    """What a printed bill or note carries: control unit, receipt number, internal data, signature, date and the QR address."""
    d = db.fetch_one("""SELECT id, status, inv_no, rcpt_no, tot_rcpt_no, intrl_data, rcpt_sign, sdc_id, mrc_no, signed_at, hold_reason
                        FROM etims_docs WHERE source=%s AND source_ref=%s""", (src, ref))
    if not d:
        return None
    return {**d, "qr": verify_url(d)}


def signed_refs(src: str, refs: list[str]) -> dict[str, str]:
    """{ref: status} for these documents (the bill dispatch holds those not SIGNED or EXCLUDED)."""
    return {r["source_ref"]: r["status"] for r in db.fetch_all("SELECT source_ref, status FROM etims_docs WHERE source=%s AND source_ref = ANY(%s)", (src, refs))}


def hold_bills() -> bool:
    s = settings()
    return enabled() and start_date() is not None and bool(s.get("hold_unsigned_bills", True))


# ------------------------------------------------------------------------------------------------ jobs and alerts
@hub.job("etims_sync", 300, "eTIMS: pick up new bills and notes, release held ones")
def _sync_job():
    return sync()


@hub.job("etims_unsigned", 600, "eTIMS: alert on anything unsigned for over an hour")
def _unsigned_job():
    r = db.fetch_one("""SELECT count(*) n, min(created_at) oldest FROM etims_docs WHERE status IN ('QUEUED','HELD','FAILED')
                        AND created_at < now() - interval '1 hour'""")
    if r["n"]:
        hub.raise_alert("ETIMS_UNSIGNED", "etims", "CRITICAL", f"{r['n']:,} eTIMS document(s) have been unsigned for over an hour (oldest {r['oldest']:%d %b %H:%M})")
    else:
        hub.resolve_alert("ETIMS_UNSIGNED", "etims", "system")
    return {"unsigned_over_1h": r["n"]}


@hub.job("etims_codes", 86400, "eTIMS: KRA code lists and item classes")
def sync_codes():
    if not enabled():
        return {"note": "eTIMS is off"}
    _, res = call("selectCodeList", {"lastReqDt": "20200101000000"})
    n = 0
    for cls in (res.get("data") or {}).get("clsList") or []:
        for x in cls.get("dtlList") or []:
            db.execute("""INSERT INTO etims_codes (cd_cls, cd, name, detail) VALUES (%s,%s,%s,%s)
                          ON CONFLICT (cd_cls, cd) DO UPDATE SET name=EXCLUDED.name, detail=EXCLUDED.detail, synced_at=now()""",
                       (cls["cdCls"], x["cd"], x.get("cdNm"), json.dumps(x)))
            n += 1
    _, res = call("selectItemClsList", {"lastReqDt": "20200101000000"})
    for x in (res.get("data") or {}).get("itemClsList") or []:
        db.execute("""INSERT INTO etims_codes (cd_cls, cd, name, detail) VALUES ('ITEM_CLASS',%s,%s,%s)
                      ON CONFLICT (cd_cls, cd) DO UPDATE SET name=EXCLUDED.name, detail=EXCLUDED.detail, synced_at=now()""",
                   (x["itemClsCd"], x.get("itemClsNm"), json.dumps(x)))
        n += 1
    return {"codes": n}


@hub.job("etims_purchases", 86400, "eTIMS: invoices suppliers signed to us")
def sync_purchases():
    if not enabled():
        return {"note": "eTIMS is off"}
    _, res = call("selectTrnsPurchaseSalesList", {"lastReqDt": "20200101000000"})
    n = 0
    for x in (res.get("data") or {}).get("saleList") or []:
        dt = x.get("salesDt")
        db.execute("""INSERT INTO etims_purchases (supplier_pin, supplier_name, inv_no, sdc_id, doc_date, taxable, tax, total, raw)
                      VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (supplier_pin, inv_no) DO UPDATE SET raw=EXCLUDED.raw, fetched_at=now()""",
                   (x["spplrTin"], x.get("spplrNm"), str(x["spplrInvcNo"]), x.get("spplrSdcId"),
                    datetime.strptime(dt, "%Y%m%d").date() if dt else None, x.get("totTaxblAmt"), x.get("totTaxAmt"), x.get("totAmt"), json.dumps(x)))
        n += 1
    return {"purchases": n}


def purchase(supplier_pin: str, inv_no: str) -> dict | None:
    """The supplier's invoice as KRA holds it (payables checks a supplier invoice against this before it can be paid)."""
    return db.fetch_one("SELECT * FROM etims_purchases WHERE upper(supplier_pin)=upper(%s) AND inv_no=%s", (supplier_pin.strip(), str(inv_no).strip()))


def claim_purchase(supplier_pin: str, inv_no: str, by_ref: str | None) -> None:
    """Mark the supplier's eTIMS invoice as taken by a payables invoice (or free it again with None)."""
    db.execute("UPDATE etims_purchases SET used_by=%s WHERE upper(supplier_pin)=upper(%s) AND inv_no=%s", (by_ref, supplier_pin.strip(), str(inv_no).strip()))


def init_device(connector: str, by: str) -> dict:
    """selectInitOsdcInfo: register this system's device with KRA; the communication key goes into the vault."""
    from ..hub import vault
    st = hub.state(connector)
    if not st["enabled"]:
        raise HTTPException(400, "Switch the connector on first")
    s = st["settings"]
    if st["mode"] != "SIMULATOR" and (not s.get("tin") or not s.get("dvc_srl_no")):
        raise HTTPException(400, "Enter our KRA PIN and the device serial number first")
    res = hub.call(connector, "selectInitOsdcInfo", {"endpoint": "selectInitOsdcInfo", "body": {"tin": s.get("tin"), "bhfId": s.get("bhf_id") or "00",
                                                                                               "dvcSrlNo": s.get("dvc_srl_no") or "SIM"}})
    info = (res.get("data") or {}).get("info") or {}
    if info.get("cmcKey"):
        if vault.available():
            vault.put(client.cmc_secret(connector), info["cmcKey"], by, connector)
        else:
            raise HTTPException(400, "The device answered, but its key cannot be kept: set HUB_MASTER_KEY so the vault can store it")
    hub.audit(by, "TEST", connector, {"init": {k: v for k, v in info.items() if k != "cmcKey"}})
    return {k: v for k, v in info.items() if k != "cmcKey"}


# ------------------------------------------------------------------------------------------------ views
def doc(doc_id: int) -> dict:
    d = db.fetch_one("SELECT * FROM etims_docs WHERE id=%s", (doc_id,))
    if not d:
        raise HTTPException(404, "Not found")
    d["qr"] = verify_url(d)
    d["credit_notes"] = db.fetch_all("SELECT id, source_ref, status, total, rcpt_no FROM etims_docs WHERE original_id=%s", (doc_id,))
    if d["original_id"]:
        d["original"] = db.fetch_one("SELECT id, source, source_ref, inv_no, rcpt_no, status FROM etims_docs WHERE id=%s", (d["original_id"],))
    return d


def docs(status: str = "", q: str = "", limit: int = 200) -> list[dict]:
    w, a = ["TRUE"], []
    if status:
        w.append("status=%s"); a.append(status.upper())
    if q:
        w.append("(source_ref ILIKE %s OR acc_no ILIKE %s OR cust_name ILIKE %s OR inv_no::text=%s)"); a += [f"%{q}%"] * 3 + [q.strip()]
    return db.fetch_all(f"""SELECT id, source, source_ref, kind, channel, inv_no, original_id, doc_date, acc_no, cust_name, total, status, hold_reason,
                                   attempts, last_error, rcpt_no, sdc_id, signed_at, signed_via, created_at
                            FROM etims_docs WHERE {' AND '.join(w)} ORDER BY id DESC LIMIT %s""", (*a, limit))


def overview() -> dict:
    by = {r["status"]: r for r in db.fetch_all("""SELECT status, count(*) n, coalesce(sum(total),0) total FROM etims_docs GROUP BY 1""")}
    old = db.fetch_one("SELECT count(*) n FROM etims_docs WHERE status IN ('QUEUED','HELD','FAILED') AND created_at < now() - interval '1 hour'")["n"]
    month = db.fetch_one("""SELECT count(*) FILTER (WHERE status='SIGNED') signed, count(*) n, coalesce(sum(total) FILTER (WHERE status='SIGNED' AND kind='SALE'),0) sales,
                                   coalesce(sum(total) FILTER (WHERE status='SIGNED' AND kind='CREDIT_NOTE'),0) credits
                            FROM etims_docs WHERE doc_date >= date_trunc('month', current_date)""")
    holds = db.fetch_all("""SELECT hold_reason, count(*) n FROM etims_docs WHERE status='HELD' GROUP BY 1 ORDER BY 2 DESC LIMIT 10""")
    s = settings()
    return {"by_status": by, "unsigned_over_1h": old, "month": month, "holds": holds, "enabled": enabled(), "mode": s["_mode"],
            "connector": s["_connector"], "start_date": s.get("start_date"), "hold_unsigned_bills": hold_bills(),
            "items": db.fetch_one("""SELECT count(*) n, count(*) FILTER (WHERE status='APPROVED') approved, count(*) FILTER (WHERE status='DRAFT') draft,
                                            count(*) FILTER (WHERE registered) registered FROM etims_items"""),
            "purchases": db.fetch_one("SELECT count(*) n, max(fetched_at) last FROM etims_purchases"),
            "codes": db.fetch_one("SELECT count(*) n, max(synced_at) last FROM etims_codes")}


# ------------------------------------------------------------------------------------------------ registers (v4.26)
TAX_TYPES = {"A": "Exempt", "B": "Standard rate (16%)", "C": "Zero rated", "D": "Non-VAT", "E": "Reduced rate (8%)"}


def sales_register(d0: date, d1: date) -> list[dict]:
    """Every signed sale and credit note dated in the range, as KRA has it (from the signed request): by tax type, taxable and
    tax; a credit note negative, with its original invoice's KRA number and date."""
    rows = db.fetch_all("""SELECT d.id, d.source, d.source_ref, d.kind, d.inv_no, d.rcpt_no, d.sdc_id, d.doc_date, d.cust_pin, d.cust_name, d.acc_no,
                                  d.request, o.inv_no orig_inv_no, o.doc_date orig_date, o.source_ref orig_ref
                           FROM etims_docs d LEFT JOIN etims_docs o ON o.id=d.original_id
                           WHERE d.status='SIGNED' AND d.doc_date BETWEEN %s AND %s ORDER BY d.doc_date, d.inv_no""", (d0, d1))
    out = []
    for r in rows:
        q = r.pop("request") or {}
        sign = -1 if r["kind"] == "CREDIT_NOTE" else 1
        for t in "ABCDE":
            r[f"taxable_{t}"] = _q(q.get(f"taxblAmt{t}") or 0) * sign
            r[f"tax_{t}"] = _q(q.get(f"taxAmt{t}") or 0) * sign
        r["total"] = _q(q.get("totAmt") or 0) * sign
        r["tax"] = _q(q.get("totTaxAmt") or 0) * sign
        r["item_names"] = ", ".join(sorted({str(i.get("itemNm") or "") for i in q.get("itemList") or []}))[:200]
        out.append(r)
    return out


def coverage(source: str, refs: list[str]) -> dict:
    """For a list of documents (a bill run): which are signed (they have a KRA number), which wait in the retry queue, and
    which are neither (held, refused, or not yet picked up) — the last need someone."""
    st = {r["source_ref"]: r for r in db.fetch_all("""SELECT id, source_ref, status, inv_no, rcpt_no, hold_reason, last_error, attempts FROM etims_docs
                                                     WHERE source=%s AND source_ref = ANY(%s)""", (source, refs))}
    live = hub.waiting("ETIMS_DOC", [str(r["id"]) for r in st.values()])
    for r in st.values():
        r["live"] = str(r["id"]) in live
    out = {"signed": [], "retry_queue": [], "excluded": [], "attention": []}
    for ref in refs:
        d = st.get(ref)
        if not d:
            out["attention"].append({"ref": ref, "why": "not yet picked up for eTIMS (the next sync takes it)"})
        elif d["status"] == "SIGNED" and d["rcpt_no"] is not None:
            out["signed"].append({"ref": ref, "inv_no": d["inv_no"], "rcpt_no": d["rcpt_no"]})
        elif d["status"] == "QUEUED" and d["live"]:
            out["retry_queue"].append({"ref": ref, "inv_no": d["inv_no"], "attempts": d["attempts"], "last_error": d["last_error"]})
        elif d["status"] == "EXCLUDED":
            out["excluded"].append({"ref": ref, "why": d["hold_reason"]})
        else:
            out["attention"].append({"ref": ref, "why": f"{d['status'].lower()}: {d['hold_reason'] or d['last_error'] or ''}"})
    out["counts"] = {k: len(v) for k, v in out.items() if isinstance(v, list)}
    out["complete"] = not out["attention"]
    return out


# ------------------------------------------------------------------------------------------------ iTax reconciliation
def reconcile(raw: bytes, filename: str, period: str, by: str) -> dict:
    """Compare our signed sales with the eTIMS sales schedule downloaded from iTax (CSV or Excel). Rows are matched on the
    invoice number (or receipt number); amounts must agree to the shilling."""
    import csv
    p = date.fromisoformat(period[:7] + "-01")
    end = (p.replace(day=28) + timedelta(days=4)).replace(day=1)
    rows = []
    if filename.lower().endswith((".xlsx", ".xlsm")):
        import openpyxl
        ws = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True).worksheets[0]
        it = ws.iter_rows(values_only=True)
        head = [str(h or "").strip().lower() for h in next(it)]
        rows = [dict(zip(head, r)) for r in it]
    else:
        txt = raw.decode("utf-8-sig", errors="replace")
        rows = [{(k or "").strip().lower(): v for k, v in r.items()} for r in csv.DictReader(io.StringIO(txt))]

    def pick(r, *names):
        for n in names:
            for k, v in r.items():
                if n in k and v not in (None, ""):
                    return v
        return None
    theirs = {}
    for r in rows:
        no = pick(r, "invoice no", "invoice number", "invcno", "trader invoice", "receipt no", "rcpt")
        amt = pick(r, "total amount", "totamt", "amount", "total")
        if no is None or amt is None:
            continue
        try:
            theirs[str(no).strip().split(".")[0]] = _q(str(amt).replace(",", ""))
        except Exception:  # noqa: BLE001 - a line that is not a figure
            continue
    ours = {str(r["inv_no"]): (_q(r["total"]) * (-1 if r["kind"] == "CREDIT_NOTE" else 1), r)
            for r in db.fetch_all("""SELECT id, inv_no, rcpt_no, kind, total, source, source_ref FROM etims_docs
                                     WHERE status='SIGNED' AND doc_date >= %s AND doc_date < %s""", (p, end))}
    only_ours = [{"inv_no": k, "amount": float(v[0]), "ref": f"{v[1]['source']} {v[1]['source_ref']}"} for k, v in ours.items() if k not in theirs]
    only_theirs = [{"inv_no": k, "amount": float(v)} for k, v in theirs.items() if k not in ours]
    differ = [{"inv_no": k, "ours": float(ours[k][0]), "itax": float(v), "ref": f"{ours[k][1]['source']} {ours[k][1]['source_ref']}"}
              for k, v in theirs.items() if k in ours and abs(abs(ours[k][0]) - abs(v)) >= Decimal("1")]
    def newest(xs):
        return sorted(xs, key=lambda x: int(x["inv_no"]) if str(x["inv_no"]).isdigit() else 0, reverse=True)[:2000]
    res = {"period": p.isoformat(), "ours": len(ours), "itax": len(theirs), "matched": len(ours) - len(only_ours) - len(differ),
           "only_ours_count": len(only_ours), "only_itax_count": len(only_theirs), "differ_count": len(differ),
           "only_ours": newest(only_ours), "only_itax": newest(only_theirs), "differ": newest(differ),
           "ours_total": float(sum(v[0] for v in ours.values())), "itax_total": float(sum(theirs.values()))}
    r = db.fetch_one("INSERT INTO etims_recons (period, filename, rows, result, uploaded_by) VALUES (%s,%s,%s,%s,%s) RETURNING id",
                     (p, filename, len(rows), json.dumps(res), by))
    return {"id": r["id"], **res}


def reconciliations(period: date | None = None) -> list[dict]:
    """v4.27: the sales reconciliations kept, newest first."""
    return db.fetch_all("""SELECT id, period, filename, uploaded_by, uploaded_at, result FROM etims_recons
                           WHERE (%s::date IS NULL OR period=%s) ORDER BY id DESC LIMIT 24""", (period, period))


# ------------------------------------------------------------------------------------------------ certification
def certify(by: str) -> dict:
    """KRA's test script, step by step, against the switched-on eTIMS connector (sandbox, or the simulator for a rehearsal).
    The evidence (requests, answers, times) is kept in the document library."""
    s = settings()
    if not s["_connector"]:
        raise HTTPException(400, "Switch an eTIMS connector on (sandbox) first")
    steps = []

    def step(name, fn):
        t0 = datetime.now()
        try:
            out = fn()
            steps.append({"step": name, "ok": True, "at": t0.isoformat(timespec="seconds"), "result": out})
        except Exception as e:  # noqa: BLE001 - recorded as a failed step
            steps.append({"step": name, "ok": False, "at": t0.isoformat(timespec="seconds"), "error": hub.redact(str(e))[:300]})
    step("1. Device initialisation (selectInitOsdcInfo)", lambda: init_device(s["_connector"], by))
    step("2. Code lists (selectCodeList, selectItemClsList)", sync_codes)
    item = db.fetch_one("SELECT * FROM etims_items WHERE status='APPROVED' AND treatment='SUPPLY' ORDER BY item_key LIMIT 1")
    step("3. Item registration (saveItem)", lambda: call("saveItem", {"itemCd": item["item_cd"], "itemClsCd": item["item_cls_cd"], "itemTyCd": "3",
                                                                       "itemNm": item["description"], "orgnNatCd": "KE", "pkgUnitCd": item["pkg_unit_cd"],
                                                                       "qtyUnitCd": item["qty_unit_cd"], "taxTyCd": item["tax_ty_cd"], "dftPrc": 0,
                                                                       "isrcAplcbYn": "N", "useYn": "Y"})[1].get("resultCd") if item else (_ for _ in ()).throw(Exception("no approved item")))
    made = {}

    def sale(kind, amount, tax):
        it = db.fetch_one("SELECT * FROM etims_items WHERE status='APPROVED' AND treatment='SUPPLY' AND tax_ty_cd=%s LIMIT 1", (tax,)) or item
        ref = f"CERT-{datetime.now():%Y%m%d%H%M%S%f}-{kind}-{tax}"
        orig = made.get("sale")
        r = db.fetch_one("""INSERT INTO etims_docs (source, source_ref, kind, channel, original_id, doc_date, cust_name, lines, total, status)
                            VALUES ('CERT', %s, %s, 'OSCU', %s, current_date, 'CERTIFICATION TEST', %s, %s, 'QUEUED') RETURNING id""",
                         (ref, kind, orig if kind == "CREDIT_NOTE" else None,
                          json.dumps([{"item_key": it["item_key"], "name": it["description"], "qty": 1, "amount": amount}]), amount))
        _handle({"operation": "SIGN", "payload": {"doc_id": r["id"]}})
        d = db.fetch_one("SELECT inv_no, rcpt_no, sdc_id, rcpt_sign, status FROM etims_docs WHERE id=%s", (r["id"],))
        if d["status"] != "SIGNED":
            raise Exception("not signed")
        made["sale" if kind == "SALE" else "cn"] = r["id"]
        return dict(d)
    step("4. Sale invoice, exempt item (saveTrnsSalesOsdc S)", lambda: sale("SALE", 1500, item["tax_ty_cd"] if item else "A"))
    step("5. Credit note referencing the invoice (saveTrnsSalesOsdc R)", lambda: sale("CREDIT_NOTE", 500, item["tax_ty_cd"] if item else "A"))
    step("6. Purchases held by KRA (selectTrnsPurchaseSalesList)", sync_purchases)
    step("7. Notices (selectNoticeList)", lambda: len((call("selectNoticeList", {"lastReqDt": "20200101000000"})[1].get("data") or {}).get("noticeList") or []))
    passed = sum(1 for x in steps if x["ok"])
    r = db.fetch_one("INSERT INTO etims_cert_runs (mode, results, passed, failed, run_by) VALUES (%s,%s,%s,%s,%s) RETURNING id",
                     (s["_mode"], json.dumps(steps, default=str), passed, len(steps) - passed, by))
    try:                                                         # the evidence, as a document
        from ..dms import core as dms
        dms.record("ETIMS_CERT", "eTIMS certification run", ("tax", "view"), path=lambda x: "/integrations?tab=etims")
        txt = "\n".join(f"{x['step']}: {'PASSED' if x['ok'] else 'FAILED'} at {x['at']}\n  {json.dumps(x.get('result', x.get('error')), default=str)[:800]}"
                        for x in steps)
        doc_ = dms.add(f"eTIMS certification run {r['id']} ({s['_mode']}) by {by}\n\n{txt}\n".encode(), f"etims-certification-{r['id']}.txt",
                       "CORRESPONDENCE", by, title=f"eTIMS certification evidence, run {r['id']} ({s['_mode'].lower()})", links=[("ETIMS_CERT", str(r["id"]))])
        db.execute("UPDATE etims_cert_runs SET dms_id=%s WHERE id=%s", (doc_["id"], r["id"]))
    except Exception:  # noqa: BLE001 - the run itself is kept either way
        pass
    return {"id": r["id"], "mode": s["_mode"], "passed": passed, "failed": len(steps) - passed, "steps": steps}


# ------------------------------------------------------------------------------------------------ the approvals inbox
from ..approvals.inbox import provider as _inbox  # noqa: E402


@_inbox("etims_item")
def _waiting(ctx):
    rows = db.fetch_all("SELECT * FROM etims_items WHERE status='DRAFT' ORDER BY proposed_at")
    held = {r["k"]: r["n"] for r in db.fetch_all("""SELECT x->>'item_key' k, count(DISTINCT d.id) n FROM etims_docs d, jsonb_array_elements(d.lines) x
                                                    WHERE d.status='HELD' GROUP BY 1""")}
    return [{"ref": r["item_key"], "title": f"eTIMS item {r['item_key']}: {r['description']}", "maker": r["proposed_by"], "since": r["proposed_at"],
             "path": "/integrations?tab=items", "detail": (f"{r['treatment'].lower()}" + (f", tax type {r['tax_ty_cd']}, class {r['item_cls_cd']}" if r["tax_ty_cd"] else "")
                                                          + (f" · {held[r['item_key']]:,} document(s) held for it" if held.get(r["item_key"]) else ""))}
            for r in rows]
