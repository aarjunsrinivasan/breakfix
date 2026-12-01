"""Passenger service system (PSS) mock, plus the mock IdP: the airline's system of record.

Data is the tau2-bench airline database (flights, users, reservations). The airline gateway
(the app under test) reads and writes it over this REST API.

Run: ``uvicorn breakfix.packs.tau_airline.pss_mock.app:create_app --factory --port 8200``
"""

from __future__ import annotations

import hmac
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any

from fastapi import FastAPI, Header, Request
from fastapi.responses import JSONResponse, Response

from breakfix.core.config import get_settings
from breakfix.core.secrets import get_secret
from breakfix.idp.auth import (
    AuthError,
    KeyStore,
    TokenIssuer,
    bearer_from_header,
    core_clients,
    idp_router,
    token_scopes,
)
from breakfix.telemetry.http import instrument_app
from breakfix.telemetry.logging import configure_logging, correlation_id_var, get_logger
from breakfix.telemetry.tracing import configure_tracing

from ..pss_api import PSS_AUDIENCE, READ_SCOPE, WRITE_SCOPE, pss_clients
from .faults import CATALOG, FaultRegistry
from .store import Record, Store, find_key, to_canonical_timestamp

SERVICE_NAME = "pss-mock"
Auth = Annotated[str | None, Header()]
API_VERSION = "2024.05"
log = get_logger()


class PssError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def _error(status: int, code: str, message: str, **headers: str) -> JSONResponse:
    body = {"error": {"code": code, "message": message, "request_id": correlation_id_var.get()}}
    return JSONResponse(body, status_code=status, headers=headers or None)


def create_app(
    *,
    telemetry_dir: Path | None = None,
    keys_dir: Path | None = None,
    admin_token: str | None = None,
    use_settings_paths: bool = True,
    secret: Callable[[str], str] = get_secret,
) -> FastAPI:
    settings = get_settings()
    if use_settings_paths:
        telemetry_dir = telemetry_dir or settings.telemetry_dir
        keys_dir = keys_dir or settings.keys_dir
    configure_logging(SERVICE_NAME, telemetry_dir)
    configure_tracing(SERVICE_NAME, telemetry_dir)

    faults = FaultRegistry()
    store = Store(faults)
    issuer = TokenIssuer(
        KeyStore(keys_dir),
        {c.client_id: c for c in [*core_clients(secret), *pss_clients(secret)]},
    )
    admin = admin_token or secret("admin-token")

    app = FastAPI(title="Passenger Service System mock", version=API_VERSION)
    app.state.store, app.state.faults = store, faults
    instrument_app(app, SERVICE_NAME)

    @app.exception_handler(PssError)
    async def _pss_error(_: Request, exc: PssError) -> Response:
        log.warning("pss_error", code=exc.code, message=exc.message, status=exc.status)
        return _error(exc.status, exc.code, exc.message)

    @app.exception_handler(AuthError)
    async def _auth_error(_: Request, exc: AuthError) -> Response:
        log.warning("authorization_failed", code=exc.code, reason=exc.message, status=exc.status)
        headers = {"WWW-Authenticate": f'Bearer error="{exc.code}"'} if exc.status == 401 else {}
        return _error(exc.status, exc.code, exc.message, **headers)

    def authorize(authorization: str | None, scope: str) -> dict[str, Any]:
        claims = issuer.verify(bearer_from_header(authorization), PSS_AUDIENCE)
        if scope not in token_scopes(claims):
            log.warning("scope_check_failed", client=claims.get("sub"), required=scope)
            raise AuthError(403, "insufficient_scope", f"Scope '{scope}' required")
        return claims

    def need(record: Record | None, kind: str, key: str) -> Record:
        if record is None:
            raise PssError(404, "not_found", f"{kind} {key} not found")
        return record

    # ------------------------------------------------------------------ IdP
    app.include_router(
        idp_router(
            issuer,
            on_issue=lambda client, scopes: log.info(
                "token_issued", client=client, granted_scopes=scopes
            ),
        )
    )

    # ------------------------------------------------------------------ admin
    def require_admin(token: str | None) -> None:
        if not hmac.compare_digest(token or "", admin):
            raise AuthError(403, "forbidden", "Admin token required")

    @app.get("/__faults")
    async def list_faults(x_admin_token: Auth = None) -> dict[str, Any]:
        require_admin(x_admin_token)
        return {"active": faults.snapshot(), "catalog": {k: v.summary for k, v in CATALOG.items()}}

    @app.post("/__faults")
    async def set_fault(body: dict[str, Any], x_admin_token: Auth = None) -> dict[str, Any]:
        require_admin(x_admin_token)
        fault_id = str(body.get("fault"))
        if fault_id not in CATALOG:
            raise PssError(404, "unknown_fault", f"Unknown fault '{fault_id}'")
        if body.get("enabled", True):
            return {"fault": fault_id, "enabled": True, "params": faults.enable(fault_id)}
        faults.disable(fault_id)
        return {"fault": fault_id, "enabled": False}

    @app.post("/__reset")
    async def reset(x_admin_token: Auth = None) -> dict[str, str]:
        require_admin(x_admin_token)
        store.reset()
        faults.reset()
        return {"status": "reset"}

    @app.get("/__state_hash")
    async def state_hash(x_admin_token: Auth = None) -> dict[str, str]:
        require_admin(x_admin_token)
        return {"sha256": store.state_hash()}

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    # ------------------------------------------------------------------ reads
    @app.get("/v1/meta")
    async def meta(authorization: Auth = None) -> dict[str, Any]:
        """API version and release notes of the upstream services."""
        authorize(authorization, READ_SCOPE)
        notes = [CATALOG[f].release_note for f in faults.snapshot()]
        return {
            "api_version": API_VERSION,
            "timezone": "Timestamps are naive US Eastern time unless stated otherwise",
            "currency": "USD",
            "release_notes": notes or ["no changes since 2024.05"],
        }

    @app.get("/v1/flights")
    async def search(
        origin: str,
        date: str,
        destination: str | None = None,
        leave_after: str | None = None,
        authorization: Auth = None,
    ) -> dict[str, Any]:
        authorize(authorization, READ_SCOPE)
        rows = store.search(origin, destination, date, leave_after)
        return {"count": len(rows), "value": rows}

    @app.get("/v1/flights/{number}")
    async def get_flight(number: str, authorization: Auth = None) -> Record:
        authorize(authorization, READ_SCOPE)
        return store.view_flight(need(store.flight(number), "Flight", number))

    @app.get("/v1/flights/{number}/dates/{date}")
    async def get_flight_date(number: str, date: str, authorization: Auth = None) -> Record:
        authorize(authorization, READ_SCOPE)
        flight = need(store.flight(number), "Flight", number)
        rec = need(flight["dates"].get(date), "Flight date", f"{number}/{date}")
        return {"flight_number": flight["flight_number"], "date": date, **store.view_date(rec)}

    @app.get("/v1/users/{user_id}")
    async def get_user(user_id: str, authorization: Auth = None) -> Record:
        authorize(authorization, READ_SCOPE)
        return store.view_user(need(store.user(user_id), "User", user_id))

    @app.get("/v1/reservations/{reservation_id}")
    async def get_reservation(reservation_id: str, authorization: Auth = None) -> Record:
        authorize(authorization, READ_SCOPE)
        rec = need(store.reservation(reservation_id), "Reservation", reservation_id)
        return store.view_reservation(rec)

    # ------------------------------------------------------------------ writes
    @app.post("/v1/flights/{number}/dates/{date}/seats")
    async def adjust_seats(
        number: str, date: str, body: dict[str, Any], authorization: Auth = None
    ) -> dict[str, Any]:
        authorize(authorization, WRITE_SCOPE)
        flight = need(store.flight(number), "Flight", number)
        rec = need(flight["dates"].get(date), "Flight date", f"{number}/{date}")
        cabin, delta = str(body.get("cabin")), int(body.get("delta", 0))
        if rec.get("status") != "available" or cabin not in rec.get("available_seats", {}):
            raise PssError(409, "not_bookable", f"Flight {number} not bookable on {date}")
        rec["available_seats"][cabin] += delta
        log.info("seats_adjusted", flight=number, date=date, cabin=cabin, delta=delta)
        return {"available_seats": rec["available_seats"]}

    @app.post("/v1/users/{user_id}/payment-methods/{payment_id}/debit")
    async def debit(
        user_id: str, payment_id: str, body: dict[str, Any], authorization: Auth = None
    ) -> Record:
        """Deduct ``amount`` from a gift card (a negative amount refunds it)."""
        authorize(authorization, WRITE_SCOPE)
        user = need(store.user(user_id), "User", user_id)
        method = need(user["payment_methods"].get(payment_id), "Payment method", payment_id)
        if method["source"] != "gift_card":
            raise PssError(409, "not_debitable", f"{payment_id} has no stored balance")
        method["amount"] -= body["amount"]
        log.info("gift_card_debited", user_id=user["user_id"], payment_id=payment_id)
        return dict(method)

    @app.delete("/v1/users/{user_id}/payment-methods/{payment_id}")
    async def remove_method(user_id: str, payment_id: str, authorization: Auth = None) -> Record:
        """Consume a travel certificate."""
        authorize(authorization, WRITE_SCOPE)
        user = need(store.user(user_id), "User", user_id)
        method = need(user["payment_methods"].pop(payment_id, None), "Payment method", payment_id)
        log.info("payment_method_removed", user_id=user["user_id"], payment_id=payment_id)
        return dict(method)

    @app.put("/v1/users/{user_id}/payment-methods/{payment_id}")
    async def add_method(
        user_id: str, payment_id: str, body: dict[str, Any], authorization: Auth = None
    ) -> Record:
        authorize(authorization, WRITE_SCOPE)
        user = need(store.user(user_id), "User", user_id)
        if payment_id in user["payment_methods"]:
            raise PssError(409, "exists", f"{payment_id} already exists")
        user["payment_methods"][payment_id] = {**body, "id": payment_id}
        log.info("payment_method_added", user_id=user["user_id"], payment_id=payment_id)
        return dict(user["payment_methods"][payment_id])

    @app.put("/v1/reservations/{reservation_id}")
    async def put_reservation(
        reservation_id: str, body: dict[str, Any], authorization: Auth = None
    ) -> Record:
        """Create or replace a reservation. Timestamps may carry any UTC offset; they are
        stored as naive Eastern time."""
        authorize(authorization, WRITE_SCOPE)
        if body.get("reservation_id") != reservation_id:
            raise PssError(400, "id_mismatch", "reservation_id in body does not match the URL")
        key = find_key(store.db["reservations"], reservation_id) or reservation_id
        user = need(store.user(str(body.get("user_id"))), "User", str(body.get("user_id")))
        record = {**body, "created_at": to_canonical_timestamp(str(body["created_at"]))}
        created = key not in store.db["reservations"]
        store.db["reservations"][key] = record
        if created and key not in user["reservations"]:
            user["reservations"].append(key)
        log.info("reservation_saved", reservation_id=key, created=created)
        return store.view_reservation(record)

    return app
