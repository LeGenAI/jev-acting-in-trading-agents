"""Replay paired decisions from the optional paper supplement.

Run python3 -m jev.replay PATH_TO_ANC/replay_inputs.json to use the
reduced managed portfolios. Those inputs are separate from this repository.
The default demo in jev.__main__ uses a synthetic allocation instead.
"""

from datetime import datetime
import json
from pathlib import Path
import sys

from .cycle import plan_and_check


def project(tickets):
    """The archive retains economic fields and vetoes, without real identifiers."""
    return [
        [
            t["symbol"],
            t["side"],
            t["amount_usd"] if t["side"] == "BUY" else t["quantity"],
            t.get("veto", ""),
        ]
        for t in tickets
    ]


def buy_value(tickets):
    """Sum in integer cents to avoid displaying floating point noise."""
    return sum(round(t["amount_usd"] * 100) for t in tickets if t["side"] == "BUY") / 100


def paired_case(row):
    """Fix every observed input except the held symbol's action."""
    x = row["inputs"]
    symbol = row["symbol"]
    if x["actions"].get(symbol) != "hold":
        raise ValueError("intervention requires a recorded filing hold")
    released = dict(x, actions={**x["actions"], symbol: "normal"})
    # The reduced record contains only cases that already passed freshness
    # and market-hours checks. Rebuild the reference time without broker data.
    now = datetime.fromisoformat(row["kst"])
    quotes = {s: dict(price=p, timestamp=now.isoformat()) for s, p in x["prices"].items()}

    def decide(inputs, n, last=None):
        return plan_and_check(
            inputs,
            n,
            now,
            window_open=True,
            quotes=quotes,
            broker_qty=x["book"]["positions"],
            move_last=last,
        )

    low, high = row["band"]
    outcomes = []
    for n in range(low, high + 1):
        # Some previous buys were close to the seven-day boundary. Keep
        # only counts consistent with all three recorded ticket lists.
        baseline = decide(x, n)
        if project(baseline["planned"]) != row["planned"]:
            raise ValueError("planner no longer matches the archive")
        if (
            project(baseline["approved"]) != row["approved"]
            or project(baseline["rejected"]) != row["vetoed"]
        ):
            continue
        alt = decide(released, n)
        ordered = decide(released, n, symbol)
        outcomes.append(
            dict(
                changed=project(alt["planned"]) != row["planned"],
                alternative=project(alt["approved"]),
                rejected=project(alt["rejected"]),
                moved_last=project(ordered["approved"]),
                totals=[buy_value(a["approved"]) for a in [baseline, alt, ordered]],
            )
        )

    if not outcomes or any(r != outcomes[0] for r in outcomes[1:]):
        raise ValueError("no unique result across consistent rolling counts")
    return outcomes[0]


def run(path: Path):
    rows = json.loads(path.read_text(encoding="utf-8"))
    results = [paired_case(row) for row in rows]
    return {"paired": len(results), "changed": [r for r in results if r["changed"]]}


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python3 -m jev.replay PATH_TO_ANC/replay_inputs.json")
    print(json.dumps(run(Path(sys.argv[1])), indent=2))
