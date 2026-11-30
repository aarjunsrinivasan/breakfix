import json

from breakfix.telemetry.store import TelemetryStore


def _write(path, rows):
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))


def test_queries(tmp_path):
    _write(
        tmp_path / "logs-portal-bff.jsonl",
        [
            {
                "ts": "2026-11-30T10:00:00+00:00",
                "level": "info",
                "service": "portal-bff",
                "event": "http_request",
                "correlation_id": "c1",
                "trace_id": "t1",
            },
            {
                "ts": "2026-11-30T10:00:01+00:00",
                "level": "error",
                "service": "portal-bff",
                "event": "upstream_sap_error",
                "correlation_id": "c1",
                "trace_id": "t1",
                "sap_status": 403,
            },
        ],
    )
    span = {
        "trace_id": "t1",
        "service": "portal-bff",
        "kind": "SERVER",
        "status": "ERROR",
        "status_message": "HTTP 502",
        "attributes": {"correlation_id": "c1", "http.status_code": 502},
        "events": [],
    }
    _write(
        tmp_path / "traces-portal-bff.jsonl",
        [
            {
                **span,
                "span_id": "a",
                "parent_span_id": None,
                "name": "GET /api/x",
                "start_ns": 0,
                "end_ns": 5_000_000,
                "duration_ms": 5.0,
            },
            {
                **span,
                "span_id": "b",
                "parent_span_id": "a",
                "name": "SAP GET",
                "kind": "CLIENT",
                "start_ns": 1_000_000,
                "end_ns": 3_000_000,
                "duration_ms": 2.0,
                "attributes": {"http.status_code": 403},
            },
        ],
    )
    store = TelemetryStore(tmp_path)
    assert store.services() == ["portal-bff"]
    errs = store.search_logs(correlation_id="c1", level="error")
    assert errs["matched"] == 1 and errs["logs"][0]["fields"]["sap_status"] == 403
    assert store.find_traces("c1")[0]["http_status"] == 502
    trace = store.get_trace("t1")
    assert [s["depth"] for s in trace["spans"]] == [0, 1]
    metrics = store.metrics_summary()["operations"]
    assert {m["operation"] for m in metrics} == {"GET /api/x", "SAP GET"}
    store.clear()
    assert store.logs() == []
