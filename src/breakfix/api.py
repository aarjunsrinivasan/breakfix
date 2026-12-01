"""Harness API: backend for the dashboard.

Run: ``breakfix serve`` (or ``uvicorn breakfix.api:create_app --factory --port 8300``)

Access control: binds to 127.0.0.1 by default. Starting runs requires the bearer token
``BREAKFIX_API_TOKEN`` when it is set, and *live* runs (which spend API credits) from a
non-loopback client are refused unless a token is configured.
"""

from __future__ import annotations

import asyncio
import hmac
import json
import re
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sse_starlette.sse import EventSourceResponse

from breakfix.agents.events import tail_jsonl
from breakfix.core.config import get_settings
from breakfix.core.models import MODES, Mode, RunReport
from breakfix.core.pack import ScenarioPack, load_pack
from breakfix.core.reports import load_reports, scoreboard, write_run_report
from breakfix.core.runner import ScenarioRunner, new_run_id
from breakfix.supervisor import check_health, service_specs

RUN_ID = re.compile(r"^[a-z0-9_]+-\d{8}-\d{6}-[0-9a-f]{4}$")
LOOPBACK = {"127.0.0.1", "::1", "localhost", "testclient"}


class RunRequest(BaseModel):
    scenario_id: str
    mode: Mode = "scripted"


def create_app(runner: ScenarioRunner | None = None, pack: ScenarioPack | None = None) -> FastAPI:
    settings = get_settings()
    pack = pack or (runner.pack if runner else load_pack())
    app = FastAPI(title="breakfix harness API")
    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origins,
            allow_methods=["GET", "POST"],
            allow_headers=["Authorization", "Content-Type"],
        )
    state: dict[str, Any] = {"active": None, "task": None}
    lock = asyncio.Lock()

    def get_runner() -> ScenarioRunner:
        nonlocal runner
        runner = runner or ScenarioRunner(pack=pack)
        return runner

    def run_dir(run_id: str) -> Path:
        if not RUN_ID.match(run_id):
            raise HTTPException(400, "invalid run id")
        return settings.runs_dir / run_id

    def authorize(request: Request, authorization: str | None, mode: Mode) -> None:
        token = settings.api_token
        if token:
            supplied = (authorization or "").removeprefix("Bearer ").strip()
            if not hmac.compare_digest(supplied, token):
                raise HTTPException(401, "bearer token required")
            return
        client = request.client.host if request.client else ""
        if mode == "live" and client not in LOOPBACK:
            raise HTTPException(403, "live runs from remote clients need BREAKFIX_API_TOKEN")

    @app.get("/api/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/config")
    async def config() -> dict[str, Any]:
        """What the dashboard needs to render controls (no secrets)."""
        specs = service_specs(settings, pack, api=False)
        return {"pack": pack.name, "modes": list(MODES), "services": [s.name for s in specs]}

    @app.get("/api/services")
    async def services() -> dict[str, bool]:
        specs = service_specs(settings, pack, api=False)
        return await asyncio.to_thread(check_health, specs)

    @app.get("/api/scenarios")
    async def scenarios() -> list[dict[str, Any]]:
        return [sc.public_view() for sc in pack.scenarios.values()]

    @app.post("/api/runs", status_code=202)
    async def start_run(
        req: RunRequest, request: Request, authorization: str | None = Header(default=None)
    ) -> dict[str, str]:
        authorize(request, authorization, req.mode)
        r = get_runner()
        if req.scenario_id not in r.scenarios:
            raise HTTPException(404, f"unknown scenario {req.scenario_id}")
        if lock.locked():
            raise HTTPException(
                409,
                f"Another run ({state['active']}) is still in progress. Runs share one backend, "
                "so they go one at a time: wait for it to finish, or open it from the run list.",
            )
        run_id = new_run_id(req.scenario_id)
        started_at = datetime.now(UTC).isoformat()

        async def _go() -> None:
            async with lock:
                state["active"] = run_id
                try:
                    await asyncio.wait_for(
                        r.run(req.scenario_id, mode=req.mode, run_id=run_id),
                        timeout=settings.run_timeout_s,
                    )
                except TimeoutError:
                    # The runner writes its report at the end, so a stopped run would otherwise
                    # vanish from the list. Record it as failed instead.
                    write_run_report(
                        RunReport(
                            run_id=run_id,
                            scenario_id=req.scenario_id,
                            scenario_title=r.scenarios[req.scenario_id].title,
                            mode=req.mode,
                            started_at=started_at,
                            pack=r.pack.name,
                            finished_at=datetime.now(UTC).isoformat(),
                            status="failed",
                            error=f"run exceeded {settings.run_timeout_s:g} s and was stopped",
                        ),
                        run_dir(run_id),
                    )
                finally:
                    state["active"] = None

        state["task"] = asyncio.create_task(_go())
        await asyncio.sleep(0)  # let the task take the lock
        return {"run_id": run_id}

    @app.get("/api/runs")
    async def runs() -> dict[str, Any]:
        board = scoreboard(load_reports(settings.runs_dir))
        board["active"] = state["active"]
        return board

    @app.get("/api/runs/{run_id}")
    async def run(run_id: str) -> RunReport | dict[str, str]:
        path = run_dir(run_id) / "report.json"
        if path.exists():
            return RunReport.model_validate_json(path.read_text())
        if state["active"] == run_id:
            return {"run_id": run_id, "status": "running"}
        raise HTTPException(404, "run not found")

    @app.get("/api/runs/{run_id}/report.html")
    async def run_html(run_id: str) -> FileResponse:
        path = run_dir(run_id) / "report.html"
        if not path.exists():
            raise HTTPException(404, "report not ready")
        return FileResponse(path)

    @app.get("/api/runs/{run_id}/events")
    async def events(run_id: str) -> EventSourceResponse:
        path = run_dir(run_id) / "events.jsonl"
        if not path.exists() and state["active"] != run_id:
            raise HTTPException(404, "run not found")

        async def stream() -> AsyncIterator[dict[str, str]]:
            async for event in tail_jsonl(path):
                yield {"event": "agent_event", "data": json.dumps(event, default=str)}
                if event.get("kind") == "run_finished":
                    yield {"event": "done", "data": "{}"}
                    return

        return EventSourceResponse(stream(), ping=15)

    return app
