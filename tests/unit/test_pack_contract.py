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
