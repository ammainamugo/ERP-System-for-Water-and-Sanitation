"""Measurement units, one way everywhere (v4.10).

  money      KES            (never Ksh, Kshs, Ksh., kes)
  volume     m³             (never m3, M3, cu m)
  energy     kWh            (never KWH, Kwh)
  count      No.            (never NO, No, #)
  rates      KES/m³, kWh/m³, KES/No., KES/kWh
  distance   m / km;  time  days, hours;  share  %
Labels, reports, KPI definitions and imports go through normalize(); the same rules are in frontend/src/units.ts."""
import re

M3, KES, KWH, NO = "m³", "KES", "kWh", "No."

_PARTS = [(re.compile(r"^(kshs?\.?|kes)$", re.I), KES), (re.compile(r"^(m3|m\^3|cu\.? ?m|cubic met(re|er)s?)$", re.I), M3),
          (re.compile(r"^kwh$", re.I), KWH), (re.compile(r"^(no\.?|nos\.?|#|number)$", re.I), NO),
          (re.compile(r"^days?$", re.I), "days"), (re.compile(r"^(hours?|hrs?)$", re.I), "hours")]


def _one(p: str) -> str:
    s = p.strip()
    for rx, out in _PARTS:
        if rx.match(s):
            return out
    return s


def normalize(unit: str | None) -> str | None:
    """'Ksh/M3' -> 'KES/m³', 'KWH' -> 'kWh', 'No' -> 'No.'; anything else is kept as written."""
    if unit is None:
        return None
    u = str(unit).strip()
    if not u:
        return u
    return "/".join(_one(p) for p in u.split("/"))


def label(text: str) -> str:
    """User-facing text: '... (m3)' -> '... (m³)', 'Ksh 500' -> 'KES 500'."""
    t = re.sub(r"(?<![A-Za-z0-9_])[mM]3(?![A-Za-z0-9_])", M3, text)
    return re.sub(r"(?<![A-Za-z])(Kshs?\.?|KSh)(?![A-Za-z])", KES, t)
