"""In-process test stack: PSS mock + airline gateway wired via httpx ASGI transports.

No sockets, no API keys, fully deterministic. Used by the project's tests, the hidden
acceptance tests (graded against an agent's patched workspace) and the regression tests
written by the test-verifier agent.

The gateway copy under test comes from ``BREAKFIX_APP_PATH`` (set by the workspace conftest)
or defaults to the pristine package in this pack.

Example::

    async with make_stack(faults={"fares_minor_units": {}}) as stack:
        r = await stack.tool("search_direct_flight", origin="JFK", destination="SFO",
                             date="2024-05-20")
"""

from __future__ import annotations

import importlib
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Any

import httpx
from fastapi import FastAPI

from breakfix.core.loader import load_package_from

from .pss_mock.app import create_app as create_pss_app
from .pss_mock.store import Store

PSS_URL = "http://pss.test"
GATEWAY_URL = "http://gateway.test"
APP_PATH_ENV = "BREAKFIX_APP_PATH"
PRISTINE = "pristine"


def fixed_secret(name: str) -> str:
    """Fixed secrets for in-process stacks (never touches var/secrets)."""
    return f"test-{name}"


def load_gateway_package(path: str | Path | None = None) -> ModuleType:
    if path == PRISTINE:
        return importlib.import_module("breakfix.packs.tau_airline.airline_gateway")
    path = path or os.environ.get(APP_PATH_ENV)
    if not path:
        return importlib.import_module("breakfix.packs.tau_airline.airline_gateway")
    pkg_dir = Path(path)
    if (pkg_dir / "airline_gateway").is_dir():
        pkg_dir = pkg_dir / "airline_gateway"
    return load_package_from(pkg_dir, "airline_gateway_ws")


@dataclass
class Stack:
    pss_app: FastAPI
    gateway_app: FastAPI
    pss: httpx.AsyncClient  # talks to the PSS mock directly
    gateway: httpx.AsyncClient
    gateway_package: ModuleType

    @property
    def store(self) -> Store:
        store: Store = self.pss_app.state.store
        return store

    def state_hash(self) -> str:
        """SHA-256 of the canonical PSS database (as tau2-bench compares final DB states)."""
        return self.store.state_hash()

    async def tool(self, name: str, **arguments: Any) -> httpx.Response:
        return await self.gateway.post(f"/api/tools/{name}", json=arguments)

    async def replay(self, actions: list[dict[str, Any]]) -> list[httpx.Response]:
        """Run tool calls (``{"name": ..., "arguments": {...}}``) in order."""
        return [await self.tool(a["name"], **a["arguments"]) for a in actions]


@asynccontextmanager
async def make_stack(
    *,
    faults: dict[str, dict[str, Any]] | None = None,
    gateway_path: str | Path | None = None,
) -> AsyncIterator[Stack]:
    """``gateway_path="pristine"`` loads the shipped gateway regardless of BREAKFIX_APP_PATH."""
    pss_app = create_pss_app(use_settings_paths=False, secret=fixed_secret)
    for fault_id in faults or {}:
        pss_app.state.faults.enable(fault_id, (faults or {})[fault_id] or None)

    pkg = load_gateway_package(gateway_path)
    app_mod = importlib.import_module(f"{pkg.__name__}.app")
    config_mod = importlib.import_module(f"{pkg.__name__}.config")
    client_mod = importlib.import_module(f"{pkg.__name__}.pss_client")

    settings = config_mod.GatewaySettings(
        pss_base_url=PSS_URL,
        client_secret=fixed_secret("gateway-client"),
        admin_token=fixed_secret("admin-token"),
    )
    pss_http = httpx.AsyncClient(transport=httpx.ASGITransport(app=pss_app), base_url=PSS_URL)
    client = client_mod.PssClient(settings, http=pss_http)
    gateway_app = app_mod.create_app(pss_client=client, settings=settings, use_settings_paths=False)
    gateway_http = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=gateway_app, raise_app_exceptions=False),
        base_url=GATEWAY_URL,
    )
    pss_direct = httpx.AsyncClient(transport=httpx.ASGITransport(app=pss_app), base_url=PSS_URL)
    try:
        yield Stack(
            pss_app=pss_app,
            gateway_app=gateway_app,
            pss=pss_direct,
            gateway=gateway_http,
            gateway_package=pkg,
        )
    finally:
        await gateway_http.aclose()
        await pss_http.aclose()
        await pss_direct.aclose()
