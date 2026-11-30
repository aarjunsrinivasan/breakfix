from breakfix.packs.sap_p2p.stack import make_stack


async def test_large_po_returns_all_lines_with_server_paging():
    async with make_stack(faults={"server_page_cap": {"page_cap": 5}}) as s:
        r = await s.bff.get("/api/purchase-orders/4500000002/three-way-match")
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["line_count"] == 12
        assert sorted({line["item"] for line in body["lines"]}) == [
            f"{(i + 1) * 10:05d}" for i in range(12)
        ]


async def test_tiny_page_cap_still_matches():
    async with make_stack(faults={"server_page_cap": {"page_cap": 2}}) as s:
        r = await s.bff.get("/api/purchase-orders/4500000002/three-way-match")
        assert r.status_code == 200
        baseline_status = r.json()["status"]
    async with make_stack() as s:
        expected = (await s.bff.get("/api/purchase-orders/4500000002/three-way-match")).json()
    assert baseline_status == expected["status"]
