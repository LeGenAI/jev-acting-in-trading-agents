"""Accounting functions for a managed portfolio, isolated from broker balances.

A book stores share counts separately from contributed capital. Gains and losses
change market value even when no money enters or leaves the account. A candidate
ticket or an approval alone must never be booked as a fill.
"""

EPS = 1e-9


def new_book() -> dict:
    return {
        "positions": {},
        "cost": {},
        "cash_in": 0.0,
        "cash_out": 0.0,
        "fees": 0.0,
        "realized": 0.0,
        "n_fills": 0,
        "income": 0.0,
        "income_by_symbol": {},
    }


def net_invested(book: dict) -> float:
    """Net contributions are purchases less proceeds and credited income."""
    return round(book["cash_in"] - book["cash_out"] - book.get("income", 0.0), 6)


def market_value(book: dict, prices: dict[str, float]) -> dict[str, float]:
    return {s: q * prices[s] for s, q in book["positions"].items() if q > EPS and s in prices}


def apply_fill(book: dict, fill: dict) -> dict:
    """fill: {symbol, side, quantity, amount (filled $), commission, tax}. Returns the book (mutated)."""
    s, q, amt = fill["symbol"], float(fill["quantity"]), float(fill["amount"])
    fee = float(fill.get("commission") or 0) + float(fill.get("tax") or 0)
    pos, cost = book["positions"].get(s, 0.0), book["cost"].get(s, 0.0)
    # For a sale, remove the proportional cost basis before computing realized gain.
    if fill["side"] == "BUY":
        book["positions"][s] = pos + q
        book["cost"][s] = cost + amt
        book["cash_in"] += amt + fee
    else:
        q = min(q, pos)
        avg = cost / pos if pos > EPS else 0.0
        book["realized"] += amt - avg * q - fee
        book["cost"][s] = max(cost - avg * q, 0.0)
        book["positions"][s] = pos - q
        book["cash_out"] += amt - fee
        if book["positions"][s] <= EPS:
            book["positions"].pop(s)
            book["cost"].pop(s, None)
    book["fees"] += fee
    book["n_fills"] += 1
    return book
