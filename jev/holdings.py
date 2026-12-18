"""Jev holdings reader for Section 6. Work on CSV lines supplied by the caller.

The original experiment read each fund from disk and looked up its total
holding count in a reference table. Here both are explicit inputs. Give
only candidate pair keys, never the ground-truth issuer labels.
"""

from __future__ import annotations
import csv
import itertools
import re

PMAX_GATE, MERGE_P, APART_P, GAP_MAX = 0.733, 0.7, 0.3, 0.25
STOP = {
    "INC",
    "CORP",
    "CORPORATION",
    "LTD",
    "PLC",
    "CO",
    "CLASS",
    "CL",
    "THE",
    "SA",
    "AG",
    "NV",
    "SE",
    "AB",
    "ASA",
    "LIMITED",
    "COMPANY",
    "AND",
    "OF",
    "ORD",
    "SHS",
    "ADR",
    "COM",
    "NEW",
    "SPA",
    "SACA",
    "INTL",
}
UNITS = {
    "percent_sign": "Percentages written with a % sign, e.g. 39.45%.",
    "fraction": "Fractions of 1, e.g. 0.1814 means 18.14% of the fund.",
    "percent_number": "Percentages written as plain numbers without a % sign, e.g. 8.09 means 8.09%.",
}
KINDS = {
    "spacex": "Exposure to SpaceX (Space Exploration Technologies Corp): its listed shares (ticker SPCX) or a "
    "pre-IPO vehicle that holds SpaceX.",
    "other_company": "Shares or another security of any other company.",
    "cash_like": "Cash, a currency balance, a money-market or government-obligations fund held as cash, or other "
    "assets and liabilities (net).",
    "not_a_holding": "Not a holding at all: a title, a column header, a date stamp or a note.",
}
LETTERS = [chr(65 + i) for i in range(26)]


def rev(d: dict) -> dict:
    return dict(reversed(list(d.items())))


def split(line: str) -> list[str]:
    return next(csv.reader([line]))


def words(name: str) -> set[str]:
    return {w for w in re.findall(r"[A-Z0-9]+", name.upper()) if len(w) >= 3 and w not in STOP}


def candidate_pairs(records: list[dict]) -> list[dict]:
    rows = [r for r in records if r["name"]]
    out = []
    for a, b in itertools.combinations(rows, 2):
        wa, wb = words(a["name"]), words(b["name"])
        prefix = any(
            len(x) >= 5 and len(y) > len(x) and y.startswith(x) for x in wa | wb for y in wa | wb
        )
        if wa & wb or prefix:
            # Candidate generation must not consult the answer-key alias table.
            out.append({"a": a["n"], "b": b["n"], "text_a": a["text"], "text_b": b["text"]})
    return out


# ---------- questions ----------
def col_options(header: list[str]) -> dict:
    opts = {
        f"col_{LETTERS[i]}": (
            f'Column {LETTERS[i]}, header "{h}".' if h else f"Column {LETTERS[i]} (blank header)."
        )
        for i, h in enumerate(header)
    }
    return opts | {"none": "No column holds this."}


def layout_questions(lines: list[str], header: list[str]) -> dict:
    lines3 = {f"line_{i + 1}": f"Line {i + 1}: `{lines[i][:80]}`" for i in range(3)}
    cols = col_options(header)
    base = {
        "header_line": ("Which line of `file_text` holds the column headers?", lines3),
        "ticker_col": ("Which column holds each holding's exchange ticker symbol?", cols),
        "name_col": (
            "Which column holds each holding's company or security name? Answer none if the file has no "
            "name column.",
            cols,
        ),
        "weight_col": (
            "Which column holds each holding's weight in the fund, i.e. its share of the fund's net assets "
            "(not a price, a share count or a market value)?",
            cols,
        ),
        "weight_unit": (
            "Look at the values in the weight column (each holding's share of the fund's net assets). "
            "How are they written?",
            UNITS,
        ),
        "flag_col": (
            "Which column, if any, is a flag column that marks cash or money-market lines? A name column "
            "does not count; answer none if there is no such flag column.",
            cols,
        ),
    }
    q = {}
    for k, (ins, opts) in base.items():
        q[k] = {"type": "choice", "instructions": ins, "criteria": opts}
        q[k + "_rev"] = {"type": "choice", "instructions": ins, "criteria": rev(opts)}
    return q


def line_questions(rows: list[dict]) -> dict:
    q = {}
    for r in rows:
        ins = f"What does this line of `file_text` hold? Line {r['n']}: `{r['text']}`"
        q[f"line_{r['n']:03d}"] = {"type": "choice", "instructions": ins, "criteria": KINDS}
        q[f"line_{r['n']:03d}_rev"] = {
            "type": "choice",
            "instructions": ins,
            "criteria": rev(KINDS),
        }
    return q


SAME = (
    "give exposure to the same underlying company (for example two listings or share classes of one company, or "
    "a vehicle that holds that company's shares)"
)


def pair_questions(pairs: list[dict]) -> dict:
    q = {}
    for p in pairs:
        both = f"Line {p['a']}: `{p['text_a']}` Line {p['b']}: `{p['text_b']}`"
        k = f"pair_{p['a']:03d}_{p['b']:03d}"
        q[k] = {
            "type": "noul",
            "instructions": f"Do these two lines of `file_text` {SAME}? {both}",
            "criteria": {"true": "Yes, the same company.", "false": "No, two different companies."},
        }
        q[k + "_not"] = {
            "type": "noul",
            "instructions": f"Is it NOT the case that these two lines of `file_text` {SAME}? {both}",
            "criteria": {
                "true": "It is not the case: two different companies.",
                "false": "It is the case: the same company.",
            },
        }
    return q


def choice(a: dict, k: str) -> tuple[str | None, float]:
    x = a.get(k) or {}
    p = x.get("probabilities") or {}
    return x.get("choice"), (max(p.values()) if p else 0.0)


def gated_choice(a: dict, k: str) -> tuple[str | None, bool, float]:
    c, pm = choice(a, k)
    c_rev, _ = choice(a, k + "_rev")
    return c, (c is not None and pm >= PMAX_GATE and c == c_rev), pm


def pair_call(a: dict, k: str) -> tuple[str, float | None]:
    p, pn = (a.get(k) or {}).get("noul"), (a.get(k + "_not") or {}).get("noul")
    if (
        not isinstance(p, (int, float))
        or not isinstance(pn, (int, float))
        or abs(p + pn - 1) > GAP_MAX
    ):
        return "escalate", p
    return ("merge" if p >= MERGE_P else "apart" if p <= APART_P else "escalate"), p


def parse_weight(cell: str, unit: str) -> float | None:
    s = cell.replace("%", "").replace(",", "").replace("$", "").strip()
    try:
        v = float(s)
    except ValueError:
        return None
    return v * 100 if unit == "fraction" else v


def read_holdings(
    lines: list[str],
    reported_count: int,
    a: dict,
    pair_keys: list[str],
    review: dict,
    gate: bool = True,
) -> dict:
    """Read one original file with Jev's layout, line kinds and merges; code validates and computes."""
    esc = []

    # Record every referral, even if an explicit reviewer override exists.
    # The original experiment keeps the top choice when no override is given.
    def pick(k: str) -> str | None:
        ch, ok, _ = gated_choice(a, k)
        if gate and not ok:
            esc.append(k)
            ch = review.get(k, ch)
        return ch

    lay = {
        k: pick(k) for k in ("header_line", "ticker_col", "name_col", "weight_col", "weight_unit")
    }
    if (
        None in (lay["header_line"], lay["weight_col"], lay["weight_unit"])
        or lay["weight_col"] == "none"
    ):
        return {"status": "no layout", "escalated": esc}
    h = int(lay["header_line"].split("_")[1])
    idx = lambda col: (
        None if col in (None, "none") else LETTERS.index(col.split("_")[1])
    )  # noqa: E731
    wi, ti, ni = idx(lay["weight_col"]), idx(lay["ticker_col"]), idx(lay["name_col"])
    holdings, kinds = [], {}
    for n, ln in enumerate(lines[h:], start=h + 1):
        k = f"line_{n:03d}"
        kind = pick(k) if gate else choice(a, k)[0]
        kinds[n] = kind
        if kind in ("spacex", "other_company"):
            cells = split(ln)
            holdings.append(
                {
                    "n": n,
                    "kind": kind,
                    "w": parse_weight(cells[wi], lay["weight_unit"]) if wi < len(cells) else None,
                    "ticker": (
                        cells[ti].strip().upper() if ti is not None and ti < len(cells) else ""
                    ),
                    "name": cells[ni].strip() if ni is not None and ni < len(cells) else "",
                }
            )
    parsed = [x for x in holdings if x["w"] is not None]
    total = sum(x["w"] for x in parsed)
    # A top-N extract may sum to less than 90%. Excessive totals still
    # indicate a bad column or unit even when only part of a fund is listed.
    partial = len(holdings) < 0.8 * reported_count
    valid = (
        bool(holdings)
        and len(parsed) >= 0.9 * len(holdings)
        and (total <= 105 if partial else 90 <= total <= 105)
    )
    if gate and not valid:
        return {
            "status": f"validation failed (sum {total:.1f}%)",
            "escalated": esc + ["whole file"],
        }
    # companies: SpaceX lines are one company; Jev-merged pairs are one company; otherwise one line = one company
    parent = {x["n"]: x["n"] for x in parsed}

    # Use connected components so two links A-B and B-C consolidate all
    # three rows before summing weights, without counting B twice.
    def find(x: int) -> int:
        while parent[x] != x:
            x = parent[x]
        return x

    spx = [x["n"] for x in parsed if x["kind"] == "spacex"]
    for x in spx[1:]:
        parent[find(x)] = find(spx[0])
    for k in pair_keys:
        na, nb = int(k.split("_")[1]), int(k.split("_")[2])
        if na not in parent or nb not in parent:
            continue
        call, p = pair_call(a, k)
        if not gate:
            call = "merge" if isinstance(p, (int, float)) and p > 0.5 else "apart"
        elif call == "escalate":
            esc.append(k)
            call = review.get(k, "apart")
        if call == "merge":
            parent[find(nb)] = find(na)
    groups: dict[int, list[dict]] = {}
    for x in parsed:
        groups.setdefault(find(x["n"]), []).append(x)
    comp, names = {}, {}
    for g in groups.values():
        key = (
            "SPCX"
            if any(x["kind"] == "spacex" for x in g)
            else min((x["ticker"] or x["name"] for x in g), key=len)
        )
        comp[key] = round(comp.get(key, 0.0) + sum(x["w"] for x in g), 4)
        names.setdefault(key, set()).update(
            " ".join(x["name"].upper().split()) for x in g if x["name"]
        )
    return {
        "status": "ok" if valid else f"unvalidated (sum {total:.1f}%)",
        "escalated": esc,
        "holdings": comp,
        "names": names,
    }
