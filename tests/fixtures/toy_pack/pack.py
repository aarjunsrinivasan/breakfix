"""Smallest possible pack: proves the plugin contract without any domain code in core."""

from pathlib import Path
from typing import Any

from breakfix.core.models import CORE_CATEGORIES, Taxonomy
from breakfix.core.pack import ScenarioPack, ServiceSpec


class NoopEnvironment:
    def __init__(self) -> None:
        self.calls: list[tuple[str, Any]] = []

    async def reset(self) -> None:
        self.calls.append(("reset", None))

    async def inject(self, fault_id: str, params: dict[str, Any]) -> None:
        self.calls.append((fault_id, params))

    async def aclose(self) -> None:
        pass


class ToyPack(ScenarioPack):
    name = "toy"
    root = Path(__file__).parent
    app_dirname = "calc"
    taxonomy = Taxonomy(categories=[*CORE_CATEGORIES, "arithmetic"], components=["calc"])
    domain_brief = "A calculator library."

    def app_url(self) -> str:
        return "http://calc.test"

    def environment(self) -> NoopEnvironment:
        return NoopEnvironment()

    def services(self) -> list[ServiceSpec]:
        return []

    def workspace_files(self) -> dict[str, str]:
        return {"TESTING.md": "import the app via breakfix.core.loader\n"}
