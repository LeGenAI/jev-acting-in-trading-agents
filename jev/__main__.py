"""Run both paper examples without accounts, keys, hosted inference or a broker."""

from datetime import datetime, timedelta, timezone

from . import etf, events
from .cycle import ReviewState, plan_and_check, run_cycle
from .replay import buy_value

NOW = datetime(2026, 1, 5, 15, 30, tzinfo=timezone.utc)


def mild_reply(request):
    """Synthetic answer to the six real questions built in guard.py.

    A low pause score makes the example interesting. The index title still
    cannot resolve the filing, so code must refer it to the second reviewer.
    """
    answers = {}
    for field, q in request["questions"].items():
        if q["type"] == "noul":
            answers[field] = dict(
                type="noul",
                noul={"pause_buying": 0.02, "not_pause_buying": 0.98, "exit_position": 0.01}[field],
            )
        elif q["type"] == "choice":
            answers[field] = dict(
                type="choice", choice="routine_report", probabilities={"routine_report": 1.0}
            )
        else:
            answers[field] = dict(type="score", score=0.0)
    return dict(
        response=dict(answers=answers, model="synthetic"),
        transport=dict(ok=True, latency_ms=0, model_used="synthetic"),
    )


def scenario():
    """An invented portfolio with USD 200 equity and all prices set to USD 10.

    These quantities give target gaps of 4.31, 14.22, 62.44 and 52.98.
    Dividing by a USD 10 ticket limit produces 1, 2, 7 and 6 tickets.
    This construction illustrates the priority effect without disclosing
    the account's positions or pretending to reproduce its market prices.
    """
    weights = {"ANT": 0.10, "NASA": 0.20, "QQQ": 0.40, "SPCX": 0.30}
    positions = {"ANT": 1.569, "NASA": 2.578, "QQQ": 1.756, "SPCX": 0.702}
    book = dict(positions=positions, cash_in=66.05, cash_out=0.0)
    limits = dict(
        total_cap_usd=200.0,
        rebalance_band=0.025,
        min_order_usd=1.0,
        max_order_usd=10.0,
        max_orders_per_cycle=6,
        max_orders_per_week=12,
        price_max_age_hours=1,
    )
    quotes = {s: dict(price=10.0, timestamp=NOW.isoformat()) for s in weights}
    portfolio = dict(targets=weights, book=book, limits=limits)
    raw = {
        "ANT": dict(
            entity="Illustrative issuer",
            own_ticker=True,
            filings=[
                dict(
                    form="8-K",
                    items=["8.01"],
                    accepted=NOW.isoformat(),
                    accession="fictional",
                    description="",
                    url=None,
                )
            ],
        )
    }
    filings, _ = events.build_events(raw, NOW - timedelta(days=1), NOW)
    return portfolio, quotes, filings


def demo():
    stats = etf.evaluate()
    print("Archived ETF answers, Tables 2 to 4")
    print(
        f"  Components {stats['component']}/32   Joint {stats['joint']}/8   "
        f"Code {stats['composed']}/8   Jev given labels {stats['labels_only']}/8"
    )
    print(
        f"  Routing  text {stats['text']}/28   numerical {stats['numeric']}/20   "
        f"hybrid {stats['hybrid']}/48"
    )
    print(
        f"  Fields   {stats['accepted']}/608 accepted   {stats['retained_errors']} retained errors"
    )
    print("\nSynthetic filing and allocation, Figure 4 mechanism")
    portfolio, quotes, filings = scenario()
    state = ReviewState()

    # The examples reuse the initial book. Even a confirmed ticket is only
    # logged to memory. This is a one-step intervention without any fills.
    def cycle(batch):
        return run_cycle(
            state,
            batch,
            mild_reply,
            portfolio,
            quotes,
            NOW,
            prior_buys=7,
            window_open=True,
            consent=True,
        )

    referral = cycle(filings)
    print("  First decision", referral["events"][0]["action"], referral["events"][0]["why"])
    held = cycle([])

    def warn(message):
        print("  Warning", message)
        return True

    state.clear("ANT", "Simulated review completed.", warn)
    released = cycle([])
    inputs = dict(
        **portfolio, prices={s: q["price"] for s, q in quotes.items()}, actions=released["actions"]
    )
    last = plan_and_check(inputs, 7, NOW, quotes=quotes, window_open=True, move_last="ANT")
    for label, case in [("Hold", held), ("Released", released), ("ANT last", last)]:
        order = " ".join(t["symbol"] for t in case["approved"])
        print(f"  {label:10} {order:26} USD {buy_value(case['approved']):.2f}")
    print("  No fills simulated. No trades submitted.")


if __name__ == "__main__":
    demo()
