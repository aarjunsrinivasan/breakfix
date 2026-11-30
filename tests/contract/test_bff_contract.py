"""Contract: portal BFF API shapes the browser UI relies on."""


async def test_three_way_match_shape(stack):
    r = await stack.bff.get("/api/purchase-orders/4500000001/three-way-match")
    body = r.json()
    assert r.headers["x-correlation-id"].startswith("corr-")
    assert {"purchase_order", "supplier", "currency", "status", "lines", "line_count"} <= set(body)
    assert {
        "item",
        "material",
        "unit",
        "ordered_qty",
        "received_qty",
        "invoiced_qty",
        "status",
    } <= set(body["lines"][0])


async def test_correlation_id_is_propagated(stack):
    r = await stack.bff.get(
        "/api/parts/NM-CAM-8MP/availability", headers={"x-correlation-id": "corr-abc"}
    )
    assert r.headers["x-correlation-id"] == "corr-abc"


async def test_validation_errors(stack):
    r = await stack.bff.post(
        "/api/goods-receipts", json={"purchase_order": "x", "item": "1", "quantity": -1}
    )
    assert r.status_code == 422


async def test_unhandled_errors_use_json_envelope(stack):
    stack.enable("po_api_v2_field_rename")
    r = await stack.bff.get(
        "/api/purchase-orders/4500000001/three-way-match", headers={"x-correlation-id": "c-9"}
    )
    assert r.status_code == 500
    assert r.json()["detail"] == {"message": "Internal server error", "correlation_id": "c-9"}
