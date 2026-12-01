"""Typed contracts shared by the runner, agents, API and dashboard (domain-agnostic)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field

# live = Incident Commander routes; pipeline = Python routes; solo = one agent does it all.
Mode = Literal["live", "pipeline", "solo", "scripted", "noop"]
MODES: tuple[Mode, ...] = ("live", "pipeline", "solo", "scripted", "noop")


class Taxonomy(BaseModel):
    """Closed vocabularies a pack grades against, so RCAs can be scored deterministically."""

    categories: list[str]
    components: list[str]

    def check(self, category: str, component: str) -> list[str]:
        errors = []
        if category not in self.categories:
            errors.append(f"category {category!r} not in {self.categories}")
        if component not in self.components:
            errors.append(f"component {component!r} not in {self.components}")
        return errors


# Categories that make sense for most integration incidents; packs append their own.
CORE_CATEGORIES = [
    "authorization_scope",
    "pagination",
    "schema_contract_drift",
    "resilience_retry_timeout",
    "data_quality",
    "infrastructure",
    "other",
]


# ---------------------------------------------------------------- scenarios
class FaultRef(BaseModel):
    id: str
    params: dict[str, Any] = Field(default_factory=dict)


class TriggerStep(BaseModel):
    """One request against the app under test (or a pause) used to reproduce the symptom."""

    method: str | None = None
    path: str | None = None
    json_body: dict[str, Any] | None = Field(default=None, alias="json")
    expect_status: int | None = None
    symptom: bool = False
    sleep: float | None = None


class Expected(BaseModel):
    category: str
    component: str
    evidence_keywords: list[str] = Field(default_factory=list)


class Scenario(BaseModel):
    id: str
    title: str
    severity: str
    faults: list[FaultRef]
    trigger: list[TriggerStep]
    report: str
    expected: Expected
    acceptance: str
    reference_fix: str
    # Plain-language one-liners for the dashboard and docs. They describe what a reader
    # may know without spoiling the answer: what changed outside the app, and what the
    # customer sees. The root cause stays in ``expected``.
    upstream_change: str = ""
    customer_impact: str = ""
    # Filled in by load_scenarios from the pack layout.
    acceptance_path: Path = Path()
    reference_fix_path: Path = Path()

    def public_view(self) -> dict[str, Any]:
        """What the dashboard / agents may see (no expected answer, no fault ids)."""
        return {
            "id": self.id,
            "title": self.title,
            "severity": self.severity,
            "upstream_change": self.upstream_change,
            "customer_impact": self.customer_impact,
        }


def load_scenarios(
    scenarios_dir: Path, acceptance_dir: Path, fixes_dir: Path, taxonomy: Taxonomy | None = None
) -> dict[str, Scenario]:
    scenarios = {}
    for path in sorted(scenarios_dir.glob("*.yaml")):
        sc = Scenario.model_validate(yaml.safe_load(path.read_text()))
        sc.acceptance_path = acceptance_dir / sc.acceptance
        sc.reference_fix_path = fixes_dir / sc.reference_fix
        if taxonomy and (errors := taxonomy.check(sc.expected.category, sc.expected.component)):
            raise ValueError(f"{path.name}: {'; '.join(errors)}")
        scenarios[sc.id] = sc
    return scenarios


# ---------------------------------------------------------------- RCA
class Evidence(BaseModel):
    source: str = Field(description="logs | trace | backend_data | metadata | code | test")
    reference: str = Field(description="correlation id, trace id, file:line, entity key ...")
    detail: str


class RCA(BaseModel):
    summary: str
    category: str
    component: str
    root_cause: str
    trigger: str = Field(description="environmental change that exposed the defect")
    evidence: list[Evidence] = Field(min_length=1)
    fix_summary: str
    files_changed: list[str] = Field(default_factory=list)
    verification: str
    confidence: float = Field(ge=0, le=1)
    follow_ups: list[str] = Field(default_factory=list)


def rca_json_schema(taxonomy: Taxonomy) -> dict[str, Any]:
    """RCA schema with ``$defs`` inlined and the taxonomy as enums (for tool definitions)."""
    schema = RCA.model_json_schema()
    defs = schema.pop("$defs", {})

    def walk(node: Any) -> Any:
        if isinstance(node, dict):
            if "$ref" in node:
                return walk(defs[node["$ref"].split("/")[-1]])
            return {k: walk(v) for k, v in node.items()}
        if isinstance(node, list):
            return [walk(v) for v in node]
        return node

    schema = walk(schema)
    schema["properties"]["category"]["enum"] = list(taxonomy.categories)
    schema["properties"]["component"]["enum"] = list(taxonomy.components)
    return schema


# ---------------------------------------------------------------- results
class ScoreItem(BaseModel):
    name: str
    points: float
    max_points: float
    detail: str = ""


class Score(BaseModel):
    total: float
    max_total: float
    passed: bool
    items: list[ScoreItem]


class TriggerOutcome(BaseModel):
    method: str
    path: str
    status: int
    expected_status: int | None
    correlation_id: str
    symptom: bool
    # Truncated response body on the shipped code, so a reader can see the actual error
    # (or the wrong answer) the customer got. Empty for runs recorded before this field.
    response: str = ""


class RunUsage(BaseModel):
    cost_usd: float = 0.0
    turns: int = 0
    tool_calls: int = 0
    duration_s: float = 0.0


RunStatus = Literal["running", "completed", "failed", "invalid"]


class RegressionCheck(BaseModel):
    """The harness re-runs the agents' own regression test instead of trusting their report.
    A valid test fails on the original code and passes on the patched code. Not scored."""

    present: bool = False
    fails_on_baseline: bool = False
    passes_on_patched: bool = False
    baseline_output: str = ""
    patched_output: str = ""

    @property
    def valid(self) -> bool:
        return self.present and self.fails_on_baseline and self.passes_on_patched


class RunReport(BaseModel):
    run_id: str
    scenario_id: str
    scenario_title: str
    mode: str
    started_at: str
    pack: str = ""
    finished_at: str | None = None
    status: RunStatus = "running"
    incident: str = ""
    symptom_correlation_id: str | None = None
    triggers: list[TriggerOutcome] = Field(default_factory=list)
    rca: RCA | None = None
    fix_diff: str = ""
    acceptance_passed: bool | None = None
    acceptance_output: str = ""
    smoke_passed: bool | None = None
    smoke_output: str = ""
    regression: RegressionCheck | None = None
    score: Score | None = None
    usage: RunUsage = Field(default_factory=RunUsage)
    error: str | None = None
