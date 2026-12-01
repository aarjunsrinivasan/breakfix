"""Fault-injection registry for the passenger service system (PSS) mock.

Each fault models a *realistic upstream release* (pricing service migration, loyalty
platform migration, timestamp normalisation) that exposes a latent defect in the airline
gateway. Faults are toggled through the admin-only ``/__faults`` endpoint, which agents
have no credentials for. They must diagnose from symptoms, logs, traces and the API.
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
    # What the upstream vendor published about the change (served by GET /v1/meta).
    release_note: str = ""


CATALOG: dict[str, FaultSpec] = {
    f.id: f
    for f in [
        FaultSpec(
            "fares_minor_units",
            "Pricing service v2: inventory prices are returned in minor currency units (cents)",
            release_note=(
                "inventory 2.0: fare amounts are now integers in minor currency units; "
                "see the price_unit field on each flight date"
            ),
        ),
        FaultSpec(
            "loyalty_tier_codes_v2",
            "Loyalty platform migration: membership tiers are returned as upper-case codes",
            release_note="loyalty 3.0: membership is returned as an upper-case tier code",
        ),
        FaultSpec(
            "booking_timestamps_utc",
            "Timestamp normalisation: reservation created_at is returned in UTC (ISO 8601, Z)",
            release_note=(
                "reservations 1.6: created_at is now ISO 8601 in UTC with a 'Z' suffix "
                "(previously naive Eastern time)"
            ),
        ),
    ]
}


class FaultRegistry:
    def __init__(self) -> None:
        self._active: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()

    def enable(self, fault_id: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        if fault_id not in CATALOG:
            raise KeyError(fault_id)
        merged = {**CATALOG[fault_id].defaults, **(params or {})}
        with self._lock:
            self._active[fault_id] = merged
        return merged

    def disable(self, fault_id: str) -> None:
        with self._lock:
            self._active.pop(fault_id, None)

    def reset(self) -> None:
        with self._lock:
            self._active.clear()

    def is_on(self, fault_id: str) -> bool:
        return fault_id in self._active

    def snapshot(self) -> dict[str, dict[str, Any]]:
        return {k: dict(v) for k, v in self._active.items()}
