"""Procurement Portal BFF: the full-stack app under test (agents patch a copy of it).

Run: ``uvicorn breakfix.packs.sap_p2p.portal_bff.app:create_app --factory --port 8100``
"""

from __future__ import annotations

import hmac
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import asdict
from pathlib import Path
from typing import Annotated, Any

import httpx
from fastapi import FastAPI, Header, HTTPException, Query, Request
from fastapi import Path as PathParam
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, Field

from breakfix.core.config import get_settings
from breakfix.telemetry.http import instrument_app
from breakfix.telemetry.logging import configure_logging, get_logger
from breakfix.telemetry.tracing import configure_tracing

from .config import BffSettings
from .matching import three_way_match
from .ports import SapClient, SapError
from .sap_adapter import SERVICE_NAME, ODataHttpAdapter

STATIC = Path(__file__).parent / "static"
# Ids are interpolated into OData $filter / key strings; reject anything else up front.
PO_ID = r"^\d{10}$"
MATERIAL_ID = r"^[A-Za-z0-9-]{1,40}$"
PLANT_ID = r"^[A-Za-z0-9]{1,10}$"
log = get_logger()


class GoodsReceiptIn(BaseModel):
    purchase_order: str = Field(pattern=r"^\d{10}$")
    item: str = Field(pattern=r"^\d{5}$")
    quantity: float = Field(gt=0)
    unit: str | None = None


def create_app(
    sap_client: SapClient | None = None,
    settings: BffSettings | None = None,
    telemetry_dir: Path | None = None,
    use_settings_paths: bool = True,
) -> FastAPI:
    settings = settings or BffSettings()
    if use_settings_paths and telemetry_dir is None:
        telemetry_dir = get_settings().telemetry_dir
    configure_logging(SERVICE_NAME, telemetry_dir)
    configure_tracing(SERVICE_NAME, telemetry_dir)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        yield
        await app.state.sap.aclose()

    app = FastAPI(title="Procurement Portal BFF", version="1.4.2", lifespan=lifespan)
    app.state.sap = sap_client or ODataHttpAdapter(settings)
    instrument_app(app, SERVICE_NAME)

    def sap(request: Request) -> SapClient:
        return request.app.state.sap

    @app.exception_handler(SapError)
    async def _sap_error(_: Request, exc: SapError) -> Response:
        log.error(
            "upstream_sap_error",
            sap_service=exc.service,
            sap_status=exc.status,
            sap_code=exc.code,
            sap_message=exc.message,
        )
        return JSONResponse(
            {
                "detail": {
                    "message": "Upstream SAP error",
                    "sap_service": exc.service,
                    "sap_status": exc.status,
                    "sap_code": exc.code,
                }
            },
            status_code=502,
        )

    @app.exception_handler(httpx.TimeoutException)
    async def _timeout(_: Request, exc: httpx.TimeoutException) -> Response:
        log.error("upstream_timeout", error=str(exc))
        return JSONResponse({"detail": {"message": "Upstream SAP timeout"}}, status_code=504)

    @app.get("/api/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "version": app.version}

    @app.get("/api/purchase-orders/{po}/three-way-match")
    async def match(
        po: Annotated[str, PathParam(pattern=PO_ID)], request: Request
    ) -> dict[str, Any]:
        client = sap(request)
        header = await client.get_purchase_order(po)
        items = await client.list_purchase_order_items(po)
        receipts = await client.list_goods_receipts(po)
        invoices = await client.list_invoice_items(po)
        result = three_way_match(header, items, receipts, invoices)
        log.info(
            "three_way_match_computed",
            purchase_order=po,
            status=result.status,
            line_count=len(result.lines),
        )
        body = asdict(result)
        body["line_count"] = len(result.lines)
        return body

    @app.get("/api/parts/{material}/availability")
    async def availability(
        material: Annotated[str, PathParam(pattern=MATERIAL_ID)],
        request: Request,
        plant: Annotated[str | None, Query(pattern=PLANT_ID)] = None,
    ) -> dict[str, Any]:
        rows = await sap(request).list_material_stock(material, plant)
        by_plant: dict[str, float] = {}
        for r in rows:
            by_plant[r["Plant"]] = by_plant.get(r["Plant"], 0.0) + float(
                r["MatlWrhsStkQtyInMatlBaseUnit"]
            )
        return {
            "material": material,
            "unit": rows[0]["MaterialBaseUnit"] if rows else None,
            "total_unrestricted": sum(by_plant.values()),
            "by_plant": by_plant,
        }

    @app.post("/api/goods-receipts", status_code=201)
    async def post_gr(body: GoodsReceiptIn, request: Request) -> dict[str, Any]:
        doc = await sap(request).post_goods_receipt(
            body.purchase_order, body.item, body.quantity, body.unit
        )
        log.info("goods_receipt_created", material_document=doc.get("MaterialDocument"))
        return {"material_document": doc.get("MaterialDocument"), "posted": doc}

    if settings.enable_test_hooks and sap_client is None:

        @app.post("/__admin/reset", include_in_schema=False)
        async def reset_state(x_admin_token: str | None = Header(default=None)) -> dict[str, str]:
            """Simulate a portal restart: drop cached OAuth/CSRF state (harness only)."""
            if not hmac.compare_digest(x_admin_token or "", settings.admin_token):
                raise HTTPException(403, "admin token required")
            old, app.state.sap = app.state.sap, ODataHttpAdapter(settings)
            await old.aclose()
            return {"status": "reset"}

    @app.get("/", include_in_schema=False)
    async def index() -> FileResponse:
        return FileResponse(STATIC / "index.html")

    return app
