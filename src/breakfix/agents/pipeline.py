"""Two alternatives to the Incident Commander, for comparing designs on the same scenarios.

``pipeline``: Python does the routing. The same specialist agents diagnose (A2A), fix
(Agent SDK session) and write the regression test (A2A). breakfix itself runs that test and
the smoke suite, and sends failures back to the fixer at most ``MAX_RETRIES`` times. The
RCA is built from the structured diagnosis, so routing costs no model calls.

``solo``: one agent with the diagnoser's and the fixer's permissions, plus writing and
running a regression test. It does not see the verifier's fault catalog, which would give
the diagnosis away.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from claude_agent_sdk import create_sdk_mcp_server
from pydantic import ValidationError

from breakfix.core.models import RCA, RegressionCheck
from breakfix.core.workspace import check_regression_test, run_workspace_tests, workspace_diff

from .a2a_client import RemoteAgents
from .commander import CommanderResult, Incident, incident_tools
from .events import EventSink, summarize
from .policy import AgentPolicy
from .prompts import code_fixer_prompt, context, fixer_request, solo_prompt, verifier_request
from .runtime import AgentRun, run_agent

if TYPE_CHECKING:
    from breakfix.core.pack import ScenarioPack

MAX_RETRIES = 2  # same budget the commander is given: 1 fix + 2 more attempts
AgentRunner = Callable[..., Awaitable[AgentRun]]


def _usage(run: AgentRun) -> dict[str, Any]:
    return {"cost_usd": run.cost_usd, "turns": run.turns, "tool_calls": run.tool_calls}


def _changed_files(diff: str) -> list[str]:
    return sorted(set(re.findall(r"^\+\+\+ b/(\S+)", diff, re.M)))


def rca_from_diagnosis(
    diagnosis: dict[str, Any],
    fix_summary: str,
    files_changed: list[str],
    regression: RegressionCheck,
    smoke_passed: bool,
) -> RCA:
    """Deterministic mapping from the diagnoser's structured output to the graded RCA."""
    if regression.present:
        test = (
            f"fails before the fix: {regression.fails_on_baseline}, "
            f"passes after: {regression.passes_on_patched}"
        )
    else:
        test = "no regression test"
    return RCA(
        summary=diagnosis["hypothesis"],
        category=diagnosis["category"],
        component=diagnosis["component"],
        root_cause=diagnosis["latent_defect"],
        trigger=diagnosis["environmental_trigger"],
        evidence=diagnosis["evidence"],
        fix_summary=fix_summary,
        files_changed=files_changed,
        verification=f"Checked by breakfix: regression test {test}; smoke suite "
        f"{'passed' if smoke_passed else 'failed'}.",
        confidence=min(max(float(diagnosis.get("confidence", 0)), 0.0), 1.0),
    )


class IncidentPipeline:
    """Fixed sequence: diagnose -> fix -> regression test -> checks -> bounded retry."""

    owner = "pipeline"

    def __init__(
        self,
        pack: ScenarioPack,
        sink: EventSink,
        remote: RemoteAgents | None = None,
        runner: AgentRunner = run_agent,
    ) -> None:
        self.pack, self.sink, self.runner = pack, sink, runner
        registry = pack.registry
        self.fixer_policy = registry["code-fixer"]
        self.diagnoser = pack.agent_for_role("diagnoser") or ""
        self.verifier = pack.agent_for_role("verifier")
        names = [n for n in (self.diagnoser, self.verifier) if n]
        self.remote = remote or RemoteAgents({n: registry[n].url for n in names})

    def _progress(self, agent: str, text: str) -> None:
        self.sink.emit("a2a_update", agent, text=text)

    async def _delegate(
        self, agent: str, request: str, incident: Incident, state: CommanderResult
    ) -> dict[str, Any] | None:
        self.sink.emit("a2a_delegate", self.owner, to=agent, request=summarize(request, 800))
        try:
            res = await self.remote.delegate(
                agent,
                request,
                {"run_id": incident.run_id, "workspace": str(incident.workspace)},
                on_update=lambda text: self._progress(agent, text),
            )
        except Exception as exc:  # noqa: BLE001 - a failed step ends the run, not the harness
            self.sink.emit("a2a_error", self.owner, to=agent, error=str(exc))
            return None
        state.delegations.append({"agent": agent, "state": res.state, "data": res.data})
        self.sink.emit(
            "a2a_result",
            agent,
            state=res.state,
            text=summarize(res.text, 1500),
            data=summarize(res.data, 1500),
        )
        result = res.data.get("result")
        return result if isinstance(result, dict) else None

    async def _fix(
        self, ws: Path, ticket: str, diagnosis: str, feedback: str | None, state: CommanderResult
    ) -> str:
        app_dir = self.pack.app_dirname
        run = await self.runner(
            policy=self.fixer_policy,
            system_prompt=f"{code_fixer_prompt(app_dir)}\n"
            f"{context(self.pack.domain_brief, app_dir)}",
            prompt=fixer_request(ticket, diagnosis, feedback),
            workspace=ws,
            sink=self.sink,
        )
        state.delegations.append(
            {"agent": "code-fixer", "state": "completed", "data": {"usage": _usage(run)}}
        )
        return run.text

    async def _checks(self, ws: Path) -> tuple[RegressionCheck, bool, str]:
        regression = await asyncio.to_thread(check_regression_test, ws)
        smoke_rc, smoke_out = await asyncio.to_thread(run_workspace_tests, ws, "tests_smoke")
        self.sink.emit(
            "pipeline_checks",
            self.owner,
            regression_test_valid=regression.valid,
            fails_on_baseline=regression.fails_on_baseline,
            passes_on_patched=regression.passes_on_patched,
            smoke_passed=smoke_rc == 0,
        )
        return regression, smoke_rc == 0, smoke_out

    async def run(self, incident: Incident) -> CommanderResult:
        state = CommanderResult(rca=None, run=None)
        ws = incident.workspace
        ticket = json.dumps(incident.ticket(), indent=1)

        diagnosis = await self._delegate(
            self.diagnoser,
            f"Diagnose the root cause of this incident.\n\n{ticket}",
            incident,
            state,
        )
        if diagnosis is None:
            self.sink.emit("pipeline_stopped", self.owner, reason="no structured diagnosis")
            return state
        diag_text = json.dumps(diagnosis, indent=1)

        fix_summary = await self._fix(ws, ticket, diag_text, None, state)
        if self.verifier:
            await self._delegate(
                self.verifier, verifier_request(ticket, diag_text, fix_summary), incident, state
            )

        regression, smoke_ok, smoke_out = await self._checks(ws)
        for attempt in range(1, MAX_RETRIES + 1):
            # A test that passes on the broken code can't judge the fix: gate on smoke only.
            test_says_broken = regression.fails_on_baseline and not regression.passes_on_patched
            if smoke_ok and not test_says_broken:
                break
            feedback = "\n\n".join(
                out
                for bad, out in (
                    (test_says_broken, regression.patched_output),
                    (not smoke_ok, smoke_out),
                )
                if bad
            )
            self.sink.emit("pipeline_retry", self.owner, attempt=attempt)
            fix_summary = await self._fix(ws, ticket, diag_text, feedback[-3000:], state)
            regression, smoke_ok, smoke_out = await self._checks(ws)

        files = _changed_files(workspace_diff(ws, self.pack.app_dirname))
        try:
            rca = rca_from_diagnosis(diagnosis, fix_summary, files, regression, smoke_ok)
        except (KeyError, TypeError, ValueError, ValidationError) as exc:
            self.sink.emit("pipeline_stopped", self.owner, reason=f"diagnosis not an RCA: {exc}")
            return state
        if errors := self.pack.taxonomy.check(rca.category, rca.component):
            self.sink.emit("pipeline_stopped", self.owner, reason="; ".join(errors))
            return state
        state.rca = rca
        self.sink.emit("rca_submitted", self.owner, rca=rca.model_dump(mode="json"))
        return state


def solo_policy(pack: ScenarioPack) -> AgentPolicy:
    """Union of the diagnoser's and fixer's permissions, plus writing and running tests."""
    registry = pack.registry
    diag = registry[pack.agent_for_role("diagnoser") or ""]
    fixer = registry["code-fixer"]
    verifier_name = pack.agent_for_role("verifier")
    bash = registry[verifier_name].bash_allow if verifier_name else []
    tools = list(dict.fromkeys([*diag.builtin_tools, *fixer.builtin_tools, "Bash"]))
    return AgentPolicy(
        name="solo-responder",
        description="Works the incident alone: diagnosis, fix, regression test, RCA.",
        transport="in-process",
        builtin_tools=tools,
        mcp_tools={**diag.mcp_tools, "incident": ["*"]},
        read_roots=["{workspace}"],  # not ../verifier_kit: it names the upstream change
        write_roots=[*fixer.write_roots, "{workspace}/tests_regression"],
        bash_allow=bash or ["uv run pytest", "pytest", "python -m pytest"],
    )


class SoloResponder:
    """Single-agent baseline."""

    def __init__(self, pack: ScenarioPack, sink: EventSink, runner: AgentRunner = run_agent):
        self.pack, self.sink, self.runner = pack, sink, runner
        self.policy = solo_policy(pack)

    async def run(self, incident: Incident) -> CommanderResult:
        state = CommanderResult(rca=None, run=None)
        get_incident, submit_rca = incident_tools(
            incident, state, self.pack, self.sink, self.policy.name
        )
        app_dir = self.pack.app_dirname
        state.run = await self.runner(
            policy=self.policy,
            system_prompt=solo_prompt(context(self.pack.domain_brief, app_dir), app_dir),
            prompt=f"New incident {incident.run_id} ({incident.severity}): {incident.title}\n\n"
            f"User report:\n{incident.report}\n\nWork it to resolution and submit the RCA.",
            workspace=incident.workspace,
            sink=self.sink,
            mcp_modules=self.pack.mcp_servers,
            extra_mcp={
                "incident": create_sdk_mcp_server("incident", "1.0.0", [get_incident, submit_rca])
            },
        )
        return state
