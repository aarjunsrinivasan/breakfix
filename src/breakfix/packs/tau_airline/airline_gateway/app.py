"""Airline gateway: the reservation API customer-service agents call (the app under test).

Every tool of the airline customer-service agent is exposed as ``POST /api/tools/<name>``
(JSON body = the tool arguments), plus read endpoints and policy views. Agents patch a copy
of this package.

Run: ``uvicorn breakfix.packs.tau_airline.airline_gateway.app:create_app --factory --port 8100``
"""

from __future__ import annotations

import hmac
import inspect
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any

import httpx
from fastapi import FastAPI, Header, HTTPException, Query, Request
from fastapi import Path as PathParam
from fastapi.responses import JSONResponse, Response

from breakfix.core.config import get_settings
from breakfix.telemetry.http import instrument_app
from breakfix.telemetry.logging import configure_logging, get_logger
from breakfix.telemetry.tracing import configure_tracing

from .config import GatewaySettings
from .policy import PolicyError
from .pss_client import SERVICE_NAME, PssClient, PssError
from .tools import TOOL_NAMES, AirlineTools, ToolError

# Ids are interpolated into upstream URLs; reject anything else up front.
ID = r"^[A-Za-z0-9_]{1,40}$"
DATE = r"^\d{4}-\d{2}-\d{2}$"
IATA = r"^[A-Z]{3}$"
log = get_logger()


def create_app(
    pss_client: PssClient | None = None,
    settings: GatewaySettings | None = None,
    telemetry_dir: Path | None = None,
    use_settings_paths: bool = True,
) -> FastAPI:
    settings = settings or GatewaySettings()
    if use_settings_paths and telemetry_dir is None:
        telemetry_dir = get_settings().telemetry_dir
    configure_logging(SERVICE_NAME, telemetry_dir)
    configure_tracing(SERVICE_NAME, telemetry_dir)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        yield
        await app.state.pss.aclose()

    app = FastAPI(title="Airline gateway", version="2.3.0", lifespan=lifespan)
    app.state.pss = pss_client or PssClient(settings)
    instrument_app(app, SERVICE_NAME)

    def tools(request: Request) -> AirlineTools:
        return AirlineTools(request.app.state.pss)

    @app.exception_handler(ToolError)
    async def _tool_error(_: Request, exc: ToolError) -> Response:
        log.warning("tool_rejected", reason=str(exc))
        return JSONResponse({"error": str(exc)}, status_code=400)

    @app.exception_handler(PolicyError)
    async def _policy_error(_: Request, exc: PolicyError) -> Response:
        log.warning("policy_violation", reason=str(exc))
        return JSONResponse({"error": str(exc), "type": "policy"}, status_code=422)

    @app.exception_handler(PssError)
    async def _pss_error(_: Request, exc: PssError) -> Response:
        log.error(
            "upstream_pss_error", pss_status=exc.status, pss_code=exc.code, message=exc.message
        )
        detail = {"message": "Upstream PSS error", "pss_status": exc.status, "pss_code": exc.code}
        return JSONResponse({"detail": detail}, status_code=502)

    @app.exception_handler(httpx.TimeoutException)
    async def _timeout(_: Request, exc: httpx.TimeoutException) -> Response:
        log.error("upstream_timeout", error=str(exc))
        return JSONResponse({"detail": {"message": "Upstream PSS timeout"}}, status_code=504)

    @app.get("/api/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "version": app.version}

    @app.get("/api/tools")
    async def list_tools() -> dict[str, list[str]]:
        return {"tools": list(TOOL_NAMES)}

    @app.post("/api/tools/{name}")
    async def call_tool(
        name: Annotated[str, PathParam(pattern=r"^[a-z_]{1,40}$")],
        body: dict[str, Any],
        request: Request,
    ) -> dict[str, Any]:
        if name not in TOOL_NAMES:
            raise HTTPException(404, f"Unknown tool {name!r}")
        fn = getattr(tools(request), name)
        try:
            inspect.signature(fn).bind(**body)
        except TypeError as exc:
            raise ToolError(f"Invalid arguments for {name}: {exc}") from exc
        result = await fn(**body)
        log.info("tool_called", tool=name)
        return {"tool": name, "result": result}

    @app.get("/api/users/{user_id}")
    async def user(user_id: Annotated[str, PathParam(pattern=ID)], request: Request) -> Any:
        return await tools(request).get_user_details(user_id)

    @app.get("/api/reservations/{reservation_id}")
    async def reservation(
        reservation_id: Annotated[str, PathParam(pattern=ID)], request: Request
    ) -> Any:
        return await tools(request).get_reservation_details(reservation_id)

    @app.get("/api/reservations/{reservation_id}/baggage-allowance")
    async def baggage(
        reservation_id: Annotated[str, PathParam(pattern=ID)], request: Request
    ) -> Any:
        return await tools(request).baggage_allowance(reservation_id)

    @app.get("/api/reservations/{reservation_id}/cancellation-eligibility")
    async def cancellation(
        reservation_id: Annotated[str, PathParam(pattern=ID)], request: Request
    ) -> Any:
        return await tools(request).cancellation_eligibility(reservation_id)

    @app.get("/api/flights/search")
    async def search(
        request: Request,
        origin: Annotated[str, Query(pattern=IATA)],
        destination: Annotated[str, Query(pattern=IATA)],
        date: Annotated[str, Query(pattern=DATE)],
    ) -> Any:
        return await tools(request).search_direct_flight(origin, destination, date)

    if settings.enable_test_hooks and pss_client is None:

        @app.post("/__admin/reset", include_in_schema=False)
        async def reset_state(x_admin_token: str | None = Header(default=None)) -> dict[str, str]:
            """Simulate a gateway restart: drop the cached PSS token (harness only)."""
            if not hmac.compare_digest(x_admin_token or "", settings.admin_token):
                raise HTTPException(403, "admin token required")
            old, app.state.pss = app.state.pss, PssClient(settings)
            await old.aclose()
            return {"status": "reset"}

    return app
