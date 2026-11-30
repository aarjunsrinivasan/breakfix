"""OData-over-HTTP adapter for the ``SapClient`` port."""

from __future__ import annotations

import time
from typing import Any

import httpx

from breakfix.telemetry.http import traced_request
from breakfix.telemetry.logging import get_logger

from .config import BffSettings
from .ports import Row, SapError

SERVICE_NAME = "portal-bff"
ODATA_ROOT = "/sap/opu/odata/sap"

log = get_logger()


class ODataHttpAdapter:
    def __init__(self, settings: BffSettings, http: httpx.AsyncClient | None = None) -> None:
        self.settings = settings
        self.http = http or httpx.AsyncClient(
            base_url=settings.sap_base_url, timeout=settings.http_timeout_seconds
        )
        self._token: str | None = None
        self._token_expiry = 0.0
        self._csrf_token: str | None = None

    async def aclose(self) -> None:
        await self.http.aclose()

    # ------------------------------------------------------------------ auth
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
                "scope": self.settings.sap_scopes,
            },
        )
        if resp.status_code != 200:
            raise SapError(resp.status_code, "token_error", resp.text[:200], "IdP")
        body = resp.json()
        self._token = body["access_token"]
        self._token_expiry = time.time() + float(body.get("expires_in", 300))
        log.info("sap_token_acquired", granted_scopes=body.get("scope"))
        return self._token

    async def _headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        return {"Authorization": f"Bearer {await self._access_token()}", **(extra or {})}

    # ------------------------------------------------------------------ transport
    async def _request(
        self,
        method: str,
        service: str,
        resource: str,
        *,
        params: dict[str, Any] | None = None,
        json: Any = None,
        headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        url = f"{ODATA_ROOT}/{service}/{resource}"
        entity = resource.split("(")[0]
        resp = await traced_request(
            self.http,
            SERVICE_NAME,
            method,
            url,
            span_name=f"SAP {method} {service}/{entity}",
            params=params,
            json=json,
            headers=await self._headers(headers),
        )
        if resp.status_code >= 400:
            raise _sap_error(resp, service)
        return resp

    async def _list(self, service: str, entity_set: str, filter_: str) -> list[Row]:
        resp = await self._request("GET", service, entity_set, params={"$filter": filter_})
        return list(resp.json()["value"])

    # ------------------------------------------------------------------ queries
    async def get_purchase_order(self, po: str) -> Row:
        resp = await self._request(
            "GET", "API_PURCHASEORDER_PROCESS_SRV", f"A_PurchaseOrder('{po}')"
        )
        return dict(resp.json())

    async def list_purchase_order_items(self, po: str) -> list[Row]:
        return await self._list(
            "API_PURCHASEORDER_PROCESS_SRV", "A_PurchaseOrderItem", f"PurchaseOrder eq '{po}'"
        )

    async def list_goods_receipts(self, po: str) -> list[Row]:
        return await self._list(
            "API_MATERIAL_DOCUMENT_SRV",
            "A_MaterialDocumentItem",
            f"PurchaseOrder eq '{po}' and GoodsMovementType eq '101'",
        )

    async def list_invoice_items(self, po: str) -> list[Row]:
        return await self._list(
            "API_SUPPLIERINVOICE_PROCESS_SRV", "A_SupplierInvoiceItem", f"PurchaseOrder eq '{po}'"
        )

    async def list_units_of_measure(self, material: str) -> list[Row]:
        return await self._list(
            "API_PRODUCT_SRV", "A_ProductUnitsOfMeasure", f"Product eq '{material}'"
        )

    async def list_material_stock(self, material: str, plant: str | None = None) -> list[Row]:
        flt = f"Material eq '{material}'"
        if plant:
            flt += f" and Plant eq '{plant}'"
        return await self._list("API_MATERIAL_STOCK_SRV", "A_MaterialStock", flt)

    # ------------------------------------------------------------------ commands
    async def _csrf(self) -> str:
        if self._csrf_token is None:
            resp = await self._request(
                "GET",
                "API_MATERIAL_DOCUMENT_SRV",
                "A_MaterialDocumentItem",
                params={"$top": 0},
                headers={"x-csrf-token": "Fetch"},
            )
            self._csrf_token = resp.headers["x-csrf-token"]
        return self._csrf_token

    async def post_goods_receipt(
        self, po: str, item: str, quantity: float, unit: str | None
    ) -> Row:
        payload: dict[str, Any] = {
            "PurchaseOrder": po,
            "PurchaseOrderItem": item,
            "GoodsMovementType": "101",
            "QuantityInEntryUnit": quantity,
        }
        if unit:
            payload["EntryUnit"] = unit
        resp = await self._request(
            "POST",
            "API_MATERIAL_DOCUMENT_SRV",
            "A_MaterialDocumentItem",
            json=payload,
            headers={"x-csrf-token": await self._csrf()},
        )
        return dict(resp.json())


def _sap_error(resp: httpx.Response, service: str) -> SapError:
    try:
        err = resp.json().get("error", {})
        code, message = str(err.get("code", "")), str(err.get("message", resp.text[:200]))
    except ValueError:
        code, message = "", resp.text[:200]
    log.warning(
        "sap_request_failed", service=service, status=resp.status_code, code=code, message=message
    )
    return SapError(resp.status_code, code, message, service)
