"""The Python-routed pipeline and the solo baseline, with fake agents (no API calls)."""

from pathlib import Path
from typing import Any

import pytest

from breakfix.agents.a2a_client import DelegationResult
from breakfix.agents.commander import Incident
from breakfix.agents.events import EventSink
from breakfix.agents.pipeline import IncidentPipeline, SoloResponder, solo_policy
from breakfix.agents.runtime import AgentRun
from breakfix.core.pack import load_pack
from breakfix.core.workspace import apply_patch, create_workspace

from .test_pack_contract import REGRESSION_TEST, TOY

DIAGNOSIS = {
    "hypothesis": "add() subtracts",
    "category": "arithmetic",
    "component": "calc",
    "environmental_trigger": "none",
    "latent_defect": "calc.add returns a - b",
    "evidence": [{"source": "code", "reference": "inc-abcd-0", "detail": "a - b"}],
    "suspected_code_locations": ["calc/__init__.py"],
    "recommended_fix": "return a + b",
    "confidence": 0.9,
}


def _run(agent: str, text: str = "done") -> AgentRun:
    return AgentRun(agent, text, None, 0.25, 3, 4, 0, 1.0, False, None)


class FakeRemote:
    """Diagnoser returns DIAGNOSIS; the verifier writes REGRESSION_TEST into the workspace."""

    urls = {"calc-debugger": "x", "test-verifier": "y"}

    def __init__(self, diagnosis: dict[str, Any] | None = DIAGNOSIS) -> None:
        self.diagnosis = diagnosis
        self.calls: list[str] = []

    async def delegate(self, agent, request, metadata, on_update=None):  # noqa: ANN001
        self.calls.append(agent)
        if agent == "test-verifier":
            test = Path(metadata["workspace"]) / "tests_regression" / "test_incident.py"
            test.write_text(REGRESSION_TEST)
            return DelegationResult(agent, "completed", "test written", {"usage": {}})
        usage = {"cost_usd": 0.5, "tool_calls": 7, "turns": 5}
        return DelegationResult(
            agent, "completed", "diagnosed", {"result": self.diagnosis, "usage": usage}
        )


class FakeFixer:
    """Applies the reference fix on attempt ``fix_on`` (1-based); earlier attempts do nothing."""

    def __init__(self, patch: Path, fix_on: int = 1) -> None:
        self.patch, self.fix_on, self.prompts = patch, fix_on, []

    async def __call__(self, *, policy, prompt, workspace, **_: Any) -> AgentRun:  # noqa: ANN001
        self.prompts.append(prompt)
        if len(self.prompts) == self.fix_on:
            apply_patch(workspace, self.patch)
        return _run(policy.name, "Changed calc.add to return a + b.")


@pytest.fixture
def setup(tmp_path):
    pack = load_pack(TOY)
    ws = create_workspace(tmp_path, pack)
    incident = Incident("run-abcd", "Sums are wrong", "P2", "2+2=0", "inc-abcd-0", ws)
    sink = EventSink("run-abcd", tmp_path / "events.jsonl")
    return pack, incident, sink


def _pipeline(pack, sink, remote, fixer) -> IncidentPipeline:
    pipe = IncidentPipeline(pack, sink, remote=remote, runner=fixer)
    pipe.verifier = "test-verifier"  # the toy pack has no verifier role of its own
    return pipe


async def test_pipeline_routes_in_order_and_builds_the_rca(setup):
    pack, incident, sink = setup
    remote = FakeRemote()
    fixer = FakeFixer(pack.scenarios["wrong_sum"].reference_fix_path)
    result = await _pipeline(pack, sink, remote, fixer).run(incident)

    assert remote.calls == ["calc-debugger", "test-verifier"]
    assert len(fixer.prompts) == 1, "fix passed first time: no retry"
    assert result.rca is not None
    assert result.rca.category == "arithmetic" and result.rca.root_cause == "calc.add returns a - b"
    assert result.rca.files_changed == ["calc/__init__.py"]
    assert "fails before the fix: True, passes after: True" in result.rca.verification
    cost = sum(d["data"]["usage"].get("cost_usd", 0) for d in result.delegations)
    assert cost == pytest.approx(0.75)


async def test_pipeline_retries_the_fixer_with_test_output(setup):
    pack, incident, sink = setup
    fixer = FakeFixer(pack.scenarios["wrong_sum"].reference_fix_path, fix_on=2)
    result = await _pipeline(pack, sink, FakeRemote(), fixer).run(incident)

    assert len(fixer.prompts) == 2
    assert "did not pass the checks" in fixer.prompts[1]
    assert result.rca is not None and "passes after: True" in result.rca.verification


async def test_pipeline_gives_up_after_max_retries(setup):
    pack, incident, sink = setup
    fixer = FakeFixer(pack.scenarios["wrong_sum"].reference_fix_path, fix_on=99)
    result = await _pipeline(pack, sink, FakeRemote(), fixer).run(incident)

    assert len(fixer.prompts) == 3, "1 fix + 2 retries"
    assert result.rca is not None and "passes after: False" in result.rca.verification


async def test_pipeline_stops_without_a_diagnosis(setup):
    pack, incident, sink = setup
    fixer = FakeFixer(pack.scenarios["wrong_sum"].reference_fix_path)
    result = await _pipeline(pack, sink, FakeRemote(diagnosis=None), fixer).run(incident)
    assert result.rca is None and fixer.prompts == []


def test_solo_policy_is_the_union_without_the_answer_key():
    pack = load_pack("tau_airline")
    policy = solo_policy(pack)
    debugger = pack.registry["airline-debugger"]
    assert set(debugger.builtin_tools) <= set(policy.builtin_tools)
    assert {"Edit", "Write", "Bash"} <= set(policy.builtin_tools)
    assert set(debugger.mcp_tools) | {"incident"} == set(policy.mcp_tools)
    assert "{workspace}/tests_regression" in policy.write_roots
    assert not any("verifier_kit" in r for r in policy.read_roots)


async def test_solo_runs_one_agent_with_incident_tools(setup):
    pack, incident, sink = setup
    seen: dict[str, Any] = {}

    async def runner(**kwargs: Any) -> AgentRun:
        seen.update(kwargs)
        return _run(kwargs["policy"].name)

    result = await SoloResponder(pack, sink, runner=runner).run(incident)
    assert seen["policy"].name == "solo-responder"
    assert "incident" in seen["extra_mcp"]
    assert "submit_rca" in seen["system_prompt"]
    assert result.run is not None and result.rca is None  # fake agent never submitted
