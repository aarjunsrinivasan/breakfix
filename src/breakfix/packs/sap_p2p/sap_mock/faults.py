"""Fault-injection registry for the SAP mock.

Each fault models a *realistic environmental change* (Basis config change, security
hardening, API upgrade, degraded backend, bad master data) that exposes a latent defect in
the app under test. Faults are toggled through the admin-only ``/__faults`` endpoint, which
agents have no credentials for - they must diagnose from symptoms, logs and traces.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class FaultSpec:
    id: str
    summary: str
    defaults: dict[str, Any] = field(default_factory=dict)


CATALOG: dict[str, FaultSpec] = {
    f.id: f
    for f in [
        FaultSpec(
            "csrf_session_timeout",
            "Gateway session/CSRF token lifetime shortened (Basis change)",
            {"ttl_seconds": 2},
        ),
        FaultSpec(
            "strict_scope_enforcement",
            "Security hardening rollout: the stock API now requires its own OAuth scope",
        ),
        FaultSpec(
            "server_page_cap",
            "Gateway max page size lowered (server-driven paging kicks in)",
            {"page_cap": 5},
        ),
        FaultSpec(
            "gr_entry_unit_each",
            "Warehouse scanners post goods receipts in base unit (EA) instead of order unit",
        ),
        FaultSpec(
            "po_api_v2_field_rename",
            "PO API upgraded: A_PurchaseOrderItem.NetPriceAmount renamed to NetAmount",
        ),
        FaultSpec(
            "stock_api_degraded",
            "Stock service degraded: slow responses and intermittent 503s",
            {"latency_ms": 800, "fail_pattern": [True, True, False]},
        ),
    ]
}


class FaultRegistry:
    def __init__(self) -> None:
        self._active: dict[str, dict[str, Any]] = {}
        self._counters: dict[str, int] = {}
        self._lock = threading.Lock()

    def enable(self, fault_id: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        if fault_id not in CATALOG:
            raise KeyError(fault_id)
        merged = {**CATALOG[fault_id].defaults, **(params or {})}
        with self._lock:
            self._active[fault_id] = merged
            self._counters[fault_id] = 0
        return merged

    def disable(self, fault_id: str) -> None:
        with self._lock:
            self._active.pop(fault_id, None)

    def reset(self) -> None:
        with self._lock:
            self._active.clear()
            self._counters.clear()

    def is_on(self, fault_id: str) -> bool:
        return fault_id in self._active

    def params(self, fault_id: str) -> dict[str, Any]:
        return dict(self._active.get(fault_id, {}))

    def tick(self, fault_id: str) -> int:
        """Return the 0-based call counter for a fault and increment it (deterministic chaos)."""
        with self._lock:
            n = self._counters.get(fault_id, 0)
            self._counters[fault_id] = n + 1
            return n

    def snapshot(self) -> dict[str, dict[str, Any]]:
        return {k: dict(v) for k, v in self._active.items()}
