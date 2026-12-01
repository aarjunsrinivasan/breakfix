"""Airline policy rules the gateway enforces or reports to customer-service agents.

Source: the airline agent policy (tau2-bench ``policy.md``): checked-bag allowance by
membership tier and cabin, and the facts that decide whether a booking can be cancelled.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

# The airline runs on naive US Eastern time (fixed UTC-5). Policy "now":
EASTERN = timezone(timedelta(hours=-5), "EST")
NOW = datetime(2024, 5, 15, 15, 0, 0)
CANCEL_WINDOW_HOURS = 24
BAG_FEE = 50
INSURANCE_FEE = 30

# Free checked bags per passenger, by membership tier and cabin.
FREE_BAGS: dict[str, dict[str, int]] = {
    "regular": {"basic_economy": 0, "economy": 1, "business": 2},
    "silver": {"basic_economy": 1, "economy": 2, "business": 3},
    "gold": {"basic_economy": 2, "economy": 3, "business": 4},
}


class PolicyError(ValueError):
    """A request the airline policy does not allow."""


def free_bags_per_passenger(membership: str, cabin: str) -> int:
    tier = FREE_BAGS.get(membership, FREE_BAGS["regular"])
    return tier[cabin]


def check_bag_allowance(
    membership: str, cabin: str, passengers: int, total_baggages: int, nonfree_baggages: int
) -> None:
    if nonfree_baggages < 0 or nonfree_baggages > total_baggages:
        raise PolicyError("nonfree_baggages must be between 0 and total_baggages")
    allowed = free_bags_per_passenger(membership, cabin) * passengers
    free_requested = total_baggages - nonfree_baggages
    if free_requested > allowed:
        raise PolicyError(
            f"Free bag allowance exceeded: {free_requested} free bags requested, {allowed} "
            f"allowed for a {membership} member in {cabin} with {passengers} passenger(s)"
        )


def parse_created_at(value: str) -> datetime:
    """Booking timestamp as naive Eastern time."""
    return datetime.strptime(value[:19], "%Y-%m-%dT%H:%M:%S")


def hours_since_booking(created_at: str, now: datetime = NOW) -> float:
    return round((now - parse_created_at(created_at)).total_seconds() / 3600, 2)


def cancellation_facts(
    reservation: dict[str, Any], flight_statuses: list[str], now: datetime = NOW
) -> dict[str, Any]:
    """The facts the cancellation policy depends on. The cancellation *reason* (and so
    whether insurance covers it) is the customer-service agent's call, not ours."""
    hours = hours_since_booking(reservation["created_at"], now)
    within_24h = 0 <= hours < CANCEL_WINDOW_HOURS
    any_flown = any(s in ("flying", "landed") for s in flight_statuses)
    airline_cancelled = any(s == "cancelled" for s in flight_statuses)
    business = reservation["cabin"] == "business"
    return {
        "reservation_id": reservation["reservation_id"],
        "hours_since_booking": hours,
        "within_24h": within_24h,
        "business": business,
        "airline_cancelled_flight": airline_cancelled,
        "insurance": reservation["insurance"] == "yes",
        "any_segment_flown": any_flown,
        "cancellable_without_reason": not any_flown
        and (within_24h or business or airline_cancelled),
    }
