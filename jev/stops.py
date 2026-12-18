"""Trailing stop state transitions used by the allocation-aware planner.

An exit tracks the trough from which a later rebound is measured.
A rebound can undo the stop while a filing restriction remains in force.
Volatility is supplied by the caller. No market data is fetched here.
"""

from datetime import datetime
import math
from .ledger import EPS


def step(
    state: dict,
    symbols,
    prices: dict[str, float],
    held: dict[str, float],
    sig: dict[str, dict],
    now: datetime,
    p: dict,
    check: bool,
) -> tuple[dict[str, str], dict, list[dict]]:
    """-> (actions {symbol: 'stopped'} for symbols that are out, new state, events). Pure. With check=False (outside
    the order window, or no price) the state is unchanged and only an `out` symbol is reported."""
    new, acts, events = {}, {}, []
    t = now.isoformat(timespec="seconds")
    for s in sorted(symbols):
        r = dict(state.get(s) or {"mode": "in"})
        px, sg = prices.get(s), (sig.get(s) or {}).get("sigma")
        if check and px is not None and px > 0:
            if r["mode"] == "in":
                if held.get(s, 0.0) <= EPS:
                    r = {"mode": "in"}  # nothing held: no peak to trail
                else:
                    if px >= r.get("peak", 0.0):
                        r.update(peak=px, peak_utc=t)
                    # Thresholds are in log-return units, hence exp(k * sigma).
                    if sg is not None and px <= r["peak"] * math.exp(-p["k_exit"] * sg):
                        ev = {
                            "symbol": s,
                            "event": "stop_out",
                            "price": px,
                            "peak": r["peak"],
                            "sigma": sg,
                            "level": r["peak"] * math.exp(-p["k_exit"] * sg),
                            "t": t,
                        }
                        events.append(ev)
                        r = {
                            "mode": "out",
                            "trough": px,
                            "trough_utc": t,
                            "since": t,
                            "exit_price": px,
                            "peak_at_exit": ev["peak"],
                            "sigma_at_exit": sg,
                        }
            else:
                # Stay out while volatility is unavailable. Only a measured
                # rebound transitions the state back to in.
                if px <= r["trough"]:
                    r.update(trough=px, trough_utc=t)
                if sg is not None and px >= r["trough"] * math.exp(p["k_reentry"] * sg):
                    events.append(
                        {
                            "symbol": s,
                            "event": "reentry",
                            "price": px,
                            "trough": r["trough"],
                            "sigma": sg,
                            "level": r["trough"] * math.exp(p["k_reentry"] * sg),
                            "t": t,
                        }
                    )
                    r = {"mode": "in", "peak": px, "peak_utc": t, "since": t}
        if r["mode"] == "out":
            acts[s] = "stopped"
        new[s] = r
    return acts, new, events


def overlay(guard_actions: dict[str, str], stop_actions: dict[str, str]) -> dict[str, str]:
    """A guardrail exit still wins; otherwise a symbol that is out is `stopped` (sold, its share kept as cash)."""
    return {
        s: (a if a == "exit" or s not in stop_actions else stop_actions[s])
        for s, a in guard_actions.items()
    }
