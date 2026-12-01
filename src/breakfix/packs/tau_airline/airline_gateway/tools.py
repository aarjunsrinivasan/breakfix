"""Reservation tools for customer-service agents, backed by the PSS.

Semantics follow the tau2-bench airline toolkit (``src/tau2/domains/airline/tools.py``,
MIT, Sierra Research), re-implemented over the PSS REST API, plus the policy checks the
gateway enforces itself (bag allowance).
"""

from __future__ import annotations

import copy
from collections.abc import Awaitable, Callable
from typing import Any

from breakfix.telemetry.logging import get_logger

from .policy import (
    BAG_FEE,
    INSURANCE_FEE,
    NOW,
    PolicyError,
    cancellation_facts,
    check_bag_allowance,
    free_bags_per_passenger,
)
from .pss_client import PssClient, PssError, Record

NEW_RESERVATION_IDS = ("HATHAT", "HATHAU", "HATHAV")
NEW_CERTIFICATE_IDS = ("certificate_3221322", "certificate_3221323", "certificate_3221324")

log = get_logger()


class ToolError(ValueError):
    """The request cannot be carried out (bad input, unavailable flight, payment ...)."""


async def _not_found(coro: Awaitable[Record], what: str) -> Record:
    try:
        return await coro
    except PssError as exc:
        if exc.status == 404:
            raise ToolError(f"{what} not found") from exc
        raise


class AirlineTools:
    def __init__(self, pss: PssClient) -> None:
        self.pss = pss

    # ------------------------------------------------------------ helpers
    async def _user(self, user_id: str) -> Record:
        return await _not_found(self.pss.get_user(user_id), f"User {user_id}")

    async def _reservation(self, reservation_id: str) -> Record:
        return await _not_found(
            self.pss.get_reservation(reservation_id), f"Reservation {reservation_id}"
        )

    async def _bookable(self, number: str, date: str, cabin: str, seats: int) -> Record:
        rec = await _not_found(self.pss.get_flight_date(number, date), f"Flight {number}")
        if rec.get("status") != "available":
            raise ToolError(f"Flight {number} not available on date {date}")
        if rec["available_seats"][cabin] < seats:
            raise ToolError(f"Not enough seats on flight {number}")
        return rec

    async def _charge_update(
        self, user: Record, payment_id: str, total_price: float
    ) -> Record | None:
        """Payment (or refund, if negative) for a change to an existing reservation."""
        method = user["payment_methods"].get(payment_id)
        if method is None:
            raise ToolError("Payment method not found")
        if method["source"] == "certificate":
            raise ToolError("Certificate cannot be used to update reservation")
        if method["source"] == "gift_card" and method["amount"] < total_price:
            raise ToolError("Gift card balance is not enough")
        if method["source"] == "gift_card":
            await self.pss.debit_gift_card(user["user_id"], payment_id, total_price)
        return {"payment_id": payment_id, "amount": total_price} if total_price != 0 else None

    async def _new_reservation_id(self) -> str:
        for candidate in NEW_RESERVATION_IDS:
            try:
                await self.pss.get_reservation(candidate)
            except PssError as exc:
                if exc.status == 404:
                    return candidate
                raise
        raise ToolError("Too many reservations")

    async def _flight_statuses(self, reservation: Record) -> list[str]:
        statuses = []
        for seg in reservation["flights"]:
            rec = await self.pss.get_flight_date(seg["flight_number"], seg["date"])
            statuses.append(str(rec["status"]))
        return statuses

    # ------------------------------------------------------------ read tools
    async def get_user_details(self, user_id: str) -> Record:
        return await self._user(user_id)

    async def get_reservation_details(self, reservation_id: str) -> Record:
        return await self._reservation(reservation_id)

    async def search_direct_flight(self, origin: str, destination: str, date: str) -> list[Record]:
        return await self.pss.search_flights(origin, destination, date)

    async def get_flight_status(self, flight_number: str, date: str) -> str:
        rec = await _not_found(
            self.pss.get_flight_date(flight_number, date), f"Flight {flight_number}"
        )
        return str(rec["status"])

    async def calculate(self, expression: str) -> str:
        if not all(ch in "0123456789+-*/(). " for ch in expression):
            raise ToolError("Invalid characters in expression")
        return str(round(float(eval(expression, {"__builtins__": None}, {})), 2))  # noqa: S307

    async def transfer_to_human_agents(self, summary: str) -> str:
        return "Transfer successful"

    # ------------------------------------------------------------ policy views
    async def baggage_allowance(self, reservation_id: str) -> Record:
        reservation = await self._reservation(reservation_id)
        user = await self._user(reservation["user_id"])
        per_pax = free_bags_per_passenger(user["membership"], reservation["cabin"])
        return {
            "reservation_id": reservation["reservation_id"],
            "membership": user["membership"],
            "cabin": reservation["cabin"],
            "passengers": len(reservation["passengers"]),
            "free_bags_per_passenger": per_pax,
            "free_bags_total": per_pax * len(reservation["passengers"]),
            "total_baggages": reservation["total_baggages"],
            "nonfree_baggages": reservation["nonfree_baggages"],
            "fee_per_extra_bag": BAG_FEE,
        }

    async def cancellation_eligibility(self, reservation_id: str) -> Record:
        reservation = await self._reservation(reservation_id)
        facts = cancellation_facts(reservation, await self._flight_statuses(reservation))
        log.info(
            "cancellation_facts_computed",
            reservation_id=reservation["reservation_id"],
            created_at=reservation["created_at"],
            hours_since_booking=facts["hours_since_booking"],
            within_24h=facts["within_24h"],
        )
        return facts

    # ------------------------------------------------------------ write tools
    async def book_reservation(
        self,
        user_id: str,
        origin: str,
        destination: str,
        flight_type: str,
        cabin: str,
        flights: list[Record],
        passengers: list[Record],
        payment_methods: list[Record],
        total_baggages: int,
        nonfree_baggages: int,
        insurance: str,
    ) -> Record:
        user = await self._user(user_id)
        reservation_id = await self._new_reservation_id()
        check_bag_allowance(
            user["membership"], cabin, len(passengers), total_baggages, nonfree_baggages
        )

        segments, total_price = [], 0
        for info in flights:
            rec = await self._bookable(info["flight_number"], info["date"], cabin, len(passengers))
            price = rec["prices"][cabin]
            flight = await self.pss.get_flight(info["flight_number"])
            segments.append(
                {
                    "flight_number": flight["flight_number"],
                    "origin": flight["origin"],
                    "destination": flight["destination"],
                    "date": info["date"],
                    "price": price,
                }
            )
            total_price += price * len(passengers)
        if insurance == "yes":
            total_price += INSURANCE_FEE * len(passengers)
        total_price += BAG_FEE * nonfree_baggages

        for payment in payment_methods:
            method = user["payment_methods"].get(payment["payment_id"])
            if method is None:
                raise ToolError(f"Payment method {payment['payment_id']} not found")
            if (
                method["source"] in ("gift_card", "certificate")
                and method["amount"] < payment["amount"]
            ):
                raise ToolError(f"Not enough balance in payment method {payment['payment_id']}")
        paid = sum(p["amount"] for p in payment_methods)
        if paid != total_price:
            raise ToolError(
                f"Payment amount does not add up, total price is {total_price}, but paid {paid}"
            )

        for payment in payment_methods:
            method = user["payment_methods"][payment["payment_id"]]
            if method["source"] == "gift_card":
                await self.pss.debit_gift_card(user["user_id"], method["id"], payment["amount"])
            elif method["source"] == "certificate":
                await self.pss.remove_payment_method(user["user_id"], method["id"])
        for seg in segments:
            await self.pss.adjust_seats(seg["flight_number"], seg["date"], cabin, -len(passengers))

        reservation = {
            "reservation_id": reservation_id,
            "user_id": user["user_id"],
            "origin": origin,
            "destination": destination,
            "flight_type": flight_type,
            "cabin": cabin,
            "flights": segments,
            "passengers": copy.deepcopy(passengers),
            "payment_history": [
                {"payment_id": p["payment_id"], "amount": p["amount"]} for p in payment_methods
            ],
            "created_at": NOW.isoformat(timespec="seconds"),
            "total_baggages": total_baggages,
            "nonfree_baggages": nonfree_baggages,
            "insurance": insurance,
            "status": None,
        }
        log.info("reservation_booked", reservation_id=reservation_id, total_price=total_price)
        return await self.pss.save_reservation(reservation)

    async def cancel_reservation(self, reservation_id: str) -> Record:
        reservation = await self._reservation(reservation_id)
        refunds = [
            {"payment_id": p["payment_id"], "amount": -p["amount"]}
            for p in reservation["payment_history"]
        ]
        reservation["payment_history"].extend(refunds)
        reservation["status"] = "cancelled"
        log.info("reservation_cancelled", reservation_id=reservation["reservation_id"])
        return await self.pss.save_reservation(reservation)

    async def update_reservation_baggages(
        self, reservation_id: str, total_baggages: int, nonfree_baggages: int, payment_id: str
    ) -> Record:
        reservation = await self._reservation(reservation_id)
        user = await self._user(reservation["user_id"])
        check_bag_allowance(
            user["membership"],
            reservation["cabin"],
            len(reservation["passengers"]),
            total_baggages,
            nonfree_baggages,
        )
        total_price = BAG_FEE * max(0, nonfree_baggages - reservation["nonfree_baggages"])
        payment = await self._charge_update(user, payment_id, total_price)
        if payment is not None:
            reservation["payment_history"].append(payment)
        reservation["total_baggages"] = total_baggages
        reservation["nonfree_baggages"] = nonfree_baggages
        return await self.pss.save_reservation(reservation)

    async def update_reservation_flights(
        self, reservation_id: str, cabin: str, flights: list[Record], payment_id: str
    ) -> Record:
        reservation = await self._reservation(reservation_id)
        user = await self._user(reservation["user_id"])
        pax = len(reservation["passengers"])

        total_price, segments = 0, []
        for info in flights:
            kept = next(
                (
                    seg
                    for seg in reservation["flights"]
                    if seg["flight_number"] == info["flight_number"]
                    and seg["date"] == info["date"]
                    and cabin == reservation["cabin"]
                ),
                None,
            )
            if kept is not None:
                total_price += kept["price"] * pax
                segments.append(kept)
                continue
            rec = await self._bookable(info["flight_number"], info["date"], cabin, pax)
            flight = await self.pss.get_flight(info["flight_number"])
            seg = {
                "flight_number": flight["flight_number"],
                "date": info["date"],
                "price": rec["prices"][cabin],
                "origin": flight["origin"],
                "destination": flight["destination"],
            }
            total_price += seg["price"] * pax
            segments.append(seg)
        total_price -= sum(seg["price"] for seg in reservation["flights"]) * pax

        payment = await self._charge_update(user, payment_id, total_price)
        if payment is not None:
            reservation["payment_history"].append(payment)
        reservation["flights"] = segments
        reservation["cabin"] = cabin
        log.info("reservation_flights_updated", reservation_id=reservation_id, delta=total_price)
        return await self.pss.save_reservation(reservation)

    async def update_reservation_passengers(
        self, reservation_id: str, passengers: list[Record]
    ) -> Record:
        reservation = await self._reservation(reservation_id)
        if len(passengers) != len(reservation["passengers"]):
            raise ToolError("Number of passengers does not match")
        reservation["passengers"] = copy.deepcopy(passengers)
        return await self.pss.save_reservation(reservation)

    async def send_certificate(self, user_id: str, amount: int) -> str:
        user = await self._user(user_id)
        for payment_id in NEW_CERTIFICATE_IDS:
            if payment_id not in user["payment_methods"]:
                await self.pss.add_payment_method(
                    user["user_id"],
                    payment_id,
                    {"source": "certificate", "amount": amount},
                )
                return f"Certificate {payment_id} added to user {user_id} with amount {amount}."
        raise ToolError("Too many certificates")


ToolFn = Callable[..., Awaitable[Any]]
TOOL_NAMES = (
    "book_reservation",
    "calculate",
    "cancel_reservation",
    "get_flight_status",
    "get_reservation_details",
    "get_user_details",
    "search_direct_flight",
    "send_certificate",
    "transfer_to_human_agents",
    "update_reservation_baggages",
    "update_reservation_flights",
    "update_reservation_passengers",
)
__all__ = ["TOOL_NAMES", "AirlineTools", "PolicyError", "ToolError"]
