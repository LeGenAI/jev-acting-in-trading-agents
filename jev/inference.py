"""The original Jev fallback policy with an injectable transport.

The callback takes the question body, requested model and remaining seconds.
For success it returns ok, response and latency_ms. For failure it returns
ok=False, status, capacity and latency_ms. The result can be fed directly
to guard.judge via functools.partial(send, attempt=your_callback).

This package includes no HTTP client. The archived model names identify
the deployment configuration at the study cutoff.
"""

import time

DEADLINE_S = 3.0
FALLBACK_MODEL = "typesafe/jev-1.13"


def send(body: dict, attempt, clock=time.monotonic) -> dict:
    """SEND with fallback, inside one deadline: the newest model first; if it is at capacity (429/5xx/timeout),
    the fallback model with whatever time is left. Any other error stops at once. The attempt callback owns all I/O.
    """
    # Deduct time spent on the first attempt. A fallback does not receive
    # another full deadline. Skip it when less than 200 ms remain.
    t0, tries = clock(), []
    for i, model in enumerate((body["model"], FALLBACK_MODEL)):
        left = DEADLINE_S - (clock() - t0)
        if left < 0.2:
            break
        a = attempt(body, model, left)
        tries.append(
            {
                "model": model,
                "ok": a["ok"],
                "status": a.get("status"),
                "latency_ms": a["latency_ms"],
            }
        )
        if a["ok"]:
            tr = {
                "ok": True,
                "latency_ms": int((clock() - t0) * 1000),
                "model_used": model,
                "fallback": i > 0,
                "attempts": tries,
            }
            return {"response": a["response"], "transport": tr}
        if not a["capacity"]:
            break
    last = tries[-1] if tries else {}
    return {
        "response": None,
        "transport": {
            "ok": False,
            "latency_ms": int((clock() - t0) * 1000),
            "model_used": None,
            "fallback": len(tries) > 1,
            "attempts": tries,
            "error": f"no model answered (last status {last.get('status')})",
        },
    }
