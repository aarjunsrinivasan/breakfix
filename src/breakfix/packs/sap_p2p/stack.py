"""In-process test stack: SAP mock + Portal BFF wired via httpx ASGI transports.

No sockets, no API keys, fully deterministic. Used by the project's tests, the hidden
acceptance tests (graded against an agent's patched workspace) and the regression tests
written by the test-verifier agent.

The BFF copy under test comes from ``BREAKFIX_APP_PATH`` (set by the workspace conftest)
or defaults to the pristine package in this pack.

Example::

    async with make_stack(faults={"server_page_cap": {"page_cap": 5}}) as stack:
        r = await stack.bff.get("/api/purchase-orders/4500000002/three-way-match")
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

from .sap_mock.app import create_app as create_sap_app
from .sap_mock.faults import FaultRegistry

SAP_URL = "http://sap.test"
BFF_URL = "http://bff.test"
APP_PATH_ENV = "BREAKFIX_APP_PATH"


def fixed_secret(name: str) -> str:
    """Fixed secrets for in-process stacks (never touches var/secrets)."""
    return f"test-{name}"


def load_bff_package(path: str | Path | None = None) -> ModuleType:
    path = path or os.environ.get(APP_PATH_ENV)
    if not path:
        return importlib.import_module("breakfix.packs.sap_p2p.portal_bff")
    pkg_dir = Path(path)
    if (pkg_dir / "portal_bff").is_dir():
        pkg_dir = pkg_dir / "portal_bff"
    return load_package_from(pkg_dir, "portal_bff_ws")


@dataclass
class Stack:
    sap_app: FastAPI
    bff_app: FastAPI
    sap: httpx.AsyncClient  # talks to the SAP mock directly (incl. admin endpoints)
    bff: httpx.AsyncClient
    bff_package: ModuleType

    @property
    def faults(self) -> FaultRegistry:
        registry: FaultRegistry = self.sap_app.state.sap.faults
        return registry

    def enable(self, fault_id: str, **params: Any) -> None:
        self.faults.enable(fault_id, params or None)


@asynccontextmanager
async def make_stack(
    *,
    faults: dict[str, dict[str, Any]] | None = None,
    bff_path: str | Path | None = None,
    bff_settings_overrides: dict[str, Any] | None = None,
    seed: int = 42,
) -> AsyncIterator[Stack]:
    sap_app = create_sap_app(seed=seed, use_settings_paths=False, secret=fixed_secret)
    for fault_id, params in (faults or {}).items():
        sap_app.state.sap.faults.enable(fault_id, params or None)

    pkg = load_bff_package(bff_path)
    app_mod = importlib.import_module(f"{pkg.__name__}.app")
    config_mod = importlib.import_module(f"{pkg.__name__}.config")
    adapter_mod = importlib.import_module(f"{pkg.__name__}.sap_adapter")

    settings = config_mod.BffSettings(
        sap_base_url=SAP_URL,
        client_secret=fixed_secret("bff-client"),
        admin_token=fixed_secret("admin-token"),
        **(bff_settings_overrides or {}),
    )
    sap_http = httpx.AsyncClient(transport=httpx.ASGITransport(app=sap_app), base_url=SAP_URL)
    adapter = adapter_mod.ODataHttpAdapter(settings, http=sap_http)
    bff_app = app_mod.create_app(sap_client=adapter, settings=settings, use_settings_paths=False)
    bff_http = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=bff_app, raise_app_exceptions=False), base_url=BFF_URL
    )
    sap_client = httpx.AsyncClient(transport=httpx.ASGITransport(app=sap_app), base_url=SAP_URL)
    try:
        yield Stack(sap_app=sap_app, bff_app=bff_app, sap=sap_client, bff=bff_http, bff_package=pkg)
    finally:
        await bff_http.aclose()
        await sap_http.aclose()
        await sap_client.aclose()
