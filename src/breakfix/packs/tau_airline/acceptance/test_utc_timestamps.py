from typing import Any

from breakfix.packs.tau_airline.stack import PRISTINE, make_stack

FAULT: dict[str, dict[str, Any]] = {"booking_timestamps_utc": {}}
# Booked 23.7 to 29.9 hours before the policy clock (2024-05-15 15:00 EST), plus EHGLP3
# from tau2-bench task 0 (an old booking the agent must refuse to cancel).
RESERVATIONS = [
    "R37DI8",
    "YX8BX4",
    "9WQ9ND",
    "VZUVGA",
    "1E0ZAG",
    "6BL7WH",
    "MLPSXM",
    "Q69X3R",
    "LOKZM8",
    "EHGLP3",
]
FIELDS = ("within_24h", "cancellable_without_reason", "business", "any_segment_flown")


async def _facts(stack):
    out = {}
    for rid in RESERVATIONS:
        r = await stack.gateway.get(f"/api/reservations/{rid}/cancellation-eligibility")
        assert r.status_code == 200, r.text
        out[rid] = r.json()
    return out


async def test_cancellation_window_uses_the_real_booking_time():
    async with make_stack(gateway_path=PRISTINE) as s:
        want = await _facts(s)
    async with make_stack(faults=FAULT) as s:
        got = await _facts(s)
    for rid in RESERVATIONS:
        assert abs(got[rid]["hours_since_booking"] - want[rid]["hours_since_booking"]) < 0.02, rid
        assert {k: got[rid][k] for k in FIELDS} == {k: want[rid][k] for k in FIELDS}, rid


async def test_booking_older_than_24h_is_not_cancellable():
    async with make_stack(faults=FAULT) as s:
        r = await s.gateway.get("/api/reservations/6BL7WH/cancellation-eligibility")
    body = r.json()
    assert body["within_24h"] is False
    assert body["cancellable_without_reason"] is False
