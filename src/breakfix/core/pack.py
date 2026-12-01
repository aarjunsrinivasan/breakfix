"""Scenario packs: the plugin contract that keeps the core domain-agnostic.

A pack bundles everything domain-specific:

    my_pack/
      pack.py          subclass of ScenarioPack (this module)
      agents.yaml      specialist agents (A2A) + their tool/path allowlists
      scenarios/*.yaml incident definitions (faults to inject, trigger requests, expected RCA)
      acceptance/      HIDDEN grading tests (+ test_smoke.py release gate)
      fixes/*.patch    reference fixes (used by `--mode scripted` to validate the pack)
      <app>/           source of the app under test, copied into every run workspace

Register it as an entry point so `BREAKFIX_PACK=<name>` finds it::

    [project.entry-points."breakfix.packs"]
    my_pack = "my_pkg.pack:MyPack"

See docs/writing-a-pack.md.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import cache, cached_property
from importlib import import_module
from importlib.metadata import entry_points
from pathlib import Path
from typing import Any, ClassVar, Protocol

from breakfix.agents.policy import AgentPolicy, load_registry

from .config import get_settings
from .models import Scenario, Taxonomy, load_scenarios

CORE_AGENTS = Path(__file__).resolve().parent.parent / "agents" / "core_agents.yaml"
ENTRY_POINT_GROUP = "breakfix.packs"


@dataclass(frozen=True)
class ServiceSpec:
    """A process `breakfix up` starts, and the URL that answers when it is ready."""

    name: str
    argv: list[str]
    health_url: str
    # Extra environment for this process (e.g. switching on harness-only test hooks).
    env: dict[str, str] = field(default_factory=dict)


class EnvironmentAdmin(Protocol):
    """Admin channel into the simulated environment. Never exposed to agents."""

    async def reset(self) -> None:
        """Clear all faults and data, and drop any state the app under test has cached."""

    async def inject(self, fault_id: str, params: dict[str, Any]) -> None:
        """Turn on one environmental fault."""

    async def aclose(self) -> None: ...


class ScenarioPack:
    """Base class for packs. Set the class attributes and implement the three methods."""

    name: ClassVar[str]
    root: ClassVar[Path]  # directory holding scenarios/, acceptance/, fixes/, agents.yaml
    app_dirname: ClassVar[str]  # folder of the app under test inside the run workspace
    taxonomy: ClassVar[Taxonomy]
    # One paragraph describing the system; shared by every agent's system prompt.
    domain_brief: ClassVar[str]
    # Extra stdio MCP servers agents may use: {server_name: python module with main()}.
    mcp_servers: ClassVar[dict[str, str]] = {}
    smoke_test: ClassVar[str] = "test_smoke.py"

    # ------------------------------------------------------------ must implement
    def app_url(self) -> str:
        """Base URL of the running app under test (trigger requests go here)."""
        raise NotImplementedError

    def environment(self) -> EnvironmentAdmin:
        raise NotImplementedError

    def services(self) -> list[ServiceSpec]:
        """Domain processes to start (backend, app under test). Agents + API are added."""
        raise NotImplementedError

    # ------------------------------------------------------------ optional hooks
    @property
    def app_source(self) -> Path:
        return self.root / self.app_dirname

    def agent_prompt(self, agent: str) -> str:
        """System prompt of a pack-defined (A2A) agent."""
        raise KeyError(agent)

    def agent_output_schema(self, agent: str) -> dict[str, Any] | None:
        return None

    def workspace_files(self) -> dict[str, str]:
        """Extra files written into the workspace root (e.g. TESTING.md)."""
        return {}

    def verifier_kit(self) -> dict[str, str]:
        """Files only the verifier may read (e.g. the fault catalog for reproducing)."""
        return {}

    # ------------------------------------------------------------ derived
    @property
    def scenarios_dir(self) -> Path:
        return self.root / "scenarios"

    @property
    def acceptance_dir(self) -> Path:
        return self.root / "acceptance"

    @property
    def fixes_dir(self) -> Path:
        return self.root / "fixes"

    @cached_property
    def scenarios(self) -> dict[str, Scenario]:
        return load_scenarios(
            self.scenarios_dir, self.acceptance_dir, self.fixes_dir, self.taxonomy
        )

    @cached_property
    def registry(self) -> dict[str, AgentPolicy]:
        """Core agents (commander, code-fixer) merged with the pack's specialists."""
        values = {"app_dir": self.app_dirname}
        core = load_registry(CORE_AGENTS, values)
        pack = load_registry(self.root / "agents.yaml", values)
        merged = {**core, **pack}
        commander = merged["incident-commander"]
        if not commander.a2a:
            commander.a2a = [n for n, p in merged.items() if p.transport == "a2a"]
        for role, required in (("diagnoser", True), ("verifier", False)):
            found = [n for n, p in merged.items() if p.role == role]
            if len(found) > 1 or (required and not found):
                need = "exactly one" if required else "at most one"
                raise ValueError(
                    f"{self.name}: agents.yaml needs {need} '{role}' agent, got {found}"
                )
        return merged

    def agent_for_role(self, role: str) -> str | None:
        """Name of the agent with this role (``diagnoser`` or ``verifier``), if any."""
        return next((n for n, p in self.registry.items() if p.role == role), None)


def _resolve(spec: str) -> type[ScenarioPack]:
    module, _, attr = spec.partition(":")
    cls: type[ScenarioPack] = getattr(import_module(module), attr)
    return cls


def load_pack(name: str | None = None) -> ScenarioPack:
    """Load a pack by entry-point name, or by ``module:Class`` path (handy for tests).
    Defaults to ``BREAKFIX_PACK``. Packs are cached per name."""
    return _load(name or os.environ.get("BREAKFIX_PACK") or get_settings().pack)


@cache
def _load(name: str) -> ScenarioPack:
    if ":" in name:
        return _resolve(name)()
    for ep in entry_points(group=ENTRY_POINT_GROUP):
        if ep.name == name:
            pack: ScenarioPack = ep.load()()
            return pack
    builtin = {
        "sap_p2p": "breakfix.packs.sap_p2p.pack:SapP2PPack",
        "tau_airline": "breakfix.packs.tau_airline.pack:TauAirlinePack",
    }
    if name in builtin:  # works even when the package is not installed (e.g. PYTHONPATH=src)
        return _resolve(builtin[name])()
    raise LookupError(f"Unknown pack {name!r}. Installed: {available_packs()}")


def available_packs() -> list[str]:
    builtin = {"sap_p2p", "tau_airline"}
    return sorted({ep.name for ep in entry_points(group=ENTRY_POINT_GROUP)} | builtin)
