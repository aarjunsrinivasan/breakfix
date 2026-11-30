"""Deterministic synthetic S/4HANA master + transactional data.

Field names follow SAP's public API schemas (API_PURCHASEORDER_PROCESS_SRV,
API_MATERIAL_STOCK_SRV, API_BUSINESS_PARTNER, API_PRODUCT_SRV, API_MATERIAL_DOCUMENT_SRV,
API_SUPPLIERINVOICE_PROCESS_SRV). The company ("Northwind Mobility", an autonomous-vehicle
manufacturer) and all values are fictional.

A few "anchor" documents are hand-crafted so that scenarios are reproducible:
  * PO 4500000001 - 3 items, fully received + invoiced -> three-way match OK (smoke path)
  * PO 4500000002 - 12 items (large PO, exercises server-driven paging)
  * PO 4500000003 - fasteners ordered in BOX (1 BOX = 100 EA)
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import date, timedelta

from faker import Faker

from ..sap_api import Row

COMPANY_CODE = "1000"
PURCH_ORG = "NM01"
CURRENCY = "USD"

PLANTS = {
    "FRE1": "Fremont Vehicle Assembly",
    "HAY1": "Hayward Battery & Drivetrain",
    "FCY1": "Foster City R&D Garage",
}
STORAGE_LOCATIONS = ("0001", "0002")

# (material, description, product group, base unit, unit price USD, alt units {unit: base qty})
PRODUCTS: list[tuple[str, str, str, str, float, dict[str, int]]] = [
    ("NM-LIDAR-360", "Roof LiDAR unit 360deg", "SENSORS", "EA", 8450.00, {}),
    ("NM-RADAR-77G", "77GHz corner radar", "SENSORS", "EA", 615.00, {}),
    ("NM-CAM-8MP", "8MP automotive camera module", "SENSORS", "EA", 289.50, {}),
    ("NM-IMU-6AX", "6-axis IMU board", "SENSORS", "EA", 174.25, {}),
    ("NM-COMPUTE-X2", "Autonomy compute unit X2", "COMPUTE", "EA", 21300.00, {}),
    ("NM-BATT-MOD-48", "Battery module 48 cell", "POWERTRAIN", "EA", 3120.00, {}),
    ("NM-INVERTER-SIC", "SiC traction inverter", "POWERTRAIN", "EA", 2875.00, {}),
    ("NM-HARNESS-HV", "High-voltage wiring harness", "ELECTRICAL", "EA", 742.10, {}),
    ("NM-FASTENER-M6", "M6 flange bolt, zinc-nickel", "HARDWARE", "EA", 0.42, {"BOX": 100}),
    ("NM-COOLANT-5L", "Battery coolant 5L", "CONSUMABLE", "EA", 38.90, {"CS": 4}),
    ("NM-TIRE-20", "20in low-rolling-resistance tire", "CHASSIS", "EA", 248.00, {}),
    ("NM-BRAKE-CAL", "Electro-mechanical brake caliper", "CHASSIS", "EA", 512.30, {}),
    ("NM-SEAT-ASSY", "Face-to-face seat assembly", "INTERIOR", "EA", 1890.00, {}),
    ("NM-GLASS-ROOF", "Panoramic glass roof panel", "BODY", "EA", 1260.00, {}),
    ("NM-DOOR-SLIDE", "Sliding door actuator", "BODY", "EA", 930.75, {}),
    ("NM-CLEAN-NOZ", "Sensor cleaning nozzle kit", "SENSORS", "EA", 64.20, {"PAC": 10}),
]


@dataclass
class SapDataset:
    suppliers: list[Row] = field(default_factory=list)
    products: list[Row] = field(default_factory=list)
    product_uoms: list[Row] = field(default_factory=list)
    purchase_orders: list[Row] = field(default_factory=list)
    purchase_order_items: list[Row] = field(default_factory=list)
    material_stock: list[Row] = field(default_factory=list)
    material_document_items: list[Row] = field(default_factory=list)
    supplier_invoice_items: list[Row] = field(default_factory=list)

    def entity_rows(self, entity_set: str) -> list[Row]:
        return {
            "A_Supplier": self.suppliers,
            "A_Product": self.products,
            "A_ProductUnitsOfMeasure": self.product_uoms,
            "A_PurchaseOrder": self.purchase_orders,
            "A_PurchaseOrderItem": self.purchase_order_items,
            "A_MaterialStock": self.material_stock,
            "A_MaterialDocumentItem": self.material_document_items,
            "A_SupplierInvoiceItem": self.supplier_invoice_items,
        }[entity_set]


def _item_no(i: int) -> str:
    return f"{(i + 1) * 10:05d}"


class _Builder:
    def __init__(self, seed: int) -> None:
        self.rng = random.Random(seed)
        self.fake = Faker("en_US")
        self.fake.seed_instance(seed)
        self.ds = SapDataset()
        self.base_date = date(2026, 9, 1)
        self._matdoc_seq = 5000000000
        self._inv_seq = 5105600000

    # ---------------------------------------------------------------- master data
    def suppliers(self, n: int = 12) -> None:
        for i in range(n):
            self.ds.suppliers.append(
                {
                    "Supplier": f"{1000100 + i}",
                    "SupplierName": self.fake.company(),
                    "Country": "US",
                    "CityName": self.fake.city(),
                    "SupplierAccountGroup": "SUPL",
                    "PaymentTerms": self.rng.choice(["NT30", "NT45", "NT60"]),
                    "PostingIsBlocked": False,
                    # Sensitive fields - must be redacted before reaching an LLM
                    "BankAccount": self.fake.iban(),
                    "TaxNumber1": self.fake.ssn(),
                    "EmailAddress": self.fake.company_email(),
                }
            )

    def products(self) -> None:
        for material, desc, group, base, price, alts in PRODUCTS:
            self.ds.products.append(
                {
                    "Product": material,
                    "ProductDescription": desc,
                    "ProductType": "ROH" if group in {"HARDWARE", "CONSUMABLE"} else "HALB",
                    "ProductGroup": group,
                    "BaseUnit": base,
                    "StandardPrice": price,
                    "Currency": CURRENCY,
                }
            )
            self.ds.product_uoms.append(
                {
                    "Product": material,
                    "AlternativeUnit": base,
                    "QuantityNumerator": 1,
                    "QuantityDenominator": 1,
                }
            )
            for alt, factor in alts.items():
                self.ds.product_uoms.append(
                    {
                        "Product": material,
                        "AlternativeUnit": alt,
                        "QuantityNumerator": factor,  # 1 alt unit = factor base units
                        "QuantityDenominator": 1,
                    }
                )

    def stock(self) -> None:
        for material, *_ in PRODUCTS:
            for plant in PLANTS:
                for sloc in STORAGE_LOCATIONS:
                    if self.rng.random() < 0.25:
                        continue
                    qty = self.rng.randint(0, 400)
                    if material == "NM-FASTENER-M6":
                        qty *= 50
                    self.ds.material_stock.append(
                        {
                            "Material": material,
                            "Plant": plant,
                            "StorageLocation": sloc,
                            "InventoryStockType": "01",  # unrestricted use
                            "MatlWrhsStkQtyInMatlBaseUnit": float(qty),
                            "MaterialBaseUnit": "EA",
                        }
                    )

    # ---------------------------------------------------------------- documents
    def _product(self, material: str) -> tuple[str, str, str, str, float, dict[str, int]]:
        return next(p for p in PRODUCTS if p[0] == material)

    def purchase_order(
        self,
        po: str,
        lines: list[tuple[str, float, str]],
        *,
        receive: float = 1.0,
        invoice: float = 1.0,
        supplier: str | None = None,
        plant: str | None = None,
    ) -> None:
        """lines: (material, quantity, order unit). receive/invoice: fraction fulfilled."""
        supplier = supplier or self.rng.choice(self.ds.suppliers)["Supplier"]
        plant = plant or self.rng.choice(list(PLANTS))
        po_date = self.base_date + timedelta(days=self.rng.randint(0, 60))
        self.ds.purchase_orders.append(
            {
                "PurchaseOrder": po,
                "CompanyCode": COMPANY_CODE,
                "PurchaseOrderType": "NB",
                "PurchasingOrganization": PURCH_ORG,
                "PurchasingGroup": self.rng.choice(["P01", "P02", "P03"]),
                "Supplier": supplier,
                "DocumentCurrency": CURRENCY,
                "PurchaseOrderDate": po_date.isoformat(),
                "PurchasingProcessingStatus": "05",  # released
            }
        )
        for i, (material, qty, unit) in enumerate(lines):
            _, desc, _, _, base_price, alts = self._product(material)
            factor = alts.get(unit, 1)
            price = round(base_price * factor, 2)
            item = _item_no(i)
            self.ds.purchase_order_items.append(
                {
                    "PurchaseOrder": po,
                    "PurchaseOrderItem": item,
                    "Material": material,
                    "PurchaseOrderItemText": desc,
                    "Plant": plant,
                    "StorageLocation": "0001",
                    "OrderQuantity": qty,
                    "PurchaseOrderQuantityUnit": unit,
                    "NetPriceAmount": price,
                    "NetPriceQuantity": 1,
                    "DocumentCurrency": CURRENCY,
                    "IsCompletelyDelivered": receive >= 1.0,
                }
            )
            received = round(qty * receive, 3)
            if received > 0:
                self._matdoc_seq += 1
                self.ds.material_document_items.append(
                    {
                        "MaterialDocument": str(self._matdoc_seq),
                        "MaterialDocumentYear": "2026",
                        "MaterialDocumentItem": "0001",
                        "GoodsMovementType": "101",
                        "PurchaseOrder": po,
                        "PurchaseOrderItem": item,
                        "Material": material,
                        "Plant": plant,
                        "StorageLocation": "0001",
                        "QuantityInEntryUnit": received,
                        "EntryUnit": unit,
                        "PostingDate": (po_date + timedelta(days=7)).isoformat(),
                    }
                )
            invoiced = round(qty * invoice, 3)
            if invoiced > 0:
                self._inv_seq += 1
                self.ds.supplier_invoice_items.append(
                    {
                        "SupplierInvoice": str(self._inv_seq),
                        "FiscalYear": "2026",
                        "SupplierInvoiceItem": "000001",
                        "PurchaseOrder": po,
                        "PurchaseOrderItem": item,
                        "QuantityInPurchaseOrderUnit": invoiced,
                        "PurchaseOrderQuantityUnit": unit,
                        "SupplierInvoiceItemAmount": round(invoiced * price, 2),
                        "DocumentCurrency": CURRENCY,
                    }
                )

    def build(self) -> SapDataset:
        self.suppliers()
        self.products()
        self.stock()
        # --- anchors ---------------------------------------------------------
        self.purchase_order(
            "4500000001",
            [("NM-LIDAR-360", 4, "EA"), ("NM-RADAR-77G", 16, "EA"), ("NM-CAM-8MP", 32, "EA")],
            supplier="1000100",
            plant="FRE1",
        )
        big = [m for m, *_ in PRODUCTS if m not in {"NM-FASTENER-M6", "NM-COOLANT-5L"}][:12]
        self.purchase_order(
            "4500000002",
            [(m, float(self.rng.randint(2, 40)), "EA") for m in big],
            supplier="1000101",
            plant="FRE1",
        )
        self.purchase_order(
            "4500000003",
            [("NM-FASTENER-M6", 5, "BOX"), ("NM-HARNESS-HV", 10, "EA")],
            supplier="1000102",
            plant="HAY1",
        )
        # open PO, nothing received yet (used by goods-receipt posting flows)
        self.purchase_order(
            "4500000004",
            [("NM-BATT-MOD-48", 20, "EA"), ("NM-COOLANT-5L", 6, "CS")],
            supplier="1000103",
            plant="HAY1",
            receive=0.0,
            invoice=0.0,
        )
        # --- random background documents ------------------------------------
        materials = [p[0] for p in PRODUCTS]
        for n in range(5, 41):
            k = self.rng.randint(1, 6)
            lines = [
                (m, float(self.rng.randint(1, 50)), "EA") for m in self.rng.sample(materials, k)
            ]
            self.purchase_order(
                f"45000000{n:02d}",
                lines,
                receive=self.rng.choice([1.0, 1.0, 0.5, 0.0]),
                invoice=self.rng.choice([1.0, 1.0, 0.0]),
            )
        return self.ds


def build_dataset(seed: int = 42) -> SapDataset:
    return _Builder(seed).build()
