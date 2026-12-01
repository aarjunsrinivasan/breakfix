"""Export finished runs as static files for the dashboard's demo (replay) mode.

Layout written to ``out``::

    index.json                 scoreboard (same shape as GET /api/runs)
    scenarios.json             public scenario list
    runs/<run_id>/report.json
    runs/<run_id>/events.jsonl

Events and reports contain absolute paths (workspaces, telemetry) and therefore the local
username; everything is scrubbed before it is written.
"""

from __future__ import annotations

import getpass
import json
import re
import shutil
from pathlib import Path
from typing import Any

from breakfix.core.models import RunReport
from breakfix.core.pack import ScenarioPack
from breakfix.core.reports import scoreboard

HOME_PATH = re.compile(r"(/Users|/home)/[^/\s\"'\\]+")


def scrub(text: str, var_dir: Path) -> str:
    text = text.replace(str(var_dir), "var")
    text = text.replace(str(var_dir.parent), "<repo>")  # also hides the local folder layout
    text = text.replace(str(Path.home()), "~")
    text = HOME_PATH.sub("~", text)
    user = getpass.getuser()
    if len(user) >= 3:
        text = re.sub(rf"\b{re.escape(user)}\b", "user", text)
    return text


def _pack_of(report: RunReport, packs: list[ScenarioPack]) -> ScenarioPack | None:
    """The pack a run belongs to: by recorded name, else the one that owns its scenario."""
    for pack in packs:
        if report.pack and pack.name == report.pack:
            return pack
    if not report.pack:
        for pack in packs:
            if report.scenario_id in pack.scenarios:
                return pack
    return None


def export_runs(
    reports: list[RunReport], runs_dir: Path, out: Path, packs: list[ScenarioPack] | None = None
) -> int:
    """Write the runs (and the scenarios they belong to) under ``out``.

    ``packs`` are the packs the runs may have been recorded with. They supply the
    plain-language scenario descriptions, and the pack name for runs recorded before
    ``RunReport.pack`` existed (resolved from the scenario id).
    """
    var_dir = runs_dir.parent
    runs_out = out / "runs"
    if runs_out.exists():
        shutil.rmtree(runs_out)
    exported: list[RunReport] = []
    scenarios: dict[str, dict[str, Any]] = {}
    for report in reports:
        src = runs_dir / report.run_id
        if not (src / "events.jsonl").exists() or report.status == "running":
            continue
        pack = _pack_of(report, packs or [])
        if pack and not report.pack:
            report = report.model_copy(update={"pack": pack.name})
        dst = runs_out / report.run_id
        dst.mkdir(parents=True)
        report_json = scrub(report.model_dump_json(indent=1), var_dir)
        (dst / "report.json").write_text(report_json)
        (dst / "events.jsonl").write_text(scrub((src / "events.jsonl").read_text(), var_dir))
        exported.append(RunReport.model_validate_json(report_json))
        if report.scenario_id not in scenarios:
            scenario = pack.scenarios.get(report.scenario_id) if pack else None
            view = (
                scenario.public_view()
                if scenario
                else {"id": report.scenario_id, "title": report.scenario_title}
            )
            scenarios[report.scenario_id] = {**view, "pack": report.pack}
    board = scoreboard(exported)
    board["active"] = None
    (out / "index.json").write_text(json.dumps(board, indent=1))
    (out / "scenarios.json").write_text(json.dumps(list(scenarios.values()), indent=1))
    return len(exported)
