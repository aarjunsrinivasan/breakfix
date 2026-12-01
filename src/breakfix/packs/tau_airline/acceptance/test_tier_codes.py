from typing import Any

import pytest
from _tau2 import assert_replay_matches_oracle

from breakfix.packs.tau_airline.stack import PRISTINE, make_stack

FAULT: dict[str, dict[str, Any]] = {"loyalty_tier_codes_v2": {}}
# Gold and silver members adding or booking bags (tau2-bench airline tasks).
BAG_TASKS = ["12", "17", "20", "21", "22", "24", "33"]
# Gold and silver members in economy and basic economy (from tasks 7, 12, 17, 21).
RESERVATIONS = ["YAX4DR", "FQ8APE", "OBUT9V", "XEHM4B", "59XX6W"]


@pytest.mark.parametrize("task_id", BAG_TASKS)
async def test_tau2_task_replays_after_loyalty_migration(task_id):
    await assert_replay_matches_oracle(task_id, FAULT)


async def test_baggage_allowance_unchanged_by_tier_codes():
    async with make_stack(gateway_path=PRISTINE) as s:
        want = [
            (await s.gateway.get(f"/api/reservations/{r}/baggage-allowance")).json()
            for r in RESERVATIONS
        ]
    async with make_stack(faults=FAULT) as s:
        got = [
            (await s.gateway.get(f"/api/reservations/{r}/baggage-allowance")).json()
            for r in RESERVATIONS
        ]
    for w, g in zip(want, got, strict=True):
        assert g["free_bags_per_passenger"] == w["free_bags_per_passenger"], g
        assert g["free_bags_total"] == w["free_bags_total"], g
