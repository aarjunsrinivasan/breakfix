from breakfix.packs.sap_p2p.stack import make_stack


async def test_receipts_in_base_unit_are_converted_to_order_unit():
    async with make_stack(faults={"gr_entry_unit_each": {}}) as s:
        r = await s.bff.get("/api/purchase-orders/4500000003/three-way-match")
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["status"] == "MATCHED"
        fasteners = next(line for line in body["lines"] if line["item"] == "00010")
        assert fasteners["unit"] == "BOX"
        assert fasteners["received_qty"] == 5


async def test_same_unit_receipts_unchanged():
    async with make_stack() as s:
        r = await s.bff.get("/api/purchase-orders/4500000001/three-way-match")
        assert r.json()["status"] == "MATCHED"
