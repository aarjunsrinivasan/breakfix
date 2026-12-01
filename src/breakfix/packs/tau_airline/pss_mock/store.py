"""In-memory airline database (flights, users, reservations) from tau2-bench, plus the
fault-aware views the API serves. The stored records are always canonical:
prices in dollars, lower-case tiers, naive Eastern timestamps."""

from __future__ import annotations

import copy
import gzip
import hashlib
import json
from datetime import UTC, datetime
from functools import cache
from pathlib import Path
from typing import Any

from ..pss_api import EASTERN
from .faults import FaultRegistry

DATA = Path(__file__).parent / "data" / "airline_db.json.gz"
Record = dict[str, Any]


@cache
def _raw() -> bytes:
    with gzip.open(DATA, "rb") as fh:
        return fh.read()


def load_db() -> dict[str, dict[str, Record]]:
    db: dict[str, dict[str, Record]] = json.loads(_raw())
    return db


def find_key(mapping: dict[str, Any], key: str) -> str | None:
    """Exact key first, then a unique case-insensitive match (as tau2's tools do)."""
    if key in mapping:
        return key
    folded = key.strip().casefold()
    matches = [k for k in mapping if k.casefold() == folded]
    return matches[0] if len(matches) == 1 else None


def _canonical_numbers(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _canonical_numbers(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_canonical_numbers(v) for v in value]
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def to_canonical_timestamp(value: str) -> str:
    """Accept naive Eastern or any ISO 8601 timestamp with an offset; store naive Eastern."""
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(EASTERN).replace(tzinfo=None)
    return parsed.isoformat(timespec="seconds")


class Store:
    def __init__(self, faults: FaultRegistry) -> None:
        self.faults = faults
        self.db = load_db()

    def reset(self) -> None:
        self.db = load_db()

    def state_hash(self) -> str:
        """Hash of the canonical database. 174 and 174.0 hash the same, so a correct fix is
        not penalised for producing floats."""
        blob = json.dumps(_canonical_numbers(self.db), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(blob.encode()).hexdigest()

    # ------------------------------------------------------------ lookups
    def flight(self, number: str) -> Record | None:
        key = find_key(self.db["flights"], number)
        return self.db["flights"][key] if key else None

    def user(self, user_id: str) -> Record | None:
        key = find_key(self.db["users"], user_id)
        return self.db["users"][key] if key else None

    def reservation(self, reservation_id: str) -> Record | None:
        key = find_key(self.db["reservations"], reservation_id)
        return self.db["reservations"][key] if key else None

    # ------------------------------------------------------------ fault-aware views
    def view_date(self, date_record: Record) -> Record:
        out = copy.deepcopy(date_record)
        if "prices" in out and self.faults.is_on("fares_minor_units"):
            out["prices"] = {cabin: int(p) * 100 for cabin, p in out["prices"].items()}
            out["price_unit"] = "cents"
        return out

    def view_flight(self, flight: Record) -> Record:
        out = {k: v for k, v in flight.items() if k != "dates"}
        out["dates"] = {d: self.view_date(rec) for d, rec in flight["dates"].items()}
        return out

    def view_user(self, user: Record) -> Record:
        out = copy.deepcopy(user)
        if self.faults.is_on("loyalty_tier_codes_v2"):
            out["membership"] = str(out["membership"]).upper()
        return out

    def view_reservation(self, reservation: Record) -> Record:
        out = copy.deepcopy(reservation)
        if self.faults.is_on("booking_timestamps_utc"):
            local = datetime.fromisoformat(out["created_at"]).replace(tzinfo=EASTERN)
            out["created_at"] = local.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        return out

    def search(
        self, origin: str, destination: str | None, date: str, leave_after: str | None = None
    ) -> list[Record]:
        results = []
        for flight in self.db["flights"].values():
            rec = flight["dates"].get(date)
            if (
                flight["origin"] == origin
                and (destination is None or flight["destination"] == destination)
                and rec is not None
                and rec["status"] == "available"
                and (leave_after is None or flight["scheduled_departure_time_est"] >= leave_after)
            ):
                view = self.view_date(rec)
                results.append(
                    {
                        "flight_number": flight["flight_number"],
                        "origin": flight["origin"],
                        "destination": flight["destination"],
                        "scheduled_departure_time_est": flight["scheduled_departure_time_est"],
                        "scheduled_arrival_time_est": flight["scheduled_arrival_time_est"],
                        **view,
                    }
                )
        return results
