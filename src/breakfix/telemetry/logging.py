"""Structured JSON logging (structlog) correlated with traces.

Every log line carries ``service``, ``correlation_id``, ``trace_id`` and ``span_id`` so that
an agent can pivot from a user-visible error -> log line -> distributed trace.
Lines are written to stdout and to ``<telemetry_dir>/logs-<service>.jsonl``.
"""

from __future__ import annotations

import json
import logging
import os
import sys
import threading
from contextvars import ContextVar
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TextIO

import structlog
from opentelemetry import trace
from structlog.typing import EventDict

correlation_id_var: ContextVar[str | None] = ContextVar("correlation_id", default=None)
service_var: ContextVar[str | None] = ContextVar("service", default=None)

# service -> open append handle. Kept open: reopening the file per log line is slow.
_sinks: dict[str, TextIO] = {}
_sink_lock = threading.Lock()
_configured = False


def _add_context(_: Any, __: str, event_dict: EventDict) -> EventDict:
    event_dict.setdefault("ts", datetime.now(UTC).isoformat(timespec="milliseconds"))
    event_dict.setdefault("service", service_var.get())
    if (cid := correlation_id_var.get()) is not None:
        event_dict.setdefault("correlation_id", cid)
    span_ctx = trace.get_current_span().get_span_context()
    if span_ctx and span_ctx.is_valid:
        event_dict.setdefault("trace_id", format(span_ctx.trace_id, "032x"))
        event_dict.setdefault("span_id", format(span_ctx.span_id, "016x"))
    return event_dict


def _file_sink(_: Any, __: str, event_dict: EventDict) -> EventDict:
    fh = _sinks.get(str(event_dict.get("service")))
    if fh is not None:
        line = json.dumps(event_dict, default=str) + "\n"
        with _sink_lock:
            fh.write(line)
            fh.flush()  # agents read these files while the services run
    return event_dict


def configure_logging(
    service: str, telemetry_dir: Path | None, *, stdout: bool | None = None
) -> None:
    """Register a file sink for ``service`` and configure structlog.

    Several services can share one process (tests, in-process stacks), so file sinks are
    per service, while the structlog pipeline (and the ``stdout`` choice) is set up once
    per process by the first call.
    """
    global _configured
    if telemetry_dir is not None:
        telemetry_dir.mkdir(parents=True, exist_ok=True)
        path = telemetry_dir / f"logs-{service}.jsonl"
        with _sink_lock:
            old = _sinks.get(service)
            if old is None or old.name != str(path):
                _sinks[service] = path.open("a", encoding="utf-8")
                if old is not None:
                    old.close()
    service_var.set(service)
    if _configured:
        return
    if stdout is None:
        stdout = os.environ.get("BREAKFIX_LOG_STDOUT", "1") != "0"
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            _add_context,
            structlog.processors.format_exc_info,
            _file_sink,
            structlog.processors.JSONRenderer(default=str),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(logging.INFO),
        logger_factory=(
            structlog.WriteLoggerFactory(file=sys.stdout)
            if stdout
            else structlog.ReturnLoggerFactory()
        ),
        cache_logger_on_first_use=False,
    )
    _configured = True


def get_logger(**initial: Any) -> structlog.stdlib.BoundLogger:
    return structlog.get_logger(**initial)
