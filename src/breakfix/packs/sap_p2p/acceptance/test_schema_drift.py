from breakfix.packs.sap_p2p.stack import make_stack


async def test_match_works_after_po_api_field_rename():
    async with make_stack(faults={"po_api_v2_field_rename": {}}) as s:
        r = await s.bff.get("/api/purchase-orders/4500000001/three-way-match")
        assert r.status_code == 200, r.text
        assert r.json()["status"] == "MATCHED"


async def test_match_still_works_on_old_api_version():
    async with make_stack() as s:
        r = await s.bff.get("/api/purchase-orders/4500000001/three-way-match")
        assert r.status_code == 200
        assert r.json()["status"] == "MATCHED"
