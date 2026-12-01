"""`breakfix` command line."""

from __future__ import annotations

import asyncio
import json
import os
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Annotated
from urllib.parse import urlparse

import typer

from breakfix.core.config import get_settings
from breakfix.core.models import RunReport
from breakfix.core.pack import available_packs, load_pack
from breakfix.core.reports import load_reports, scoreboard

app = typer.Typer(
    help="Break an environment, let AI agents fix it, grade them with hidden tests.",
    no_args_is_help=True,
)


class ModeChoice(StrEnum):
    live = "live"
    pipeline = "pipeline"
    solo = "solo"
    scripted = "scripted"
    noop = "noop"


ModeOpt = Annotated[
    ModeChoice,
    typer.Option(
        "--mode",
        "-m",
        help="live = commander-led agents, pipeline = Python-routed agents, "
        "solo = one agent, scripted = reference fix, noop = do nothing",
    ),
]


@app.command()
def up(
    agents: Annotated[bool, typer.Option(help="also start the A2A agents")] = True,
) -> None:
    """Start the pack's services, the A2A agents and the harness API."""
    from .supervisor import run_foreground, service_specs

    settings = get_settings()
    os.environ.setdefault("BREAKFIX_LOG_STDOUT", "0")
    code = run_foreground(settings, service_specs(settings, load_pack(), agents=agents))
    raise typer.Exit(code)


@app.command()
def status() -> None:
    """Health of every service."""
    from .supervisor import check_health, service_specs

    specs = service_specs(get_settings(), load_pack())
    health = check_health(specs)
    for name, ok in health.items():
        typer.echo(f"{'OK  ' if ok else 'DOWN'} {name}")
    raise typer.Exit(0 if all(health.values()) else 1)


@app.command()
def packs() -> None:
    """List installed scenario packs (`*` = active, set with BREAKFIX_PACK)."""
    active = load_pack().name
    for name in available_packs():
        typer.echo(f"{'*' if name == active else ' '} {name}")


@app.command()
def scenarios() -> None:
    """List the active pack's scenarios."""
    for sc in load_pack().scenarios.values():
        typer.echo(f"{sc.id:<24} {sc.severity}  {sc.title}")


def _print_report(r: RunReport) -> None:
    if r.score:
        score = f"{r.score.total:g}/{r.score.max_total:g} {'PASS' if r.score.passed else 'FAIL'}"
    else:
        score = r.status
    typer.echo(
        f"{r.scenario_id:<24} {r.mode:<9} {score:<14} ${r.usage.cost_usd:<6.2f} "
        f"{r.usage.duration_s:>6.1f}s"
    )
    if r.error:
        typer.echo(f"    error: {r.error}")


@app.command()
def run(scenario: str, mode: ModeOpt = ModeChoice.live) -> None:
    """Run one scenario end-to-end and write var/runs/<run_id>/report.{json,html}."""
    from .core.runner import ScenarioRunner

    async def _one() -> RunReport:
        runner = ScenarioRunner()
        try:
            return await runner.run(scenario, mode=mode.value)
        finally:
            await runner.aclose()

    report = asyncio.run(_one())
    _print_report(report)
    typer.echo(f"report: {get_settings().runs_dir / report.run_id / 'report.html'}")
    raise typer.Exit(0 if report.score and report.score.passed else 1)


@app.command("eval")
def eval_(
    mode: ModeOpt = ModeChoice.live,
    only: Annotated[list[str] | None, typer.Option("--scenario", "-s")] = None,
    expect_fail: Annotated[
        bool, typer.Option(help="succeed only if every run FAILS (for the noop baseline)")
    ] = False,
) -> None:
    """Run the scenario suite and print a scoreboard. Exits 1 if the expectation is not met."""
    from .core.runner import ScenarioRunner

    async def _all() -> list[RunReport]:
        runner = ScenarioRunner()
        try:
            # Sequential on purpose: faults are global to the environment.
            return [await runner.run(sid, mode=mode.value) for sid in only or runner.scenarios]
        finally:
            await runner.aclose()

    reports = asyncio.run(_all())
    for r in reports:
        _print_report(r)
    board = scoreboard(reports)
    out = get_settings().var_dir / "reports"
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"scoreboard-{mode.value}-{datetime.now(UTC):%Y%m%d-%H%M%S}.json"
    path.write_text(json.dumps(board, indent=2))
    typer.echo(
        f"\npassed {board['passed']}/{board['runs']} · mean score {board['mean_score']} · "
        f"cost ${board['total_cost_usd']} · {path}"
    )
    ok = board["passed"] == 0 if expect_fail else board["passed"] == board["runs"]
    raise typer.Exit(0 if ok else 1)


@app.command()
def serve() -> None:
    """Run only the harness API (dashboard backend)."""
    import uvicorn

    url = urlparse(get_settings().api_url)
    uvicorn.run(
        "breakfix.api:create_app",
        factory=True,
        host=url.hostname or "127.0.0.1",
        port=url.port or 8300,
    )


@app.command("export-demo")
def export_demo(
    out: Annotated[Path, typer.Option(help="output folder (served by the static dashboard)")],
    run_ids: Annotated[list[str] | None, typer.Option("--run", "-r")] = None,
) -> None:
    """Export finished runs as static files for the dashboard's demo mode (paths scrubbed)."""
    from .demo import export_runs

    settings = get_settings()
    reports = load_reports(settings.runs_dir)
    if run_ids:
        reports = [r for r in reports if r.run_id in set(run_ids)]
    packs = []
    for name in available_packs():
        try:
            packs.append(load_pack(name))
        except Exception as exc:  # a pack that fails to import must not block the export
            typer.echo(f"skipping pack {name}: {exc}", err=True)
    written = export_runs(reports, settings.runs_dir, out, packs=packs)
    typer.echo(f"exported {written} runs to {out}")


if __name__ == "__main__":
    app()
