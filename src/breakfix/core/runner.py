"""Scenario runner: reset -> inject -> reproduce -> investigate+fix -> grade -> report."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

import httpx

from breakfix.agents.commander import CommanderResult, Incident, IncidentCommander
from breakfix.agents.events import EventSink, summarize
from breakfix.agents.pipeline import IncidentPipeline, SoloResponder
from breakfix.telemetry.store import TelemetryStore

from .config import Settings, get_settings
from .evaluator import score_run
from .models import (
    RCA,
    Evidence,
    Mode,
    RunReport,
    RunUsage,
    Scenario,
    TriggerOutcome,
)
from .pack import EnvironmentAdmin, ScenarioPack, load_pack
from .reports import write_run_report
from .workspace import (
    apply_patch,
    check_regression_test,
    create_workspace,
    run_pytest,
    workspace_diff,
)


class Responder(Protocol):
    async def run(self, incident: Incident) -> CommanderResult: ...


def new_run_id(scenario_id: str) -> str:
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    return f"{scenario_id}-{stamp}-{uuid.uuid4().hex[:4]}"


class ScenarioRunner:
    """Runs one scenario at a time. Faults are global to the environment, so callers must
    not run two scenarios concurrently against the same stack."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        pack: ScenarioPack | None = None,
        app_http: httpx.AsyncClient | None = None,
        environment: EnvironmentAdmin | None = None,
        commander_factory: Callable[[EventSink], IncidentCommander] | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.pack = pack or load_pack()
        self.scenarios = self.pack.scenarios
        self.app = app_http or httpx.AsyncClient(base_url=self.pack.app_url(), timeout=60)
        self.environment = environment or self.pack.environment()
        self.telemetry = TelemetryStore(self.settings.telemetry_dir)
        self.commander_factory = commander_factory or (
            lambda sink: IncidentCommander(self.pack, sink)
        )
        self.responder_factories: dict[str, Callable[[EventSink], Responder]] = {
            "live": self.commander_factory,
            "pipeline": lambda sink: IncidentPipeline(self.pack, sink),
            "solo": lambda sink: SoloResponder(self.pack, sink),
        }

    async def aclose(self) -> None:
        await self.app.aclose()
        await self.environment.aclose()

    # ------------------------------------------------------------------ steps
    async def _reproduce(
        self, scenario: Scenario, run_id: str, sink: EventSink
    ) -> tuple[list[TriggerOutcome], str | None]:
        """Drive the user-facing app to reproduce the symptom; return outcomes + symptom id."""
        outcomes: list[TriggerOutcome] = []
        symptom: str | None = None
        for i, step in enumerate(scenario.trigger):
            if step.sleep:
                await asyncio.sleep(step.sleep)
                continue
            if not (step.method and step.path):
                raise ValueError(f"{scenario.id}: trigger step {i} needs method and path")
            corr = f"inc-{run_id[-4:]}-{i}"
            resp = await self.app.request(
                step.method, step.path, json=step.json_body, headers={"x-correlation-id": corr}
            )
            outcome = TriggerOutcome(
                method=step.method,
                path=step.path,
                status=resp.status_code,
                expected_status=step.expect_status,
                correlation_id=corr,
                symptom=step.symptom,
                response=summarize(resp.text, 600),
            )
            outcomes.append(outcome)
            sink.emit("trigger", "harness", **outcome.model_dump())
            if step.symptom:
                symptom = corr
        return outcomes, symptom

    async def run(
        self, scenario_id: str, mode: Mode = "live", run_id: str | None = None
    ) -> RunReport:
        scenario = self.scenarios[scenario_id]
        run_id = run_id or new_run_id(scenario_id)
        run_dir = self.settings.runs_dir / run_id
        run_dir.mkdir(parents=True, exist_ok=True)
        sink = EventSink(run_id, run_dir / "events.jsonl")
        sink.emit("run_started", "harness", scenario=scenario.id, mode=mode, pack=self.pack.name)
        started = asyncio.get_running_loop().time()

        report = RunReport(
            run_id=run_id,
            scenario_id=scenario.id,
            scenario_title=scenario.title,
            mode=mode,
            pack=self.pack.name,
            started_at=datetime.now(UTC).isoformat(timespec="seconds"),
        )
        try:
            await self.environment.reset()
            self.telemetry.clear()
            for fault in scenario.faults:
                await self.environment.inject(fault.id, fault.params)
            sink.emit("faults_injected", "harness", count=len(scenario.faults))

            report.triggers, report.symptom_correlation_id = await self._reproduce(
                scenario, run_id, sink
            )
            if not all(
                t.expected_status is None or t.status == t.expected_status for t in report.triggers
            ):
                report.status = "invalid"
                report.error = "Symptom did not reproduce as expected (environment drift?)"
                sink.emit("run_invalid", "harness", error=report.error)
            else:
                report.incident = scenario.report.format(
                    correlation_id=report.symptom_correlation_id
                )
                workspace = create_workspace(run_dir, self.pack)
                incident = Incident(
                    run_id=run_id,
                    title=scenario.title,
                    severity=scenario.severity,
                    report=report.incident,
                    correlation_id=report.symptom_correlation_id or "",
                    workspace=workspace,
                )
                sink.emit(
                    "incident_opened",
                    "harness",
                    **{k: str(v) for k, v in incident.ticket().items()},
                )
                await self._respond(mode, scenario, incident, report, sink)
        except Exception as exc:  # noqa: BLE001 - a failed run must still produce a report
            report.status = "failed"
            report.error = f"{type(exc).__name__}: {exc}"
            sink.emit("run_error", "harness", error=report.error)
        finally:
            try:
                await self.environment.reset()
            except httpx.HTTPError as exc:
                sink.emit("cleanup_error", "harness", error=str(exc))

        if report.status == "running":
            self._grade(scenario, report, run_dir / "workspace", sink)
            report.status = "completed"
        report.usage.duration_s = round(asyncio.get_running_loop().time() - started, 1)
        report.finished_at = datetime.now(UTC).isoformat(timespec="seconds")
        write_run_report(report, run_dir)
        sink.emit(
            "run_finished",
            "harness",
            status=report.status,
            score=report.score.total if report.score else None,
            passed=report.score.passed if report.score else None,
        )
        return report

    async def _respond(
        self, mode: Mode, scenario: Scenario, incident: Incident, report: RunReport, sink: EventSink
    ) -> None:
        if mode in ("live", "pipeline", "solo"):
            result = await self.responder_factories[mode](sink).run(incident)
            report.rca = result.rca
            cost = result.run.cost_usd if result.run else 0.0
            tool_calls = result.run.tool_calls if result.run else 0
            turns = result.run.turns if result.run else 0
            for d in result.delegations:
                usage = (d.get("data") or {}).get("usage") or {}
                cost += float(usage.get("cost_usd", 0))
                tool_calls += int(usage.get("tool_calls", 0))
                if result.run is None:  # no orchestrating agent: count the specialists' turns
                    turns += int(usage.get("turns", 0))
            report.usage = RunUsage(cost_usd=round(cost, 4), turns=turns, tool_calls=tool_calls)
        elif mode == "scripted":
            # Oracle responder: proves the harness + graders work end-to-end without an LLM.
            apply_patch(incident.workspace, scenario.reference_fix_path)
            sink.emit("scripted_fix_applied", "oracle", patch=scenario.reference_fix)
            report.rca = RCA(
                summary=f"[oracle] {scenario.title}",
                category=scenario.expected.category,
                component=scenario.expected.component,
                root_cause="Reference root cause: "
                + ", ".join(scenario.expected.evidence_keywords),
                trigger="; ".join(f.id for f in scenario.faults),
                evidence=[
                    Evidence(
                        source="logs",
                        reference=incident.correlation_id,
                        detail=" ".join(scenario.expected.evidence_keywords),
                    )
                ],
                fix_summary=f"Applied {scenario.reference_fix}",
                verification="hidden acceptance tests",
                confidence=1.0,
            )
            sink.emit("rca_submitted", "oracle", rca=report.rca.model_dump(mode="json"))
        else:  # noop: a do-nothing baseline that the graders must fail
            sink.emit("noop", "baseline", note="no investigation, no fix")

    def _grade(
        self, scenario: Scenario, report: RunReport, workspace: Path, sink: EventSink
    ) -> None:
        pack = self.pack
        app = workspace / pack.app_dirname
        report.fix_diff = workspace_diff(workspace, pack.app_dirname)
        report.acceptance_passed, report.acceptance_output = run_pytest(
            [scenario.acceptance_path], app, pack.acceptance_dir
        )
        report.smoke_passed, report.smoke_output = run_pytest(
            [pack.acceptance_dir / pack.smoke_test], app, pack.acceptance_dir
        )
        report.regression = check_regression_test(workspace)
        trace_ids = {
            t["trace_id"] for t in self.telemetry.find_traces(report.symptom_correlation_id or "")
        }
        report.score = score_run(scenario, report, trace_ids)
        sink.emit(
            "graded",
            "harness",
            acceptance=report.acceptance_passed,
            smoke=report.smoke_passed,
            score=report.score.total,
            passed=report.score.passed,
            regression_test_valid=report.regression.valid,
        )
