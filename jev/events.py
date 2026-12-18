"""Translate normalized filing metadata into typed event inputs.

The input batch is already filtered to the desired period. Routine forms
are counted separately. A cluster of Form 144 notices becomes one event,
so it cannot acquire extra voting weight simply by producing more rows.
"""

from datetime import datetime

ROUTINE = {
    "3",
    "3/A",
    "4",
    "4/A",
    "5",
    "5/A",
    "13F-HR",
    "NPORT-P",
    "NPORT-EX",
    "N-PX",
    "40-17G",
    "N-CEN",
    "N-CSR",
    "N-CSRS",
    "10-Q",
    "10-Q/A",
    "10-K",
    "10-K/A",
    "S-8",
    "S-8 POS",
    "CERT",
    "EFFECT",
    "SCHEDULE 13G",
    "SCHEDULE 13G/A",
    "SC 13G",
    "SC 13G/A",
    "ARS",
    "DEF 14A",
    "DEFA14A",
    "PX14A6G",
    "24F-2NT",
    "485BPOS",
    "485APOS",
    "485BXT",
    "497K",
    "497J",
    "N-30B-2",
    "SD",
    "11-K",
    "CORRESP",
    "UPLOAD",
    "FWP",
}
SUPPLY = ("424B", "S-1", "S-3", "F-1", "F-3")
EXIT_FORMS = {"25", "25-NSE", "15-12B", "15-12G", "15-15D", "N-8F"}
PAUSE_ITEMS = {"1.03", "1.05", "3.01", "4.02"}
EXIT_ITEMS = {"1.03", "3.01"}
# Item headings such as Other Events are insufficient to clear a filing.
# Keep the unread flag even when a model assigns little risk to the title.
UNREAD_ITEMS = {"1.01", "2.03", "3.02", "5.01", "7.01", "8.01"}
UNREAD_FORMS = {"497", "425", "SC 13D", "SCHEDULE 13D", "8-K/A"}
ITEMS = {
    "1.01": "Entry into a Material Definitive Agreement",
    "1.02": "Termination of a Material Definitive Agreement",
    "1.03": "Bankruptcy or Receivership",
    "1.05": "Material Cybersecurity Incidents",
    "2.01": "Completion of Acquisition or Disposition of Assets",
    "2.02": "Results of Operations and Financial Condition",
    "2.03": "Creation of a Direct Financial Obligation",
    "2.04": "Triggering Events That Accelerate or Increase a Direct Financial Obligation",
    "2.05": "Costs Associated with Exit or Disposal Activities",
    "2.06": "Material Impairments",
    "3.01": "Notice of Delisting or Failure to Satisfy a Continued Listing Rule; Transfer of Listing",
    "3.02": "Unregistered Sales of Equity Securities",
    "3.03": "Material Modification to Rights of Security Holders",
    "4.01": "Changes in Registrant's Certifying Accountant",
    "4.02": "Non-Reliance on Previously Issued Financial Statements or a Related Audit Report",
    "5.01": "Changes in Control of Registrant",
    "5.02": "Departure or Appointment of Directors or Certain Officers; Compensatory Arrangements",
    "5.03": "Amendments to Articles of Incorporation or Bylaws",
    "5.07": "Submission of Matters to a Vote of Security Holders",
    "7.01": "Regulation FD Disclosure",
    "8.01": "Other Events",
    "9.01": "Financial Statements and Exhibits",
}
FORMS = {
    "8-K": "Current report of material events",
    "8-K/A": "Amended current report",
    "424B": "Prospectus for a securities offering",
    "S-1": "Registration statement for an offering or resale of shares",
    "S-3": "Shelf registration for an offering or resale of shares",
    "144": "Notice of proposed insider sale",
    "25": "Notice of delisting",
    "25-NSE": "Exchange notice of delisting",
    "15-12B": "Termination of registration",
    "15-12G": "Termination of registration",
    "N-8F": "Application to deregister an investment company (fund closure)",
    "497": "Fund prospectus supplement or amendment",
    "SC 13D": "Ownership report by an active holder of 5% or more",
    "SCHEDULE 13D": "Ownership report by an active holder of 5% or more",
    "425": "Merger or acquisition communication",
}


def _form_desc(form: str) -> str:
    for k in sorted(FORMS, key=len, reverse=True):
        if form == k or form.startswith(k):
            return FORMS[k]
    return "SEC filing"


def classify(form: str, items: list[str]) -> dict:
    # The deterministic flags remain available even if inference fails.
    supply = form.startswith(SUPPLY)
    exit_form = form in EXIT_FORMS
    return {
        "routine": form in ROUTINE,
        "pause_rule": supply or exit_form or bool(PAUSE_ITEMS & set(items)),
        "exit_rule": exit_form or bool(EXIT_ITEMS & set(items)),
        "supply": supply,
        "content_unread": form in UNREAD_FORMS or bool(UNREAD_ITEMS & set(items)),
    }


def build_events(raw: dict, since: datetime, until: datetime) -> tuple[list[dict], list[dict]]:
    """-> (events for Jev, routine filings skipped). One event per non-routine filing, plus one Form 144 summary."""
    events, skipped = [], []
    for sym, d in raw.items():
        who = (
            f"{d['entity']} (ticker {sym})"
            if d["own_ticker"]
            else f"{d['entity']} (the trust that issues {sym} among other funds)"
        )
        n144 = 0
        for f in d["filings"]:
            c = classify(f["form"], f["items"])
            if f["form"] == "144":
                n144 += 1
                continue
            if c["routine"]:
                skipped.append({"symbol": sym, "form": f["form"], "accepted": f["accepted"]})
                continue
            items = "; ".join(f"{i} {ITEMS.get(i, 'item')}" for i in f["items"] if i != "9.01")
            text = (
                f"SEC filing {f['form']} ({_form_desc(f['form'])}) by {who}, accepted {f['accepted'][:10]}."
                + (f" Items reported: {items}." if items else "")
                + (f" Document description: {f['description']}." if f["description"] else "")
            )
            events.append(
                {
                    "id": f"{sym}:{f['accession']}",
                    "symbol": sym,
                    "form": f["form"],
                    "items": f["items"],
                    "accepted": f["accepted"],
                    "url": f["url"],
                    "text": text,
                    **c,
                }
            )
        if n144:
            bucket = (
                "a few (1 to 3)"
                if n144 <= 3
                else ("many (4 to 10)" if n144 <= 10 else "very many (more than 10)")
            )
            events.append(
                {
                    "id": f"{sym}:144:{until:%Y%m%d}",
                    "symbol": sym,
                    "form": "144",
                    "items": [],
                    "count": n144,
                    "accepted": until.isoformat(),
                    "url": None,
                    "text": f"Insider sale notices (SEC Form 144, proposed sales of restricted or control shares) for {who}: "
                    f"{bucket} filed between {since:%Y-%m-%d} and {until:%Y-%m-%d}.",
                    "routine": False,
                    "pause_rule": n144 >= 4,
                    "exit_rule": False,
                    "supply": n144 >= 4,
                    "content_unread": False,
                }
            )
    return events, skipped
