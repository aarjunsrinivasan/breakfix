"""OpenTelemetry tracing with a JSONL file exporter.

Each service gets its own ``TracerProvider`` (rather than the process-global one) so that
several services can run in one process (tests, in-process stacks) and still be
attributed correctly. Spans are written to ``<telemetry_dir>/traces-<service>.jsonl``, which
the observability MCP server reads.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor, SpanExporter, SpanExportResult
from opentelemetry.trace import Tracer

_providers: dict[str, TracerProvider] = {}
_lock = threading.Lock()


def _hex(value: int, width: int) -> str:
    return format(value, f"0{width}x")


def span_to_dict(span: ReadableSpan) -> dict[str, Any]:
    ctx = span.get_span_context()
    parent = span.parent
    start = span.start_time or 0
    end = span.end_time or start
    return {
        "trace_id": _hex(ctx.trace_id, 32) if ctx else None,
        "span_id": _hex(ctx.span_id, 16) if ctx else None,
        "parent_span_id": _hex(parent.span_id, 16) if parent else None,
        "name": span.name,
        "kind": span.kind.name if span.kind else None,
        "service": span.resource.attributes.get("service.name"),
        "start_ns": start,
        "end_ns": end,
        "duration_ms": round((end - start) / 1e6, 2),
        "status": span.status.status_code.name,
        "status_message": span.status.description,
        "attributes": dict(span.attributes or {}),
        "events": [{"name": e.name, "attributes": dict(e.attributes or {})} for e in span.events],
    }


class JsonlSpanExporter(SpanExporter):
    def __init__(self, path: Path) -> None:
        self._path = path
        self._lock = threading.Lock()
        path.parent.mkdir(parents=True, exist_ok=True)

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        lines = "".join(json.dumps(span_to_dict(s), default=str) + "\n" for s in spans)
        with self._lock, self._path.open("a", encoding="utf-8") as fh:
            fh.write(lines)
        return SpanExportResult.SUCCESS

    def shutdown(self) -> None:  # pragma: no cover - nothing to release
        return None


def configure_tracing(service: str, telemetry_dir: Path | None) -> TracerProvider:
    """Create (once) the provider for ``service``. Idempotent."""
    with _lock:
        if service in _providers:
            return _providers[service]
        provider = TracerProvider(resource=Resource.create({"service.name": service}))
        if telemetry_dir is not None:
            exporter = JsonlSpanExporter(telemetry_dir / f"traces-{service}.jsonl")
            provider.add_span_processor(SimpleSpanProcessor(exporter))
        _providers[service] = provider
        return provider


def tracer_for(service: str) -> Tracer:
    provider = _providers.get(service) or configure_tracing(service, None)
    return provider.get_tracer(f"breakfix.{service}")
