"""SAP API surface shared by the mock backend and the sap_odata MCP server.

(The portal BFF keeps its own constants on purpose: it is the "customer's app" and is
copied into run workspaces without the rest of the pack.)
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from breakfix.idp.auth import OAuthClient

Row = dict[str, Any]

ODATA_ROOT = "/sap/opu/odata/sap"
SAP_AUDIENCE = "sap-s4"

# service -> entity set -> key fields
SERVICES: dict[str, dict[str, tuple[str, ...]]] = {
    "API_PURCHASEORDER_PROCESS_SRV": {
        "A_PurchaseOrder": ("PurchaseOrder",),
        "A_PurchaseOrderItem": ("PurchaseOrder", "PurchaseOrderItem"),
    },
    "API_MATERIAL_STOCK_SRV": {
        "A_MaterialStock": ("Material", "Plant", "StorageLocation", "InventoryStockType"),
    },
    "API_BUSINESS_PARTNER": {"A_Supplier": ("Supplier",)},
    "API_PRODUCT_SRV": {
        "A_Product": ("Product",),
        "A_ProductUnitsOfMeasure": ("Product", "AlternativeUnit"),
    },
    "API_MATERIAL_DOCUMENT_SRV": {
        "A_MaterialDocumentItem": (
            "MaterialDocument",
            "MaterialDocumentYear",
            "MaterialDocumentItem",
        ),
    },
    "API_SUPPLIERINVOICE_PROCESS_SRV": {
        "A_SupplierInvoiceItem": ("SupplierInvoice", "FiscalYear", "SupplierInvoiceItem"),
    },
}


def sap_scope(service: str, access: str) -> str:
    return f"{service}.{access}"


ALL_SAP_READ = {sap_scope(s, "read") for s in SERVICES}
ALL_SAP_SCOPES = ALL_SAP_READ | {sap_scope(s, "write") for s in SERVICES}

BFF_CLIENT_ID = "portal-bff"
AGENT_CLIENT_ID = "debug-agent"


def sap_clients(secret: Callable[[str], str]) -> list[OAuthClient]:
    """The BFF may read and write; agents only ever get *read* scopes (cannot post documents)."""
    return [
        OAuthClient(BFF_CLIENT_ID, secret("bff-client"), SAP_AUDIENCE, frozenset(ALL_SAP_SCOPES)),
        OAuthClient(AGENT_CLIENT_ID, secret("agent-client"), SAP_AUDIENCE, frozenset(ALL_SAP_READ)),
    ]
