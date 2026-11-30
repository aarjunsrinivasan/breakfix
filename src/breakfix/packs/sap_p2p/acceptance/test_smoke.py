"""Release-gate smoke paths (high-traffic flows). Must pass with no faults injected."""

from breakfix.packs.sap_p2p.stack import make_stack


async def test_three_way_match_happy_path():
    async with make_stack() as s:
        r = await s.bff.get("/api/purchase-orders/4500000001/three-way-match")
        assert r.status_code == 200
        body = r.json()
        assert body["status"] == "MATCHED"
        assert body["line_count"] == 3


async def test_alt_unit_po_matches_without_faults():
    async with make_stack() as s:
        r = await s.bff.get("/api/purchase-orders/4500000003/three-way-match")
        assert r.status_code == 200
        assert r.json()["status"] == "MATCHED"


async def test_large_po_returns_all_lines():
    async with make_stack() as s:
        r = await s.bff.get("/api/purchase-orders/4500000002/three-way-match")
        assert r.status_code == 200
        assert r.json()["line_count"] == 12


async def test_part_availability():
    async with make_stack() as s:
        r = await s.bff.get("/api/parts/NM-LIDAR-360/availability")
        assert r.status_code == 200
        assert r.json()["total_unrestricted"] > 0


async def test_post_goods_receipt():
    async with make_stack() as s:
        body = {"purchase_order": "4500000004", "item": "00010", "quantity": 2}
        first = await s.bff.post("/api/goods-receipts", json=body)
        second = await s.bff.post("/api/goods-receipts", json=body)
        assert first.status_code == 201
        assert second.status_code == 201


async def test_unknown_po_is_reported_as_upstream_error():
    async with make_stack() as s:
        r = await s.bff.get("/api/purchase-orders/4599999999/three-way-match")
        assert r.status_code == 502
        assert r.json()["detail"]["sap_status"] == 404
