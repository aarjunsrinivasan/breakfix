"""HTTP client for the passenger service system (PSS), the airline's system of record."""

from __future__ import annotations

import time
from typing import Any

import httpx

from breakfix.telemetry.http import traced_request
from breakfix.telemetry.logging import get_logger

from .config import GatewaySettings

SERVICE_NAME = "airline-gateway"
Record = dict[str, Any]

log = get_logger()


class PssError(Exception):
    """An error returned by (or while talking to) the PSS."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(f"PSS {status} {code}: {message}")
        self.status, self.code, self.message = status, code, message


class PssClient:
    def __init__(self, settings: GatewaySettings, http: httpx.AsyncClient | None = None) -> None:
        self.settings = settings
        self.http = http or httpx.AsyncClient(
            base_url=settings.pss_base_url, timeout=settings.http_timeout_seconds
        )
        self._token: str | None = None
        self._token_expiry = 0.0

    async def aclose(self) -> None:
        await self.http.aclose()

    # ------------------------------------------------------------------ transport
    async def _access_token(self) -> str:
        if self._token and time.time() < self._token_expiry - 30:
            return self._token
        resp = await traced_request(
            self.http,
            SERVICE_NAME,
            "POST",
            "/oauth/token",
            span_name="IdP POST /oauth/token",
            data={
                "grant_type": "client_credentials",
                "client_id": self.settings.client_id,
                "client_secret": self.settings.client_secret,
                "scope": self.settings.pss_scopes,
            },
        )
        if resp.status_code != 200:
            raise PssError(resp.status_code, "token_error", resp.text[:200])
        body = resp.json()
        self._token = str(body["access_token"])
        self._token_expiry = time.time() + float(body.get("expires_in", 300))
        return self._token

    async def _call(self, method: str, url: str, *, span: str, **kwargs: Any) -> Any:
        headers = {"Authorization": f"Bearer {await self._access_token()}"}
        resp = await traced_request(
            self.http,
            SERVICE_NAME,
            method,
            url,
            span_name=f"PSS {method} {span}",
            headers=headers,
            **kwargs,
        )
        if resp.status_code >= 400:
            try:
                err = resp.json().get("error", {})
                code, message = str(err.get("code", "")), str(err.get("message", ""))
            except ValueError:
                code, message = "", resp.text[:200]
            log.warning("pss_request_failed", status=resp.status_code, code=code, message=message)
            raise PssError(resp.status_code, code, message)
        return resp.json()

    # ------------------------------------------------------------------ reads
    async def get_user(self, user_id: str) -> Record:
        user: Record = await self._call("GET", f"/v1/users/{user_id}", span="users")
        return user

    async def get_reservation(self, reservation_id: str) -> Record:
        res: Record = await self._call(
            "GET", f"/v1/reservations/{reservation_id}", span="reservations"
        )
        return res

    async def get_flight(self, number: str) -> Record:
        flight: Record = await self._call("GET", f"/v1/flights/{number}", span="flights")
        return flight

    async def get_flight_date(self, number: str, date: str) -> Record:
        """One flight on one date: status and, when bookable, seats and prices (USD)."""
        rec: Record = await self._call(
            "GET", f"/v1/flights/{number}/dates/{date}", span="flights/dates"
        )
        return rec

    async def search_flights(
        self,
        origin: str,
        destination: str | None,
        date: str,
        leave_after: str | None = None,
    ) -> list[Record]:
        params = {"origin": origin, "date": date}
        if destination:
            params["destination"] = destination
        if leave_after:
            params["leave_after"] = leave_after
        body = await self._call("GET", "/v1/flights", span="flights/search", params=params)
        return list(body["value"])

    # ------------------------------------------------------------------ writes
    async def adjust_seats(self, number: str, date: str, cabin: str, delta: int) -> None:
        await self._call(
            "POST",
            f"/v1/flights/{number}/dates/{date}/seats",
            span="flights/seats",
            json={"cabin": cabin, "delta": delta},
        )

    async def debit_gift_card(self, user_id: str, payment_id: str, amount: float) -> None:
        await self._call(
            "POST",
            f"/v1/users/{user_id}/payment-methods/{payment_id}/debit",
            span="payment-methods/debit",
            json={"amount": amount},
        )

    async def remove_payment_method(self, user_id: str, payment_id: str) -> None:
        await self._call(
            "DELETE", f"/v1/users/{user_id}/payment-methods/{payment_id}", span="payment-methods"
        )

    async def add_payment_method(self, user_id: str, payment_id: str, method: Record) -> None:
        await self._call(
            "PUT",
            f"/v1/users/{user_id}/payment-methods/{payment_id}",
            span="payment-methods",
            json=method,
        )

    async def save_reservation(self, reservation: Record) -> Record:
        saved: Record = await self._call(
            "PUT",
            f"/v1/reservations/{reservation['reservation_id']}",
            span="reservations",
            json=reservation,
        )
        return saved
