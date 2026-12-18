"""Independent order checks from the revised deployment.

The original file-based purchase stop is an explicit argument here. The
mode string selects calendar checks only. This module has no connection
to a broker. It returns both sides of the decision for later comparison.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone

from .ledger import EPS, net_invested


def approval_id(ticket: dict) -> str:
    # Consistency digest only. Consent and single use are checked separately
    # by the dispatch registry against the entire approved ticket.
    core = {
        k: ticket[k]
        for k in ("symbol", "side", "amount_usd", "quantity", "client_order_id")
        if k in ticket
    }
    return hashlib.sha256(json.dumps(core, sort_keys=True).encode()).hexdigest()[:16]


def _age_hours(ts: str | None, now: datetime) -> float:
    if not ts:
        return float("inf")
    t = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    return (now - t).total_seconds() / 3600


def check_orders(
    tickets: list[dict],
    *,
    mode: str,
    book: dict,
    prices: dict[str, dict],
    targets: dict[str, float],
    limits: dict,
    actions: dict[str, str],
    frozen: dict | None,
    orders_last_7d: int,
    window_open: bool | None = None,
    buying_power_usd: float | None = None,
    broker_qty: dict[str, float] | None = None,
    now: datetime | None = None,
    sells_exempt: bool = False,
    kill: bool = False,
) -> dict:
    """Visit candidates in order. Rejections do not consume purchase capacity.

    The planner enforces intent. This second check uses actual eligible cash,
    time, holdings and prior order count. The historical caller passes live as
    a mode label and exempts sales from both count limits. Each input list
    comes from the planner, which bounds aggregate sales by existing inventory.
    """
    now = now or datetime.now(timezone.utc)
    approved, rejected = [], []
    spent, n = 0.0, 0
    bp = buying_power_usd

    def reject(t, why):
        rejected.append({**t, "veto": why})

    for t in tickets:
        s = t["symbol"]
        if frozen:
            reject(t, f"frozen: {frozen.get('reason')}")
            continue
        if s not in targets and not (t["side"] == "SELL" and book["positions"].get(s, 0) > EPS):
            reject(t, "symbol not in the user's targets")
            continue
        # n counts newly approved tickets. The historical count excludes
        # this batch, so add n before comparing against the rolling limit.
        counted = not (sells_exempt and t["side"] == "SELL")
        if counted and (
            n >= limits["max_orders_per_cycle"]
            or orders_last_7d + n >= limits["max_orders_per_week"]
        ):
            reject(t, "order count limit")
            continue
        if mode == "live" and window_open is not True:
            reject(t, "outside the amount/fractional order window (regular open .. close - 1h)")
            continue
        p = prices.get(s) or {}
        if _age_hours(p.get("timestamp"), now) > limits["price_max_age_hours"]:
            reject(t, f"stale or missing price ({p.get('timestamp')})")
            continue
        if t["side"] == "SELL":
            # The smaller position protects shares outside the managed allocation.
            held = book["positions"].get(s, 0.0)
            if broker_qty is not None:
                held = min(held, broker_qty.get(s, 0.0))
            q = min(float(t["quantity"]), held)
            if q <= EPS:
                reject(t, "nothing to sell")
                continue
            out = {**t, "quantity": round(q, 6)}
            if bp is not None:
                bp += q * p["price"]
        else:
            if kill:
                reject(t, "purchase stop enabled")
                continue
            # An absent symbol is not authorization. This was the one
            # additional test beyond the 28 cells in Table 5.
            if actions.get(s) != "normal":
                reject(t, f"guardrail action {actions.get(s, 'missing')}")
                continue
            amt = float(t["amount_usd"])
            room = limits["total_cap_usd"] - net_invested(book) - spent
            # Reserve earlier approvals before sizing the next candidate.
            # The per-ticket ceiling, net cap and cash are distinct limits.
            amt = min(amt, limits["max_order_usd"], room, bp if bp is not None else amt)
            amt = int(amt * 100 + 1e-6) / 100
            if amt < limits["min_order_usd"]:
                reject(t, f"no room within cap/limits (would be ${amt:.2f})")
                continue
            out = {**t, "amount_usd": amt, "est_usd": amt}
            if amt < float(t["amount_usd"]) - 1e-9:
                out["clamped_from"] = t["amount_usd"]
            spent += amt
            if bp is not None:
                bp -= amt
        out["approval_id"] = approval_id(out)
        approved.append(out)
        n += counted
    return {"approved": approved, "rejected": rejected, "kill": kill}


def orders_last_7d(
    orders_log: list[dict], now: datetime | None = None, buys_only: bool = False
) -> int:
    """Orders placed in the last 7 days. `buys_only` goes with check_orders(sells_exempt=True)."""
    now = now or datetime.now(timezone.utc)
    cut = now - timedelta(days=7)
    return sum(
        datetime.fromisoformat(o["t"]) >= cut and not (buys_only and o.get("side") == "SELL")
        for o in orders_log
    )
