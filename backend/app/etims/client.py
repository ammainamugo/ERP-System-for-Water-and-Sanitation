"""The eTIMS adapter: KRA's OSCU and VSCU interfaces (the same calls; OSCU is hosted at KRA, VSCU runs on our server), and a
simulator that answers like them for tests and demonstrations.

Calls (KRA eTIMS OSCU/VSCU specification): selectInitOsdcInfo (device initialisation, returns the communication key),
selectCodeList, selectItemClsList, saveItem, saveTrnsSalesOsdc (sales: invoices and credit notes), selectTrnsPurchaseSalesList
(purchases KRA holds for us), selectNoticeList. Every request carries tin, bhfId and cmcKey headers; every answer is
{resultCd, resultMsg, resultDt, data}: 000 is success, 001 'no data'; 8xx/9xx are refusals of the request.

Sandbox: https://etims-api-sbx.kra.go.ke/etims-api · production: https://etims-api.kra.go.ke/etims-api (OSCU); a VSCU listens on
the address where it is installed. Confirm the addresses and the specification version with KRA during certification.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import urllib.error
import urllib.request
from datetime import datetime

from ..hub import vault
from ..hub.core import Rejected, Unavailable

SANDBOX = "https://etims-api-sbx.kra.go.ke/etims-api"
PRODUCTION = "https://etims-api.kra.go.ke/etims-api"
OK = ("000", "001")


def _ts() -> str:
    return datetime.now().strftime("%Y%m%d%H%M%S")


def cmc_secret(connector: str) -> str:
    return f"ETIMS_CMC_KEY_{connector.split('_')[-1].upper()}"


def http(connector: str, settings: dict, endpoint: str, body: dict) -> dict:
    """One call to a real OSCU / VSCU."""
    base = (settings.get("base_url") or (SANDBOX if settings.get("_mode") == "SANDBOX" else PRODUCTION if settings.get("_mode") == "LIVE" else "")).rstrip("/")
    if not base:
        raise Unavailable("the eTIMS address is not set")
    headers = {"Content-Type": "application/json", "tin": settings.get("tin") or "", "bhfId": settings.get("bhf_id") or "00"}
    if endpoint != "selectInitOsdcInfo":
        key = vault.get(cmc_secret(connector))
        if not key:
            raise Unavailable("the device is not initialised (no communication key): run 'Initialise device'")
        headers["cmcKey"] = key
    req = urllib.request.Request(f"{base}/{endpoint}", data=json.dumps(body).encode(), headers=headers)
    try:
        raw = urllib.request.urlopen(req, timeout=int(settings.get("timeout") or 30)).read()
    except urllib.error.HTTPError as e:
        if 400 <= e.code < 500 and e.code not in (408, 429):
            raise Rejected(f"HTTP {e.code} from eTIMS") from None
        raise
    res = json.loads(raw)
    return _check(res)


def _check(res: dict) -> dict:
    cd = str(res.get("resultCd") or "")
    if cd in OK:
        return res
    if cd.startswith(("8", "9")):
        raise Rejected(f"eTIMS {cd}: {res.get('resultMsg')}")
    raise Exception(f"eTIMS {cd}: {res.get('resultMsg')}")


# ------------------------------------------------------------------------------------------------ the simulator
SIM_KEY = b"naivawasco-etims-simulator"


def simulate(connector: str, settings: dict, endpoint: str, body: dict) -> dict:
    """Answers like an OSCU / VSCU (shapes from KRA's specification), signs with a simulator key. Never a real signature."""
    if settings.get("simulate_down"):
        raise Exception("simulated eTIMS outage")
    tin, bhf = settings.get("tin") or "P000000000X", settings.get("bhf_id") or "00"
    env = {"resultCd": "000", "resultMsg": "It is succeeded", "resultDt": _ts()}
    if endpoint == "selectInitOsdcInfo":
        return {**env, "data": {"info": {"tin": tin, "taxprNm": "NAIVASHA WATER (SIMULATOR)", "bhfId": bhf, "bhfNm": "HEAD OFFICE",
                                         "dvcId": "KRACU" + hashlib.sha256(tin.encode()).hexdigest()[:10].upper(), "sdcId": "KRACU0300000001", "mrcNo": "WIS01000001",
                                         "cmcKey": hashlib.sha256(SIM_KEY + tin.encode()).hexdigest()[:40].upper()}}}
    if endpoint == "selectCodeList":
        return {**env, "data": {"clsList": [
            {"cdCls": "04", "cdClsNm": "Taxation Type", "dtlList": [{"cd": c, "cdNm": n, "userDfnCd1": r} for c, n, r in
                                                                  (("A", "A-Exempt", "0"), ("B", "B-16.00%", "16"), ("C", "C-0%", "0"), ("D", "D-Non-VAT", "0"), ("E", "E-8%", "8"))]},
            {"cdCls": "07", "cdClsNm": "Payment Type", "dtlList": [{"cd": c, "cdNm": n} for c, n in
                                                                 (("01", "CASH"), ("02", "CREDIT"), ("06", "MOBILE MONEY"), ("07", "OTHER"))]},
            {"cdCls": "10", "cdClsNm": "Quantity Unit", "dtlList": [{"cd": "U", "cdNm": "Pieces/item [Number]"}, {"cd": "M3", "cdNm": "Cubic metre"}]},
            {"cdCls": "17", "cdClsNm": "Packing Unit", "dtlList": [{"cd": "NT", "cdNm": "NET"}]}]}}
    if endpoint == "selectItemClsList":
        return {**env, "data": {"itemClsList": [{"itemClsCd": "83101500", "itemClsNm": "Water and sewer utilities", "taxTyCd": "A"},
                                                {"itemClsCd": "76121500", "itemClsNm": "Refuse disposal and treatment", "taxTyCd": "A"}]}}
    if endpoint == "saveItem":
        if not body.get("itemCd") or not body.get("itemClsCd") or body.get("taxTyCd") not in ("A", "B", "C", "D", "E"):
            return _check({"resultCd": "910", "resultMsg": "Request parameter error"})
        return {**env, "data": None}
    if endpoint == "saveTrnsSalesOsdc":
        need = ("invcNo", "salesDt", "rcptTyCd", "totAmt", "itemList")
        if any(body.get(k) in (None, "", []) for k in need):
            return _check({"resultCd": "910", "resultMsg": "Request parameter error"})
        if body["rcptTyCd"] == "R" and not body.get("orgInvcNo"):
            return _check({"resultCd": "910", "resultMsg": "Original invoice number is required for a refund (credit note)"})
        sign = hmac.new(SIM_KEY, f"{tin}{bhf}{body['invcNo']}{body['totAmt']}".encode(), hashlib.sha256).hexdigest()
        return {**env, "data": {"rcptNo": int(body["invcNo"]), "intrlData": sign[:26].upper(), "rcptSign": sign[26:42].upper(),
                                "totRcptNo": int(body["invcNo"]), "vsdcRcptPbctDate": _ts(), "sdcId": "KRACU0300000001", "mrcNo": "WIS01000001"}}
    if endpoint == "selectTrnsPurchaseSalesList":
        return {**env, "data": {"saleList": [
            {"spplrTin": "P051234567X", "spplrNm": "DAVIS & SHIRTLIFF LTD", "spplrBhfId": "00", "spplrInvcNo": 55120, "spplrSdcId": "KRACU0100004521",
             "salesDt": "20261124", "totTaxblAmt": 418965.52, "totTaxAmt": 67034.48, "totAmt": 486000.0},
            {"spplrTin": "P000111222Z", "spplrNm": "NAIVASHA HARDWARE", "spplrBhfId": "00", "spplrInvcNo": 9811, "spplrSdcId": "KRACU0100007770",
             "salesDt": "20261201", "totTaxblAmt": 10000.0, "totTaxAmt": 1600.0, "totAmt": 11600.0}]}}
    if endpoint == "selectNoticeList":
        return {**env, "data": {"noticeList": [{"noticeNo": 1, "title": "Simulator notice", "cont": "eTIMS simulator: nothing is sent to KRA", "regrNm": "KRA"}]}}
    return _check({"resultCd": "001", "resultMsg": "There is no search result"})


def request(connector: str, settings: dict, endpoint: str, body: dict) -> dict:
    if settings.get("_mode") == "SIMULATOR":
        return simulate(connector, settings, endpoint, body)
    return http(connector, settings, endpoint, body)
