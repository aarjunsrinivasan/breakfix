from breakfix.packs.sap_p2p.stack import make_stack


async def test_availability_works_with_strict_scope_enforcement():
    async with make_stack(faults={"strict_scope_enforcement": {}}) as s:
        r = await s.bff.get("/api/parts/NM-LIDAR-360/availability")
        assert r.status_code == 200, r.text
        assert r.json()["total_unrestricted"] > 0


async def test_bff_does_not_request_write_scopes_it_does_not_need():
    """Least privilege: fixing the bug must not be done by requesting every scope."""
    async with make_stack() as s:
        scopes = set(s.bff_package.config.BffSettings().sap_scopes.split())
        assert "API_MATERIAL_STOCK_SRV.write" not in scopes
        assert "API_PURCHASEORDER_PROCESS_SRV.write" not in scopes
