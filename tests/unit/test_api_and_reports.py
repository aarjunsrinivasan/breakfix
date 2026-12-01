"""Harness API access control + run-id validation; report HTML escaping; demo scrubbing;
secrets; SSE tailing of half-written lines."""

import asyncio
import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from breakfix.agents.events import tail_jsonl
from breakfix.api import create_app
from breakfix.core.config import get_settings
from breakfix.core.models import RCA, Evidence, RunReport
from breakfix.core.reports import render_run_html
from breakfix.core.secrets import get_secret
from breakfix.demo import scrub


class FakeRunner:
    def __init__(self, pack):
        self.pack = pack
        self.scenarios = pack.scenarios
        self.calls = []

    async def run(self, scenario_id, mode, run_id):
        self.calls.append((scenario_id, mode))


@pytest.fixture
def client(monkeypatch, tmp_path):
    from breakfix.core.pack import load_pack

    monkeypatch.setenv("BREAKFIX_VAR_DIR", str(tmp_path))
    monkeypatch.delenv("BREAKFIX_API_TOKEN", raising=False)
    get_settings.cache_clear()
    runner = FakeRunner(load_pack("tests.fixtures.toy_pack.pack:ToyPack"))
    yield TestClient(create_app(runner=runner)), runner, monkeypatch
    get_settings.cache_clear()


def test_config_and_scenarios(client):
    c, _, _ = client
    assert c.get("/api/config").json()["modes"] == ["live", "pipeline", "solo", "scripted", "noop"]
    assert c.get("/api/scenarios").json() == [
        {
            "id": "wrong_sum",
            "title": "Sums are wrong",
            "severity": "P3",
            "upstream_change": "Nothing changed upstream; the toy app has always been wrong.",
            "customer_impact": "Asking for 2 + 2 gives the wrong answer.",
        }
    ]


@pytest.mark.parametrize("run_id", ["../../etc", "x", "a-20260101-000000-zzzz"])
def test_run_id_is_validated(client, run_id):
    c, _, _ = client
    assert c.get(f"/api/runs/{run_id}").status_code in (400, 404)


def test_loopback_may_start_runs_without_token(client):
    c, runner, _ = client
    assert c.post("/api/runs", json={"scenario_id": "wrong_sum", "mode": "live"}).status_code == 202


def test_token_required_when_configured(client):
    _, runner, monkeypatch = client
    monkeypatch.setenv("BREAKFIX_API_TOKEN", "s3cret")
    get_settings.cache_clear()
    c = TestClient(create_app(runner=FakeRunner(runner.pack)))
    body = {"scenario_id": "wrong_sum", "mode": "scripted"}
    assert c.post("/api/runs", json=body).status_code == 401
    bad = {"Authorization": "Bearer nope"}
    assert c.post("/api/runs", json=body, headers=bad).status_code == 401
    good = {"Authorization": "Bearer s3cret"}
    assert c.post("/api/runs", json=body, headers=good).status_code == 202


async def test_hung_run_is_stopped_and_recorded(client, tmp_path, monkeypatch):
    """A run past BREAKFIX_RUN_TIMEOUT_S must release the lock (so the dashboard's Run
    buttons come back) and show up as a failed run instead of disappearing."""
    _, runner, _ = client
    monkeypatch.setenv("BREAKFIX_RUN_TIMEOUT_S", "0.05")
    get_settings.cache_clear()

    class HungRunner(FakeRunner):
        async def run(self, scenario_id, mode, run_id):
            await asyncio.sleep(10)

    hung = HungRunner(runner.pack)
    hung.pack = runner.pack
    app = create_app(runner=hung)
    with TestClient(app) as c:
        r = c.post("/api/runs", json={"scenario_id": "wrong_sum", "mode": "scripted"})
        assert r.status_code == 202
        run_id = r.json()["run_id"]
        assert c.get("/api/runs").json()["active"] == run_id
        assert c.post("/api/runs", json={"scenario_id": "wrong_sum"}).status_code == 409
        for _ in range(50):
            await asyncio.sleep(0.02)
            if c.get("/api/runs").json()["active"] is None:
                break
        assert c.get("/api/runs").json()["active"] is None
        report = c.get(f"/api/runs/{run_id}").json()
        assert report["status"] == "failed" and "exceeded" in report["error"]


def test_remote_live_run_refused_without_token(client):
    c, _, _ = client
    remote = TestClient(c.app, client=("203.0.113.7", 1234))
    r = remote.post("/api/runs", json={"scenario_id": "wrong_sum", "mode": "live"})
    assert r.status_code == 403


def test_report_html_escapes_agent_text():
    evil = "<script>alert(1)</script>"
    report = RunReport(
        run_id="r",
        scenario_id="s",
        scenario_title=evil,
        mode="live",
        started_at="now",
        fix_diff=evil,
        rca=RCA(
            summary=evil,
            category="other",
            component="x",
            root_cause=evil,
            trigger=evil,
            evidence=[Evidence(source="logs", reference=evil, detail=evil)],
            fix_summary=evil,
            verification=evil,
            confidence=0.5,
        ),
    )
    html = render_run_html(report)
    assert "<script>" not in html and "&lt;script&gt;" in html


def test_demo_scrub_removes_local_paths():
    var = Path("/Users/alice/proj/var")
    text = (
        '{"workspace": "/Users/alice/proj/var/runs/x/workspace", "repo": "/Users/alice/proj/src",'
        ' "h": "/home/bob/x"}'
    )
    out = scrub(text, var)
    assert "/Users/" not in out and "/home/" not in out and "alice" not in out
    assert "proj" not in out and '"<repo>/src"' in out


def test_secrets_are_random_persistent_and_private(tmp_path, monkeypatch):
    monkeypatch.delenv("BREAKFIX_SECRET_X_TEST", raising=False)
    a = get_secret("x-test", tmp_path)
    assert a == get_secret("x-test", tmp_path) and len(a) >= 32
    assert oct((tmp_path / "x-test").stat().st_mode)[-3:] == "600"
    monkeypatch.setenv("BREAKFIX_SECRET_X_TEST", "from-env")
    assert get_secret("x-test", tmp_path) == "from-env"
    with pytest.raises(ValueError):
        get_secret("../escape", tmp_path)


async def test_tail_jsonl_waits_for_complete_lines(tmp_path):
    path = tmp_path / "events.jsonl"
    path.write_text(json.dumps({"n": 1}) + "\n" + '{"n": ')
    gen = tail_jsonl(path, poll=0.01)
    assert await anext(gen) == {"n": 1}
    with path.open("a") as fh:
        fh.write("2}\n")
    assert await asyncio.wait_for(anext(gen), 1) == {"n": 2}
    await gen.aclose()
    assert os.path.exists(path)
