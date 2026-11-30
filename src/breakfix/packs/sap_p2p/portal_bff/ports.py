"""Port (hexagonal architecture): what the portal needs from SAP, independent of transport.

The production adapter speaks OData over HTTP (``sap_adapter.ODataHttpAdapter``); a real
SAP sandbox or BTP destination adapter can be dropped in without touching domain logic.
"""

from __future__ import annotations

from typing import Any, Protocol

Row = dict[str, Any]


class SapError(Exception):
    """An error returned by (or while talking to) SAP."""

    def __init__(self, status: int, code: str, message: str, service: str = "") -> None:
        super().__init__(f"SAP {status} {code}: {message}")
        self.status = status
        self.code = code
        self.message = message
        self.service = service


class SapClient(Protocol):
    async def get_purchase_order(self, po: str) -> Row: ...

    async def list_purchase_order_items(self, po: str) -> list[Row]: ...

    async def list_goods_receipts(self, po: str) -> list[Row]: ...

    async def list_invoice_items(self, po: str) -> list[Row]: ...

    async def list_units_of_measure(self, material: str) -> list[Row]: ...

    async def list_material_stock(self, material: str, plant: str | None = None) -> list[Row]: ...

    async def post_goods_receipt(
        self, po: str, item: str, quantity: float, unit: str | None
    ) -> Row: ...

    async def aclose(self) -> None: ...
