"""CLI: pack selection and exit codes (CI relies on a failing eval failing the job)."""

import json

import pytest
from typer.testing import CliRunner

from breakfix import cli
from breakfix.core import runner as runner_mod
from breakfix.core.models import RunReport, Score
from breakfix.core.pack import load_pack
from breakfix.demo import export_runs

TOY = "tests.fixtures.toy_pack.pack:ToyPack"


def _report(passed: bool) -> RunReport:
    return RunReport(
        run_id="r",
        scenario_id="wrong_sum",
        scenario_title="t",
        mode="scripted",
        started_at="now",
        status="completed",
        score=Score(total=100 if passed else 5, max_total=100, passed=passed, items=[]),
    )


def test_scenarios_lists_active_pack(monkeypatch):
    monkeypatch.setenv("BREAKFIX_PACK", TOY)
    result = CliRunner().invoke(cli.app, ["scenarios"])
    assert result.exit_code == 0 and "wrong_sum" in result.output


def test_invalid_mode_rejected():
    result = CliRunner().invoke(cli.app, ["eval", "--mode", "yolo"])
    assert result.exit_code != 0


@pytest.mark.parametrize(
    ("passed", "expect_fail", "code"),
    [(True, False, 0), (False, False, 1), (False, True, 0), (True, True, 1)],
)
def test_eval_exit_code(monkeypatch, tmp_path, passed, expect_fail, code):
    class FakeRunner:
        scenarios = {"wrong_sum": None}

        async def run(self, sid, mode):
            return _report(passed)

        async def aclose(self):
            pass

    monkeypatch.setattr(runner_mod, "ScenarioRunner", FakeRunner)
    args = ["eval", "--mode", "scripted"] + (["--expect-fail"] if expect_fail else [])
    result = CliRunner().invoke(cli.app, args)
    assert result.exit_code == code, result.output


def test_export_demo_resolves_pack_and_describes_scenarios(tmp_path):
    """Runs recorded before RunReport.pack existed get their pack back from the scenario id,
    and scenarios.json carries the plain-language one-liners the dashboard shows."""
    runs_dir = tmp_path / "var" / "runs"
    (runs_dir / "r").mkdir(parents=True)
    (runs_dir / "r" / "events.jsonl").write_text('{"ts": 0, "kind": "run_started"}\n')
    out = tmp_path / "demo"
    out.mkdir()
    toy = load_pack(TOY)
    assert export_runs([_report(True)], runs_dir, out, packs=[toy]) == 1
    rows = json.loads((out / "index.json").read_text())["rows"]
    assert rows[0]["pack"] == toy.name
    [scenario] = json.loads((out / "scenarios.json").read_text())
    assert scenario["id"] == "wrong_sum" and scenario["pack"] == toy.name
    assert scenario["customer_impact"] == "Asking for 2 + 2 gives the wrong answer."
