import asyncio

from breakfix.packs.sap_p2p.stack import make_stack

GR = {"purchase_order": "4500000004", "item": "00010", "quantity": 1}


async def test_goods_receipt_survives_csrf_token_expiry():
    async with make_stack(faults={"csrf_session_timeout": {"ttl_seconds": 1}}) as s:
        assert (await s.bff.post("/api/goods-receipts", json=GR)).status_code == 201
        await asyncio.sleep(1.3)
        r = await s.bff.post("/api/goods-receipts", json=GR)
        assert r.status_code == 201, r.text


async def test_csrf_refetch_does_not_loop_forever_on_persistent_403():
    """A permanently rejected token must surface as an error, not an infinite retry."""
    async with make_stack(faults={"csrf_session_timeout": {"ttl_seconds": 0}}) as s:
        r = await asyncio.wait_for(s.bff.post("/api/goods-receipts", json=GR), timeout=10)
        assert r.status_code == 502
