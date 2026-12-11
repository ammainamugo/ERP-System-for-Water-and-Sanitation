"""One "waiting for me" inbox across every approval in the register (v4.19).

Each owning package registers a provider per register key (@inbox.provider("refund")). A provider returns the items waiting
for that approval, whoever may decide them:

    {"ref": …, "title": …, "amount": …, "maker": …, "since": datetime, "path": "/cis/refunds", "level": 1, "needed": 1,
     "given_by": [users who gave earlier levels], "excluded": [others who may not approve], "count": n (a group of items, e.g. readings), "checked": True (the provider
     already applied its own rules for this user, e.g. the reading or integrity level matrices), "detail": "…"}

The engine applies the same rules to every item: the approval right (own or delegated), the two-person rule (maker, and a
delegate of the maker), levels already given, the chain's roles for the next level, and marks SLA overdue items and those that
need a password confirmation. A provider that fails is reported, never breaks the inbox.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Callable

from . import chains, delegation, directory
from .registry import AREAS, BY_KEY
from .service import _has, pending, same_person

log = logging.getLogger(__name__)
PROVIDERS: dict[str, Callable[[dict], list[dict]]] = {}


def provider(key: str):
    if key not in BY_KEY:
        raise KeyError(f"{key} is not in the approvals register")

    def deco(fn):
        PROVIDERS[key] = fn
        return fn
    return deco


def _aware(v):
    if v is None:
        return None
    if isinstance(v, datetime):
        return v if v.tzinfo else v.replace(tzinfo=timezone.utc)
    try:
        d = datetime.fromisoformat(str(v))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def collect(username: str, rights: dict | None = None, profile: str | None = None, only: str | None = None) -> dict:
    me = directory.user(username) or {}
    if rights is None:
        rights, _ = delegation.effective(username, me.get("rights") or {})
    profile = profile if profile is not None else me.get("profile")
    own_rights = me.get("rights") or {}
    dls = delegation.active_to(username)
    ctx = {"user": username, "rights": rights, "profile": profile, "delegations": dls}
    now = datetime.now(timezone.utc)
    cache: dict = {}
    mine, waiting_others, errors = [], [], []
    for key, fn in PROVIDERS.items():
        if only and key != only:
            continue
        entry = BY_KEY[key]
        try:
            rows = fn(ctx) or []
        except Exception as e:  # noqa: BLE001 - one module's problem must not hide the rest of the inbox
            log.exception("approvals inbox provider %s", key)
            errors.append({"key": key, "label": entry.label, "error": str(e)[:200]})
            continue
        for it in rows:
            lkind = it.get("levels_kind") or entry.levels or key
            amount = it.get("amount")
            ch = chains.chain(lkind, amount, cache)
            if "level" not in it and entry.levels:          # flows on the shared service: the levels given so far
                steps = pending(lkind, it.get("ref"))
                it["level"], it["given_by"] = len(steps) + 1, [x["by_user"] for x in steps]
            level = int(it.get("level") or 1)
            needed = max(int(it.get("needed") or ch["levels"]), level)
            since = _aware(it.get("since"))
            item = {"key": key, "label": entry.label, "area": entry.area, "area_label": AREAS.get(entry.area, entry.area),
                    "ref": str(it.get("ref")), "title": it.get("title"), "amount": amount, "maker": it.get("maker"),
                    "since": since, "path": it.get("path"), "level": level, "needed": needed, "count": it.get("count"),
                    "detail": it.get("detail"), "given_by": it.get("given_by") or [], "sla_hours": ch["sla_hours"],
                    "due": _aware(it.get("due")) or (since + timedelta(hours=ch["sla_hours"]) if since and ch["sla_hours"] else None),
                    "step_up": ch["step_up"], "band": ch["band"]}
            item["overdue"] = bool(it["overdue"]) if it.get("overdue") is not None else bool(item["due"] and item["due"] < now)
            # what I asked for: shown under "sent by me", with who it waits for
            if (it.get("maker") and same_person(it["maker"], username)) or any(same_person(x, username) for x in (it.get("excluded") or [])):
                item["waiting_for"] = chains.roles_for(lkind, level, ch) or [f"anyone with {entry.right[0]}:{entry.right[1]}"]
                waiting_others.append(item)
                continue
            if not it.get("checked") and not _has(rights, entry.right):
                continue
            if it.get("maker") and delegation.from_to(it["maker"], username, key):
                continue
            if any(same_person(g, username) for g in item["given_by"]):
                continue
            allowed = chains.roles_for(lkind, level, ch)
            on_behalf = None
            if allowed and (profile or "") not in allowed:
                dl = next((d for d in dls if delegation.covers(d, key)
                           and ((directory.user(d["from_user"]) or {}).get("profile") or "") in allowed), None)
                if not dl:
                    continue
                on_behalf = dl["from_user"]
            if on_behalf is None and not it.get("checked") and not _has(own_rights, entry.right):
                dl = next((d for d in dls if delegation.covers(d, key)
                           and _has((directory.user(d["from_user"]) or {}).get("rights"), entry.right)), None)
                on_behalf = dl["from_user"] if dl else None
            item["on_behalf_of"] = on_behalf
            mine.append(item)
    far = datetime.max.replace(tzinfo=timezone.utc)
    mine.sort(key=lambda x: (not x["overdue"], x["due"] or far, x["since"] or far))
    waiting_others.sort(key=lambda x: (x["since"] or far))
    by_area: dict[str, int] = {}
    for x in mine:
        by_area[x["area_label"]] = by_area.get(x["area_label"], 0) + int(x["count"] or 1)
    return {"items": mine, "sent_by_me": waiting_others, "errors": errors,
            "total": sum(int(x["count"] or 1) for x in mine), "overdue": sum(int(x["count"] or 1) for x in mine if x["overdue"]),
            "by_area": by_area, "delegated_to_me": [delegation._view(d) for d in dls],
            "covered": sorted(PROVIDERS), "not_covered": [{"key": a.key, "label": a.label} for a in BY_KEY.values() if a.key not in PROVIDERS]}


def count(username: str, rights: dict | None = None, profile: str | None = None) -> dict:
    c = collect(username, rights, profile)
    return {"total": c["total"], "overdue": c["overdue"]}
