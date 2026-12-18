"""Two order planners used by JEV. Both are pure functions.

The basic policy issues at most one buy per symbol. A rebalance band
selects the two-way policy used in Figure 4. Both work in dollars for
buys and shares for sells. Only the risk gate may approve a candidate.
"""

from __future__ import annotations

import math

from .ledger import EPS, market_value, net_invested


def floor_cents(x: float) -> float:
    return math.floor(x * 100 + 1e-6) / 100


def pieces(amount: float, max_order: float, min_order: float) -> list[float]:
    """Split a dollar amount into equal orders of at most max_order, none below min_order."""
    amount = floor_cents(amount)
    if amount < min_order - 1e-9:
        return []
    # Equal pieces keep the residual from becoming a tiny final ticket.
    # Floor every piece so the sum cannot exceed the requested amount.
    k = math.ceil(amount / max_order - 1e-9)
    piece = floor_cents(amount / k)
    return [piece] * k if piece >= min_order - 1e-9 else []


def plan_view_rebalance(
    book: dict,
    prices: dict[str, float],
    targets: dict[str, float],
    limits: dict,
    actions: dict[str, str],
) -> dict:
    """Sell excess weight, reserve cash for stops and split candidate purchases.

    Equity here is market value plus unused capital. Holds can suppress buys
    without suppressing sales. A trailing stop also takes its target allocation
    out of the available budget, even after a previous cycle sold its shares.
    """
    band = float(limits["rebalance_band"])
    mv = market_value(book, prices)
    value = sum(mv.values())
    tickets, notes, sold, exited = [], [], {}, set()
    stopped = {s for s in targets if actions.get(s) == "stopped"}

    def sell(s, q, reason):
        q = min(q, book["positions"][s])
        tickets.append(
            {
                "symbol": s,
                "side": "SELL",
                "quantity": round(q, 6),
                "est_usd": round(q * prices[s], 4),
                "reason": reason,
            }
        )
        sold[s] = sold.get(s, 0.0) + q * prices[s]

    for s in sorted(set(book["positions"]) | set(targets)):
        if book["positions"].get(s, 0) <= EPS or s not in prices:
            continue
        if s not in targets:
            sell(s, book["positions"][s], "no longer in the user's targets")
            exited.add(s)
        elif actions.get(s) == "exit":
            sell(s, book["positions"][s], "exit: System 1 / hard rule names an exit fact")
            exited.add(s)
        elif s in stopped:
            q = book["positions"][s]
            k = max(1, math.ceil(q * prices[s] / limits["max_order_usd"] - 1e-9))
            for i in range(k):
                sell(
                    s,
                    q / k if i < k - 1 else q - (k - 1) * round(q / k, 6),
                    "stop: trailing stop, out (stops.py)",
                )
            exited.add(s)

    room = max(limits["total_cap_usd"] - net_invested(book), 0.0)
    e = value + room
    reserve = sum(targets[s] for s in stopped) * e  # the stopped symbols' share, kept as cash
    stop_cash = sum(sold.get(s, 0.0) for s in stopped)
    w = {s: (mv.get(s, 0.0) / e if e > 0 else 0.0) for s in targets}
    off = max((abs(w[s] - targets[s]) for s in targets if s not in stopped), default=0.0)
    for s in sorted(stopped):
        notes.append(f"{s}: out (trailing stop); its {targets[s]:.1%} share is kept as cash")
    if e <= 0 or (off <= band + 1e-12 and room + stop_cash - reserve < limits["min_order_usd"]):
        if not tickets:
            notes.append(f"every weight within {band:.1%} of its target: no rebalance")
        return {
            "tickets": tickets,
            "value": round(value, 4),
            "net_invested": round(net_invested(book), 4),
            "room": round(room, 4),
            "sell_proceeds_est": round(sum(sold.values()), 4),
            "notes": notes,
            "rule": f"view rebalance band {band:.1%}",
        }

    for s in sorted(targets):
        if s in exited:
            continue
        for a in pieces(
            mv.get(s, 0.0) - targets[s] * e, limits["max_order_usd"], limits["min_order_usd"]
        ):
            sell(s, a / prices[s], f"rebalance: weight {w[s]:.1%} > target {targets[s]:.1%}")

    budget = max(room + sum(sold.values()) - reserve, 0.0)
    # A stopped symbol is left out here whether or not it still held anything this cycle: its share is already taken
    # out of the budget by `reserve`. Counting it in `need` as well (as the code did until 2026-11-25, once the symbol
    # had been sold out in an earlier cycle) scaled the other symbols' buys down a second time.
    buyers = [s for s in targets if s not in exited and s not in stopped]
    after = {s: mv.get(s, 0.0) - sold.get(s, 0.0) for s in buyers}
    need = {s: max(targets[s] * e - after[s], 0.0) for s in buyers}
    for s, n in need.items():
        if actions.get(s) != "normal" and n >= limits["min_order_usd"]:
            notes.append(f"{s}: ${n:.2f} not bought ({actions.get(s, 'missing')})")
    # Held symbols still contribute to demand. Their unspent allocation
    # is not redistributed when the next loop skips their tickets.
    total_need = sum(need.values())
    scale = min(1.0, budget / total_need) if total_need > EPS else 0.0
    # Figure 4. Sort only here, before the sequential gate consumes slots.
    # The same target weights can therefore yield different approved baskets
    # if one restriction changes which symbol appears first.
    for s in sorted(need):
        if actions.get(s) != "normal":
            continue
        ps = pieces(need[s] * scale, limits["max_order_usd"], limits["min_order_usd"])
        for a in ps:
            tickets.append(
                {
                    "symbol": s,
                    "side": "BUY",
                    "amount_usd": a,
                    "est_usd": a,
                    "reason": f"to target {targets[s]:.1%} (weight {w[s]:.1%})",
                }
            )
        if not ps and need[s] * scale > 0.005:
            notes.append(
                f"{s}: ${need[s] * scale:.2f} below minimum order ${limits['min_order_usd']:.2f}"
            )
    return {
        "tickets": tickets,
        "value": round(value, 4),
        "net_invested": round(net_invested(book), 4),
        "room": round(room, 4),
        "sell_proceeds_est": round(sum(sold.values()), 4),
        "notes": notes,
        "rule": f"view rebalance band {band:.1%}",
    }


def plan_orders(
    book: dict,
    prices: dict[str, float],
    targets: dict[str, float],
    limits: dict,
    actions: dict[str, str],
) -> dict:
    """actions[symbol] in {normal, pause, escalate, hold, exit}; only `normal` may buy."""
    if limits.get("rebalance_band") is not None:
        return plan_view_rebalance(book, prices, targets, limits, actions)
    mv = market_value(book, prices)
    value = sum(mv.values())
    tickets, notes = [], []
    proceeds = 0.0
    sold: dict[str, float] = {}  # symbol -> dollars sold this cycle
    exited = set()

    for s in sorted(targets):
        if actions.get(s) == "exit" and book["positions"].get(s, 0) > EPS:
            q = book["positions"][s]
            tickets.append(
                {
                    "symbol": s,
                    "side": "SELL",
                    "quantity": round(q, 6),
                    "est_usd": round(q * prices[s], 4),
                    "reason": "exit: System 1 / hard rule names an exit fact",
                }
            )
            proceeds += q * prices[s]
            sold[s] = q * prices[s]
            exited.add(s)

    for s in sorted(book["positions"]):
        if s not in targets and book["positions"][s] > EPS and s in prices:
            q = book["positions"][s]
            tickets.append(
                {
                    "symbol": s,
                    "side": "SELL",
                    "quantity": round(q, 6),
                    "est_usd": round(q * prices[s], 4),
                    "reason": "no longer in the user's targets",
                }
            )
            proceeds += q * prices[s]
            sold[s] = q * prices[s]
            exited.add(s)

    room = max(limits["total_cap_usd"] - net_invested(book), 0.0)
    # In the basic policy, rebalance only after exhausting the cash budget.
    if room + proceeds < limits["min_order_usd"] and value > 0:
        for s in sorted(targets):
            if s in sold or s not in mv:
                continue
            w = mv[s] / value
            excess = mv[s] - targets[s] * value
            if w > targets[s] + limits["drift_band"] and excess >= limits["min_order_usd"]:
                q = min(excess / prices[s], book["positions"][s])
                tickets.append(
                    {
                        "symbol": s,
                        "side": "SELL",
                        "quantity": round(q, 6),
                        "est_usd": round(q * prices[s], 4),
                        "reason": f"rebalance: weight {w:.0%} > target {targets[s]:.0%} + band",
                    }
                )
                proceeds += q * prices[s]
                sold[s] = q * prices[s]

    budget = room + proceeds
    after = {s: v - sold.get(s, 0.0) for s, v in mv.items() if s not in exited}
    total = sum(after.values()) + budget
    need = {s: max(targets[s] * total - after.get(s, 0.0), 0.0) for s in targets if s not in sold}
    buyable = {s: n for s, n in need.items() if actions.get(s) == "normal" and n > 0}
    for s in need:
        if s not in buyable and need[s] >= limits["min_order_usd"]:
            notes.append(f"{s}: ${need[s]:.2f} not bought ({actions.get(s, 'missing')})")
    scale = min(1.0, budget / sum(buyable.values())) if buyable else 0.0
    for s in sorted(buyable):
        amt = floor_cents(min(buyable[s] * scale, limits["max_order_usd"]))
        if amt >= limits["min_order_usd"]:
            tickets.append(
                {
                    "symbol": s,
                    "side": "BUY",
                    "amount_usd": amt,
                    "est_usd": amt,
                    "reason": f"to target {targets[s]:.0%}",
                }
            )
        elif buyable[s] * scale > 0.005:
            notes.append(
                f"{s}: ${buyable[s] * scale:.2f} below minimum order ${limits['min_order_usd']:.2f}"
            )
    return {
        "tickets": tickets,
        "value": round(value, 4),
        "net_invested": round(net_invested(book), 4),
        "room": round(room, 4),
        "sell_proceeds_est": round(proceeds, 4),
        "notes": notes,
    }
