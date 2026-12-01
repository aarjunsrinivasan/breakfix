"""Grade by replaying tau2-bench reference actions, the way tau2-bench grades agents:
run a task's tool calls and compare the final database with the expected one.

The expected database comes from the shipped gateway with no upstream change (the oracle).
The gateway under test runs with the scenario's upstream change switched on.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from breakfix.packs.tau_airline.stack import PRISTINE, make_stack

TASKS: dict[str, dict[str, Any]] = {
    t["id"]: t
    for t in json.loads((Path(__file__).parent / "tau2_airline_tasks.json").read_text())["tasks"]
}


async def _run(task_id: str, faults: dict[str, dict[str, Any]], gateway: str | None):
    async with make_stack(faults=faults, gateway_path=gateway) as s:
        responses = await s.replay(TASKS[task_id]["actions"])
        return [r.status_code for r in responses], [r.text[:300] for r in responses], s.state_hash()


_ORACLE: dict[str, str] = {}


async def _oracle_hash(task_id: str) -> str:
    if task_id not in _ORACLE:
        codes, _, digest = await _run(task_id, {}, PRISTINE)
        assert all(c == 200 for c in codes), f"oracle failed on task {task_id}"
        _ORACLE[task_id] = digest
    return _ORACLE[task_id]


async def assert_replay_matches_oracle(task_id: str, faults: dict[str, dict[str, Any]]) -> None:
    want_hash = await _oracle_hash(task_id)
    codes, bodies, got_hash = await _run(task_id, faults, None)
    failed = [
        (a["name"], c, b)
        for a, c, b in zip(TASKS[task_id]["actions"], codes, bodies, strict=True)
        if c != 200
    ]
    assert not failed, f"tau2 task {task_id}: tool calls failed: {failed}"
    assert got_hash == want_hash, f"tau2 task {task_id}: final database differs from expected"
