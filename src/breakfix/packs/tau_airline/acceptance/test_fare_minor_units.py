from typing import Any

import pytest
from _tau2 import assert_replay_matches_oracle

from breakfix.packs.tau_airline.stack import PRISTINE, make_stack

FAULT: dict[str, dict[str, Any]] = {"fares_minor_units": {}}
BOOKINGS = ["8", "14", "20", "23", "24", "25", "29", "35"]
FLIGHT_CHANGES = ["11", "15", "16", "18", "21", "30", "33"]
SEARCH = {"origin": "JFK", "destination": "SFO", "date": "2024-05-24"}


async def test_search_shows_prices_in_dollars_after_pricing_v2():
    async with make_stack(gateway_path=PRISTINE) as s:
        want = (await s.gateway.get("/api/flights/search", params=SEARCH)).json()
    async with make_stack(faults=FAULT) as s:
        got = (await s.gateway.get("/api/flights/search", params=SEARCH)).json()
    assert want, "no flights in the reference search"
    assert [f["prices"] for f in got] == [f["prices"] for f in want]


@pytest.mark.parametrize("task_id", BOOKINGS + FLIGHT_CHANGES)
async def test_tau2_task_replays_under_pricing_v2(task_id):
    await assert_replay_matches_oracle(task_id, FAULT)
