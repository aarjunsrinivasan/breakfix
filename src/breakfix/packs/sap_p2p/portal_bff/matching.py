"""Three-way match (PO vs goods receipt vs supplier invoice) - core P2P control."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from enum import StrEnum

from .ports import Row

QTY_TOLERANCE = 0.001
PRICE_TOLERANCE_PCT = 1.0


class LineStatus(StrEnum):
    MATCHED = "MATCHED"
    NOT_RECEIVED = "NOT_RECEIVED"
    NOT_INVOICED = "NOT_INVOICED"
    QTY_VARIANCE = "QTY_VARIANCE"
    PRICE_VARIANCE = "PRICE_VARIANCE"


@dataclass(frozen=True)
class PoLine:
    item: str
    material: str
    ordered_qty: float
    unit: str
    net_price: float
    price_unit: float

    @classmethod
    def from_sap(cls, row: Row) -> PoLine:
        return cls(
            item=row["PurchaseOrderItem"],
            material=row["Material"],
            ordered_qty=float(row["OrderQuantity"]),
            unit=row["PurchaseOrderQuantityUnit"],
            net_price=float(row["NetPriceAmount"]),
            price_unit=float(row.get("NetPriceQuantity") or 1),
        )


@dataclass(frozen=True)
class LineResult:
    item: str
    material: str
    unit: str
    ordered_qty: float
    received_qty: float
    invoiced_qty: float
    expected_amount: float
    invoiced_amount: float
    status: LineStatus


@dataclass(frozen=True)
class MatchResult:
    purchase_order: str
    supplier: str
    currency: str
    status: LineStatus
    lines: list[LineResult]


def three_way_match(
    po_header: Row,
    po_items: list[Row],
    goods_receipts: list[Row],
    invoice_items: list[Row],
) -> MatchResult:
    received: dict[str, float] = defaultdict(float)
    for gr in goods_receipts:
        received[gr["PurchaseOrderItem"]] += float(gr["QuantityInEntryUnit"])

    invoiced_qty: dict[str, float] = defaultdict(float)
    invoiced_amt: dict[str, float] = defaultdict(float)
    for inv in invoice_items:
        invoiced_qty[inv["PurchaseOrderItem"]] += float(inv["QuantityInPurchaseOrderUnit"])
        invoiced_amt[inv["PurchaseOrderItem"]] += float(inv["SupplierInvoiceItemAmount"])

    lines: list[LineResult] = []
    for row in po_items:
        line = PoLine.from_sap(row)
        rec, inv_q, inv_a = received[line.item], invoiced_qty[line.item], invoiced_amt[line.item]
        expected = round(inv_q * line.net_price / line.price_unit, 2)
        if rec <= QTY_TOLERANCE:
            status = LineStatus.NOT_RECEIVED
        elif inv_q <= QTY_TOLERANCE:
            status = LineStatus.NOT_INVOICED
        elif abs(rec - inv_q) > QTY_TOLERANCE or abs(rec - line.ordered_qty) > QTY_TOLERANCE:
            status = LineStatus.QTY_VARIANCE
        elif expected and abs(inv_a - expected) / expected * 100 > PRICE_TOLERANCE_PCT:
            status = LineStatus.PRICE_VARIANCE
        else:
            status = LineStatus.MATCHED
        lines.append(
            LineResult(
                item=line.item,
                material=line.material,
                unit=line.unit,
                ordered_qty=line.ordered_qty,
                received_qty=round(rec, 3),
                invoiced_qty=round(inv_q, 3),
                expected_amount=expected,
                invoiced_amount=round(inv_a, 2),
                status=status,
            )
        )

    overall = (
        LineStatus.MATCHED
        if lines and all(line.status == LineStatus.MATCHED for line in lines)
        else next(
            (line.status for line in lines if line.status != LineStatus.MATCHED),
            LineStatus.NOT_RECEIVED,
        )
    )
    return MatchResult(
        purchase_order=po_header["PurchaseOrder"],
        supplier=po_header["Supplier"],
        currency=po_header.get("DocumentCurrency", "USD"),
        status=overall,
        lines=lines,
    )
