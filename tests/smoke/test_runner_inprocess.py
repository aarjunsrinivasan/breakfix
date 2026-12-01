"""Full harness pipeline (reset -> inject -> reproduce -> respond -> grade -> report)
in-process, with the oracle and no-op responders. No sockets, no LLM."""

import httpx
import pytest

from breakfix.core.config import Settings
from breakfix.core.pack import load_pack
from breakfix.core.runner import ScenarioRunner
from breakfix.packs.sap_p2p.pack import SapAdmin
from breakfix.packs.sap_p2p.portal_bff.app import create_app as create_bff
from breakfix.packs.sap_p2p.portal_bff.config import BffSettings
from breakfix.packs.sap_p2p.portal_bff.sap_adapter import ODataHttpAdapter
from breakfix.packs.sap_p2p.sap_mock.app import create_app as create_sap
from breakfix.packs.sap_p2p.stack import fixed_secret


def _asgi(app, base_url):
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=False), base_url=base_url
    )


@pytest.fixture
async def runner(tmp_path):
    settings = Settings(var_dir=tmp_path)
    sap = create_sap(
        seed=42, telemetry_dir=settings.telemetry_dir, use_settings_paths=False, secret=fixed_secret
    )
    bff_settings = BffSettings(
        sap_base_url="http://sap.test",
        enable_test_hooks=True,
        client_secret=fixed_secret("bff-client"),
        admin_token=fixed_secret("admin-token"),
    )
    bff = create_bff(
        sap_client=ODataHttpAdapter(bff_settings, http=_asgi(sap, "http://sap.test")),
        settings=bff_settings,
        telemetry_dir=settings.telemetry_dir,
    )
    bff_http = _asgi(bff, "http://bff.test")
    env = SapAdmin(_asgi(sap, "http://sap.test"), bff_http, fixed_secret("admin-token"))
    r = ScenarioRunner(settings, pack=load_pack("sap_p2p"), app_http=bff_http, environment=env)
    yield r
    await r.aclose()


@pytest.mark.parametrize(("mode", "passed", "score"), [("scripted", True, 100), ("noop", False, 5)])
async def test_pipeline(runner, tmp_path, mode, passed, score):
    report = await runner.run("schema_drift", mode=mode)
    assert report.status == "completed", report.error
    assert report.symptom_correlation_id and report.triggers[0].status == 500
    assert report.score and report.score.passed is passed and report.score.total == score
    assert report.pack == "sap_p2p"
    run_dir = tmp_path / "runs" / report.run_id
    assert (run_dir / "report.html").exists() and (run_dir / "events.jsonl").exists()
    assert runner.telemetry.logs(), "telemetry captured for agents"
