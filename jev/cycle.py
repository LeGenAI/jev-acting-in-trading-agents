"""Offline orchestration of the decision steps in Sections 5 through 9.

Read this file first. Prices and account constraints are already in memory.
The caller supplies a function returning Jev's typed reply, possibly a fixture.
Every decision has an explanation that can be inspected without a network.
"""

from dataclasses import dataclass, field
from datetime import datetime
from collections.abc import Callable
from copy import deepcopy

from . import guard, planner, risk, stops
from .dispatch import Registry


@dataclass
class ReviewState:
    """A review can span many cycles, including cycles without new filings."""

    holds: dict = field(default_factory=dict)
    reviewed: dict = field(default_factory=dict)
    history: list = field(default_factory=list)

    def clear(self, symbol: str, verdict: str, warn: Callable[[str], bool]) -> None:
        """Represent an explicit System 2 decision in this simulation only.

        Clearing a hold permits a future planner to consider a buy. It does
        not create a ticket. Acceptance of a warning is not a read receipt.
        """
        if not verdict.strip():
            raise ValueError("supply the reviewer's rationale")
        previous = deepcopy(self.holds[symbol])
        message = f"{symbol} may be eligible for purchases in the next cycle."
        notified = warn(message)
        self.history.append(dict(step="warning", symbol=symbol, accepted=notified))

        # A new filing could arrive during the warning. Never use a verdict
        # on the original filing to clear a replacement restriction.
        if self.holds.get(symbol) != previous:
            raise RuntimeError("filing changed during review")
        self.reviewed[previous["event_id"]] = verdict
        del self.holds[symbol]
        self.history.append(dict(step="clear", symbol=symbol, verdict=verdict))


def screen(
    state: ReviewState,
    filings: list[dict],
    targets: dict,
    answer: Callable,
    now: datetime,
    restricted=(),
    stop_actions=None,
) -> dict:
    """Apply filing, reviewer, broker and stop decisions in deployment order."""
    rows = []
    for event in filings:
        if event["id"] in state.reviewed:
            # A repeat of the reviewed document is not a new finding.
            rows.append(
                dict(
                    symbol=event["symbol"],
                    event_id=event["id"],
                    action="normal",
                    why=state.reviewed[event["id"]],
                )
            )
        else:
            rows.append(guard.judge(event, targets, answer))

    # A pause lasts one cycle. Escalations and exits leave a durable reason
    # for the next review. Repeated alerts do not restart the hold clock.
    actions = guard.symbol_actions(rows, list(targets))
    for row in rows:
        if row["action"] in ("escalate", "exit"):
            state.holds.setdefault(
                row["symbol"], dict(event_id=row["event_id"], why=row["why"], since=now.isoformat())
            )

    for symbol in targets:
        if symbol not in actions:
            actions[symbol] = "pause"
        if actions[symbol] == "normal" and symbol in state.holds:
            actions[symbol] = "hold"
        if actions[symbol] == "normal" and symbol in restricted:
            actions[symbol] = "restricted"

    # A stop can change the visible action to stopped. Retaining the prior
    # action and elapsed hours is essential for reconstructing Figure 3.
    return dict(
        events=rows,
        before_stop=actions,
        actions=stops.overlay(actions, stop_actions or {}),
        hold_hours={
            s: (now - datetime.fromisoformat(h["since"])).total_seconds() / 3600
            for s, h in state.holds.items()
        },
    )


def plan_and_check(
    inputs: dict,
    prior_buys: int,
    now: datetime,
    *,
    window_open: bool,
    quotes: dict,
    buying_power=None,
    broker_qty=None,
    frozen=None,
    kill=False,
    move_last=None,
) -> dict:
    """Run one independent decision. No fills propagate into another replay.

    Planning uses scalar prices and the portfolio. Risk separately checks
    timestamps, the market calendar and remaining capacity. move_last is a
    research intervention used only in the third row of Figure 4.
    """
    plan = planner.plan_orders(**inputs)
    tickets = plan["tickets"]
    if move_last is not None:
        # Stable sorting moves a single symbol's buys behind other candidates.
        # Sells remain first. Prices, order sizes and funding stay unchanged.
        tickets = sorted(tickets, key=lambda t: t["side"] == "BUY" and t["symbol"] == move_last)
    proposed = [dict(t, client_order_id=f"example-{i}") for i, t in enumerate(tickets)]
    result = risk.check_orders(
        proposed,
        mode="live",
        book=inputs["book"],
        prices=quotes,
        targets=inputs["targets"],
        limits=inputs["limits"],
        actions=inputs["actions"],
        frozen=frozen,
        orders_last_7d=prior_buys,
        window_open=window_open,
        buying_power_usd=buying_power,
        broker_qty=broker_qty,
        now=now,
        sells_exempt=True,
        kill=kill,
    )
    return dict(planned=proposed, notes=plan["notes"], **result)


def run_cycle(
    state: ReviewState,
    filings: list[dict],
    answer: Callable,
    portfolio: dict,
    quotes: dict,
    now: datetime,
    *,
    prior_buys: int,
    window_open: bool,
    consent=False,
    restricted=(),
    stop_actions=None,
    buying_power=None,
    broker_qty=None,
    frozen=None,
    kill=False,
) -> dict:
    """Compose the agent in memory. Only explicitly confirmed tickets are recorded."""
    evidence = screen(state, filings, portfolio["targets"], answer, now, restricted, stop_actions)
    prices = {s: q["price"] for s, q in quotes.items()}
    inputs = dict(**portfolio, prices=prices, actions=evidence["actions"])
    result = plan_and_check(
        inputs,
        prior_buys,
        now,
        window_open=window_open,
        quotes=quotes,
        buying_power=buying_power,
        broker_qty=broker_qty,
        frozen=frozen,
        kill=kill,
    )

    # The string "live" selects the strict consent branch of the original
    # registry. Its destination in this package is always a Python list.
    gate = Registry({}, mode="live", dry_run=False)
    approved = result["approved"]
    gate.bind(approved)
    if approved:
        gate.confirm(approved, consent)
        if consent is True:
            for ticket in approved:
                gate.record(ticket, "live")
    return dict(**evidence, **result, recorded=gate.calls)
