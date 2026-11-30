import asyncio

from breakfix.packs.sap_p2p.stack import make_stack


async def test_availability_recovers_from_transient_503s():
    faults = {"stock_api_degraded": {"latency_ms": 50, "fail_pattern": [True, True, False]}}
    async with make_stack(faults=faults) as s:
        r = await s.bff.get("/api/parts/NM-LIDAR-360/availability")
        assert r.status_code == 200, r.text


async def test_persistent_outage_fails_fast_not_hangs():
    faults = {"stock_api_degraded": {"latency_ms": 10, "fail_pattern": [True]}}
    async with make_stack(faults=faults) as s:
        r = await asyncio.wait_for(s.bff.get("/api/parts/NM-LIDAR-360/availability"), 15)
        assert r.status_code in (502, 503, 504)


async def test_non_retryable_errors_are_not_retried():
    async with make_stack() as s:
        r = await s.bff.get("/api/purchase-orders/4599999999/three-way-match")
        assert r.status_code == 502
