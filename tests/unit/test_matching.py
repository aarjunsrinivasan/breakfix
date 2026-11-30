from breakfix.packs.sap_p2p.portal_bff.matching import LineStatus, three_way_match

HEADER = {"PurchaseOrder": "1", "Supplier": "S", "DocumentCurrency": "USD"}


def item(no, qty=10, price=2.0, unit="EA"):
    return {
        "PurchaseOrderItem": no,
        "Material": "M",
        "OrderQuantity": qty,
        "PurchaseOrderQuantityUnit": unit,
        "NetPriceAmount": price,
        "NetPriceQuantity": 1,
    }


def gr(no, qty):
    return {"PurchaseOrderItem": no, "QuantityInEntryUnit": qty, "EntryUnit": "EA", "Material": "M"}


def inv(no, qty, amount):
    return {
        "PurchaseOrderItem": no,
        "QuantityInPurchaseOrderUnit": qty,
        "SupplierInvoiceItemAmount": amount,
    }


def test_matched():
    r = three_way_match(HEADER, [item("10")], [gr("10", 10)], [inv("10", 10, 20.0)])
    assert r.status == LineStatus.MATCHED


def test_statuses():
    items = [item("10"), item("20"), item("30"), item("40")]
    grs = [gr("20", 10), gr("30", 7), gr("40", 10)]
    invs = [inv("30", 7, 14.0), inv("40", 10, 30.0)]
    r = three_way_match(HEADER, items, grs, invs)
    assert [line.status for line in r.lines] == [
        LineStatus.NOT_RECEIVED,
        LineStatus.NOT_INVOICED,
        LineStatus.QTY_VARIANCE,
        LineStatus.PRICE_VARIANCE,
    ]
    assert r.status == LineStatus.NOT_RECEIVED
