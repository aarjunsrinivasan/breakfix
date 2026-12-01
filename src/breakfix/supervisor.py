"""Tiny process supervisor for local development (`breakfix up`)."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from contextlib import ExitStack
from urllib.parse import urlparse

import httpx

from breakfix.core.config import Settings
from breakfix.core.pack import ScenarioPack, ServiceSpec


def service_specs(
    settings: Settings, pack: ScenarioPack, *, agents: bool = True, api: bool = True
) -> list[ServiceSpec]:
    """Pack services, then the pack's A2A agents, then the harness API."""
    py = sys.executable
    specs = list(pack.services())
    if agents:
        for name, policy in pack.registry.items():
            if policy.transport == "a2a":
                specs.append(
                    ServiceSpec(
                        name,
                        [py, "-m", "breakfix.agents.a2a_server", "--agent", name],
                        policy.url + "/.well-known/agent-card.json",
                    )
                )
    if api:
        port = str(urlparse(settings.api_url).port)
        specs.append(
            ServiceSpec(
                "harness-api",
                [
                    py,
                    "-m",
                    "uvicorn",
                    "--log-level",
                    "warning",
                    "--factory",
                    "breakfix.api:create_app",
                    "--port",
                    port,
                ],
                settings.api_url + "/api/health",
            )
        )
    return specs


def check_health(specs: list[ServiceSpec]) -> dict[str, bool]:
    status = {}
    for spec in specs:
        try:
            status[spec.name] = httpx.get(spec.health_url, timeout=2).status_code < 500
        except httpx.HTTPError:
            status[spec.name] = False
    return status


def _stop(procs: list[subprocess.Popen[bytes]]) -> None:
    # Each child leads its own process group, so grandchildren are stopped too.
    for p in procs:
        if p.poll() is None:
            os.killpg(p.pid, signal.SIGTERM)
    for p in procs:
        try:
            p.wait(timeout=5)
        except subprocess.TimeoutExpired:
            os.killpg(p.pid, signal.SIGKILL)


def run_foreground(settings: Settings, specs: list[ServiceSpec]) -> int:
    """Start every service, wait for health, then block until Ctrl-C or a service dies.
    Returns a process exit code (0 = stopped by the user)."""
    log_dir = settings.var_dir / "service-logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    env = {
        **os.environ,
        "BREAKFIX_VAR_DIR": str(settings.var_dir),
        "BREAKFIX_LOG_STDOUT": "0",
    }
    procs: list[tuple[ServiceSpec, subprocess.Popen[bytes]]] = []
    with ExitStack() as files:
        try:
            for spec in specs:
                out = files.enter_context((log_dir / f"{spec.name}.log").open("ab"))
                proc = subprocess.Popen(
                    spec.argv,
                    stdout=out,
                    stderr=out,
                    env={**env, **spec.env},
                    start_new_session=True,
                )
                procs.append((spec, proc))
                print(f"  starting {spec.name}", flush=True)
            deadline = time.time() + settings.startup_timeout_s
            pending = {s.name for s in specs}
            while pending and time.time() < deadline:
                healthy = check_health([s for s in specs if s.name in pending])
                pending -= {n for n, ok in healthy.items() if ok}
                time.sleep(0.5)
            for spec in specs:
                mark = f"FAILED (see {log_dir})" if spec.name in pending else "ready"
                print(f"  {spec.name:<14} {mark:<10} {spec.health_url}", flush=True)
            if pending:
                print(f"\nNot healthy after {settings.startup_timeout_s:g}s: {sorted(pending)}")
                return 1
            print("\nStack is up. Ctrl-C to stop.", flush=True)
            while all(p.poll() is None for _, p in procs):
                time.sleep(1)
            dead = [s.name for s, p in procs if p.poll() is not None]
            print(f"Service exited: {dead} (see {log_dir})", flush=True)
            return 1
        except KeyboardInterrupt:
            return 0
        finally:
            signal.signal(signal.SIGINT, signal.SIG_IGN)  # a second Ctrl-C must not orphan
            _stop([p for _, p in procs])
            signal.signal(signal.SIGINT, signal.default_int_handler)
