"""One-use batch validation with an in-memory destination.

The four Registry methods come from the deployment. The small wrapper at
the end substitutes for schema validation, external tracing and broker I/O.
Each cycle receives a new registry. It offers no cross-process guarantee.
"""

from __future__ import annotations
import json
from .risk import approval_id


class Registry:
    def __init__(self, impl: dict, *, mode: str | None = None, dry_run: bool = True):
        self.impl, self.calls = impl, []
        self._mode, self._dry_run = mode, dry_run
        self._batch: dict[str, str] | None = None
        self._consented = mode == "paper"
        self.active_tool = None

    @staticmethod
    def _snapshot(tickets: list[dict]) -> dict[str, str]:
        # Store independent values even if a caller later edits a ticket in place.
        batch = {}
        for t in tickets:
            key = t.get("approval_id")
            if key != approval_id(t) or key in batch:
                raise PermissionError("invalid or duplicate risk approval")
            batch[key] = json.dumps(t, sort_keys=True, allow_nan=False)
        return batch

    def _check_batch(self, tickets: list[dict]) -> None:
        if not self._batch or list(self._snapshot(tickets).items()) != list(self._batch.items()):
            raise PermissionError("confirmation must cover the exact risk-approved batch")

    def _consume(self, args: dict) -> None:
        if self._dry_run or args["mode"] != self._mode or not self._consented:
            raise PermissionError(
                "broker dispatch requires an authorized non-dry cycle in the same mode"
            )
        key = args["approval_id"]
        if not self._batch or key != next(iter(self._batch)):
            raise PermissionError("unknown, out-of-sequence or already used risk approval")
        if self._snapshot([args["ticket"]]) != {key: self._batch[key]}:
            raise PermissionError("ticket differs from risk approval")
        # A failed send can have an unknown outcome. Only broker reconciliation may resolve it.
        del self._batch[key]

    def bind(self, approved: list[dict]) -> None:
        """Bind this cycle to the risk-approved sequence exactly once."""
        if self._batch is not None:
            raise PermissionError("batch already issued")
        self._batch = self._snapshot(approved)

    def confirm(self, tickets: list[dict], consent: bool) -> None:
        """An explicit simulated decision must cover the same ordered list."""
        if self._mode != "live" or self._dry_run or self._consented:
            raise PermissionError("unexpected confirmation")
        self._check_batch(tickets)
        self._consented = consent is True
        if not self._consented:
            self._batch.clear()

    def record(self, ticket: dict, mode: str) -> None:
        """Consume the next approval before writing a copy to the local list."""
        self._consume(dict(ticket=ticket, mode=mode, approval_id=ticket["approval_id"]))
        self.calls.append(dict(ticket))
