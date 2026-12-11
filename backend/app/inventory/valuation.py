"""The two costing methods, with no database: what an issue costs and what is left.

  FIFO  stock is a queue of receipt layers; an issue takes from the oldest first, at each layer's own cost.
  WAC   one running average per store and item: an issue goes out at value / quantity; a receipt re-averages.

Every value is in cents and nothing is lost to rounding: a layer (or the whole balance) taken out to the last unit gives exactly
what is left of its value, so the stores ledger always adds up to the ledger to the cent. replay() runs a whole history under
either method (the hand-worked examples, and the revaluation when the method changes at a year start).
"""
from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

CENT = Decimal("0.01")
IN_KINDS = ("TAKE_ON", "RECEIPT", "DIRECT", "RETURN", "TRANSFER_IN")


def _c(x) -> Decimal:
    return Decimal(str(x)).quantize(CENT, ROUND_HALF_UP)


def take_fifo(layers: list[dict], qty: Decimal) -> tuple[Decimal, list[dict]]:
    """layers: [{id?, qty_left, value_left}] oldest first (changed in place). Returns (cost, slices taken [{id, qty, value}])."""
    need, cost, slices = Decimal(qty), Decimal(0), []
    for l in layers:
        if need <= 0:
            break
        left = Decimal(l["qty_left"])
        if left <= 0:
            continue
        t = min(left, need)
        v = Decimal(l["value_left"]) if t == left else _c(Decimal(l["value_left"]) * t / left)
        l["qty_left"], l["value_left"] = left - t, Decimal(l["value_left"]) - v
        need -= t
        cost += v
        slices.append({"id": l.get("id"), "qty": t, "value": v})
    if need > 0:
        raise ValueError(f"short by {need}")
    return cost, slices


def take_wac(qty_on_hand: Decimal, value: Decimal, qty: Decimal) -> Decimal:
    qty_on_hand, value, qty = Decimal(qty_on_hand), Decimal(value), Decimal(qty)
    if qty > qty_on_hand:
        raise ValueError(f"short by {qty - qty_on_hand}")
    return value if qty == qty_on_hand else _c(value * qty / qty_on_hand)


def replay(moves: list[dict], method: str) -> dict:
    """moves in order: {kind, qty (+ in / - out), value (for an in), on_date?}. REVALUE lines are ignored (they come from earlier
    method changes). Returns {qty, value, layers [{qty_left, value_left, unit_cost, received_on}], costs [cost of each out]}."""
    layers: list[dict] = []
    qty, value, costs = Decimal(0), Decimal(0), []
    for m in moves:
        k, mq = m["kind"], Decimal(str(m["qty"]))
        if k == "REVALUE" or mq == 0:
            continue
        if mq > 0:
            v = _c(m["value"])
            layers.append({"qty_left": mq, "value_left": v, "received_on": m.get("on_date"), "unit_cost": (v / mq) if mq else Decimal(0)})
            qty, value = qty + mq, value + v
            continue
        out = -mq
        if method == "FIFO":
            cost, _ = take_fifo(layers, out)
        else:
            cost = take_wac(qty, value, out)
            take_fifo(layers, out)              # the layers only age the stock under the average
        qty, value = qty - out, value - cost
        costs.append(cost)
    layers = [l for l in layers if l["qty_left"] > 0]
    if method == "WAC":
        spread(layers, value)
    return {"qty": qty, "value": value, "layers": layers, "costs": costs}


def spread(layers: list[dict], value: Decimal) -> None:
    """Under the average every unit carries the same cost: give the layers that value (the last one takes the rounding)."""
    total = sum((Decimal(l["qty_left"]) for l in layers), Decimal(0))
    left = Decimal(value)
    for i, l in enumerate(layers):
        v = left if i == len(layers) - 1 else _c(Decimal(value) * Decimal(l["qty_left"]) / total)
        l["value_left"], left = v, left - v
        l["unit_cost"] = (v / Decimal(l["qty_left"])) if Decimal(l["qty_left"]) else Decimal(0)
