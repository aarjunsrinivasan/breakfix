"""A pack with zero SAP code runs through the generic core: proves the plugin contract."""

import httpx
import pytest
from fastapi import FastAPI

from breakfix.core.config import Settings
from breakfix.core.pack import load_pack
from breakfix.core.runner import ScenarioRunner
from breakfix.core.workspace import apply_patch, create_workspace, run_pytest, workspace_diff

TOY = "tests.fixtures.toy_pack.pack:ToyPack"


@pytest.fixture(scope="module")
def pack():
    return load_pack(TOY)


def test_scenarios_and_taxonomy(pack):
    sc = pack.scenarios["wrong_sum"]
    assert sc.acceptance_path.exists() and sc.reference_fix_path.exists()
    assert pack.taxonomy.check("arithmetic", "calc") == []
    assert pack.taxonomy.check("pagination_typo", "calc")


def test_registry_merges_core_roles(pack):
    reg = pack.registry
    assert {"incident-commander", "code-fixer", "calc-debugger"} <= set(reg)
    assert reg["incident-commander"].a2a == ["calc-debugger"]
    assert reg["code-fixer"].write_roots == ["{workspace}/calc"]
    assert reg["calc-debugger"].url == "http://127.0.0.1:9201"
    assert pack.agent_for_role("diagnoser") == "calc-debugger"
    assert pack.agent_for_role("verifier") is None


@pytest.mark.parametrize("name", ["sap_p2p", "tau_airline"])
def test_bundled_packs_declare_roles(name):
    bundled = load_pack(name)
    assert bundled.agent_for_role("diagnoser").endswith("-debugger")
    assert bundled.agent_for_role("verifier") == "test-verifier"


def test_pack_without_diagnoser_is_rejected(tmp_path, monkeypatch):
    from tests.fixtures.toy_pack.pack import ToyPack

    (tmp_path / "agents.yaml").write_text(
        "version: 1\nagents:\n  x:\n    description: d\n    transport: a2a\n    port: 1\n"
    )
    monkeypatch.setattr(ToyPack, "root", tmp_path)
    with pytest.raises(ValueError, match="exactly one 'diagnoser'"):
        _ = ToyPack().registry


def test_workspace_and_hidden_tests(pack, tmp_path):
    sc = pack.scenarios["wrong_sum"]
    ok, _ = run_pytest([sc.acceptance_path], pack.app_source, pack.acceptance_dir)
    assert not ok, "hidden test must fail on the shipped code"
    ws = create_workspace(tmp_path, pack)
    assert (ws / "calc" / "__init__.py").exists() and (ws / "TESTING.md").exists()
    apply_patch(ws, sc.reference_fix_path)
    assert "+    return a + b" in workspace_diff(ws, "calc")
    ok, out = run_pytest([sc.acceptance_path], ws / "calc", pack.acceptance_dir)
    assert ok, out


async def test_generic_runner_scripted_and_noop(pack, tmp_path):
    app = FastAPI()

    @app.get("/add")
    async def add() -> dict[str, int]:
        return {"result": 0}

    http = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://calc.test")
    env = pack.environment()
    runner = ScenarioRunner(Settings(var_dir=tmp_path), pack=pack, app_http=http, environment=env)
    good = await runner.run("wrong_sum", mode="scripted")
    bad = await runner.run("wrong_sum", mode="noop")
    await runner.aclose()
    assert good.score and good.score.passed and good.score.total == 100, good.error
    assert bad.score and not bad.score.passed
    assert env.calls[0] == ("reset", None)


def test_unknown_pack_is_reported():
    with pytest.raises(LookupError, match="Unknown pack"):
        load_pack("does-not-exist")


REGRESSION_TEST = """\
import importlib.util, os, pathlib


def _calc():
    path = pathlib.Path(os.environ["BREAKFIX_APP_PATH"]) / "__init__.py"
    spec = importlib.util.spec_from_file_location("calc_under_test", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_add():
    assert _calc().add(2, 2) == 4
"""


def test_regression_check_runs_the_agents_test(pack, tmp_path):
    from breakfix.core.workspace import check_regression_test

    ws = create_workspace(tmp_path, pack)
    assert not check_regression_test(ws).present, "no test written yet"

    (ws / "tests_regression" / "test_incident.py").write_text(REGRESSION_TEST)
    unfixed = check_regression_test(ws)
    assert unfixed.present and unfixed.fails_on_baseline and not unfixed.passes_on_patched

    apply_patch(ws, pack.scenarios["wrong_sum"].reference_fix_path)
    fixed = check_regression_test(ws)
    assert fixed.valid, fixed.patched_output


def test_regression_check_rejects_a_test_that_always_passes(pack, tmp_path):
    from breakfix.core.workspace import check_regression_test

    ws = create_workspace(tmp_path, pack)
    (ws / "tests_regression" / "test_incident.py").write_text("def test_ok():\n    assert True\n")
    check = check_regression_test(ws)
    assert check.present and not check.fails_on_baseline and not check.valid
