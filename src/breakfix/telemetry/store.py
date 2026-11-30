"""Read-side queries over the JSONL logs/traces written by the services.

Kept separate from the MCP wiring so it is unit-testable and reusable (dashboard, CLI).
Results are deliberately compact - every byte returned lands in an agent's context window.
"""

from __future__ import annotations

import json
import re
import statistics
import time
from collections import defaultdict
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

LOG_NOISE = {"ts", "level", "service", "event", "correlation_id", "trace_id", "span_id"}


def _read_jsonl(path: Path) -> Iterator[dict[str, Any]]:
    if not path.exists():
        return
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                try:
                    yield json.loads(line)
                except json.JSONDecodeError:
                    continue


def _ts_epoch(ts: str | None) -> float:
    if not ts:
        return 0.0
    try:
        return datetime.fromisoformat(ts).timestamp()
    except ValueError:
        return 0.0


_SERVICE = re.compile(r"^[A-Za-z0-9_.-]+$")


def _pattern(kind: str, service: str | None) -> str:
    if service is None:
        return f"{kind}-*.jsonl"
    if not _SERVICE.match(service):  # the name is used in a glob pattern
        raise ValueError(f"invalid service name {service!r}")
    return f"{kind}-{service}.jsonl"


class TelemetryStore:
    def __init__(self, directory: Path) -> None:
        self.directory = directory

    # ------------------------------------------------------------------ raw access
    def services(self) -> list[str]:
        names = {p.stem.split("-", 1)[1] for p in self.directory.glob("logs-*.jsonl")}
        names |= {p.stem.split("-", 1)[1] for p in self.directory.glob("traces-*.jsonl")}
        return sorted(names)

    def logs(self, service: str | None = None) -> list[dict[str, Any]]:
        pattern = _pattern("logs", service)
        rows = [r for p in self.directory.glob(pattern) for r in _read_jsonl(p)]
        rows.sort(key=lambda r: r.get("ts", ""))
        return rows

    def spans(self, service: str | None = None) -> list[dict[str, Any]]:
        pattern = _pattern("traces", service)
        rows = [r for p in self.directory.glob(pattern) for r in _read_jsonl(p)]
        rows.sort(key=lambda r: r.get("start_ns", 0))
        return rows

    # ------------------------------------------------------------------ queries
    def search_logs(
        self,
        *,
        correlation_id: str | None = None,
        trace_id: str | None = None,
        service: str | None = None,
        level: str | None = None,
        contains: str | None = None,
        since_minutes: float | None = None,
        limit: int = 50,
    ) -> dict[str, Any]:
        cutoff = time.time() - since_minutes * 60 if since_minutes else None
        levels = {"debug": 0, "info": 1, "warning": 2, "error": 3, "critical": 4}
        min_level = levels.get((level or "").lower(), 0)
        needle = contains.lower() if contains else None
        hits = []
        for r in self.logs(service):
            if correlation_id and r.get("correlation_id") != correlation_id:
                continue
            if trace_id and r.get("trace_id") != trace_id:
                continue
            if levels.get(str(r.get("level", "info")).lower(), 1) < min_level:
                continue
            if cutoff and _ts_epoch(r.get("ts")) < cutoff:
                continue
            if needle and needle not in json.dumps(r, default=str).lower():
                continue
            hits.append(r)
        truncated = len(hits) > limit
        hits = hits[-limit:]
        return {
            "matched": len(hits) if not truncated else f">{limit}",
            "truncated": truncated,
            "logs": [self._compact_log(r) for r in hits],
        }

    @staticmethod
    def _compact_log(r: dict[str, Any]) -> dict[str, Any]:
        out = {
            "ts": r.get("ts"),
            "level": r.get("level"),
            "service": r.get("service"),
            "event": r.get("event"),
            "correlation_id": r.get("correlation_id"),
            "trace_id": r.get("trace_id"),
        }
        extra = {k: v for k, v in r.items() if k not in LOG_NOISE}
        if "exception" in extra:
            extra["exception"] = str(extra["exception"])[-1500:]
        out["fields"] = extra
        return out

    def find_traces(self, correlation_id: str) -> list[dict[str, Any]]:
        roots: dict[str, dict[str, Any]] = {}
        for s in self.spans():
            if s.get("attributes", {}).get("correlation_id") == correlation_id:
                tid = s["trace_id"]
                if tid not in roots or s["start_ns"] < roots[tid]["start_ns"]:
                    roots[tid] = s
        return [
            {
                "trace_id": tid,
                "root": s["name"],
                "service": s["service"],
                "status": s["status"],
                "http_status": s.get("attributes", {}).get("http.status_code"),
                "duration_ms": s["duration_ms"],
            }
            for tid, s in roots.items()
        ]

    def get_trace(self, trace_id: str) -> dict[str, Any]:
        spans = [s for s in self.spans() if s.get("trace_id") == trace_id]
        if not spans:
            return {"trace_id": trace_id, "spans": [], "error": "trace not found"}
        t0 = min(s["start_ns"] for s in spans)
        by_id = {s["span_id"]: s for s in spans}

        def depth(s: dict[str, Any]) -> int:
            d, cur = 0, s
            while cur.get("parent_span_id") in by_id:
                cur = by_id[cur["parent_span_id"]]
                d += 1
            return d

        rendered = []
        for s in sorted(spans, key=lambda s: s["start_ns"]):
            attrs = s.get("attributes", {})
            entry = {
                "depth": depth(s),
                "span_id": s["span_id"],
                "service": s["service"],
                "name": s["name"],
                "kind": s["kind"],
                "offset_ms": round((s["start_ns"] - t0) / 1e6, 1),
                "duration_ms": s["duration_ms"],
                "status": s["status"],
                "http_status": attrs.get("http.status_code"),
            }
            if s.get("status_message"):
                entry["status_message"] = s["status_message"]
            exc = [e for e in s.get("events", []) if e["name"] == "exception"]
            if exc:
                a = exc[0]["attributes"]
                entry["exception"] = {
                    "type": a.get("exception.type"),
                    "message": a.get("exception.message"),
                    "stacktrace_tail": str(a.get("exception.stacktrace", ""))[-1200:],
                }
            rendered.append(entry)
        return {"trace_id": trace_id, "span_count": len(spans), "spans": rendered}

    def list_error_spans(
        self, *, service: str | None = None, since_minutes: float | None = None, limit: int = 30
    ) -> dict[str, Any]:
        cutoff_ns = (time.time() - since_minutes * 60) * 1e9 if since_minutes else 0
        errs = [
            s
            for s in self.spans(service)
            if s.get("status") == "ERROR" and s.get("start_ns", 0) >= cutoff_ns
        ]
        return {
            "count": len(errs),
            "spans": [
                {
                    "trace_id": s["trace_id"],
                    "service": s["service"],
                    "name": s["name"],
                    "status_message": s.get("status_message"),
                    "http_status": s.get("attributes", {}).get("http.status_code"),
                    "correlation_id": s.get("attributes", {}).get("correlation_id"),
                    "duration_ms": s["duration_ms"],
                }
                for s in errs[-limit:]
            ],
        }

    def metrics_summary(
        self, *, service: str | None = None, since_minutes: float | None = None
    ) -> dict[str, Any]:
        """RED metrics (rate, errors, duration) per span name, derived from traces."""
        cutoff_ns = (time.time() - since_minutes * 60) * 1e9 if since_minutes else 0
        groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
        for s in self.spans(service):
            if s.get("start_ns", 0) >= cutoff_ns:
                groups[(s["service"], s["name"])].append(s)
        out = []
        for (svc, name), spans in sorted(groups.items()):
            durations = sorted(s["duration_ms"] for s in spans)
            codes: dict[str, int] = defaultdict(int)
            for s in spans:
                codes[str(s.get("attributes", {}).get("http.status_code", "n/a"))] += 1
            errors = sum(1 for s in spans if s.get("status") == "ERROR")
            out.append(
                {
                    "service": svc,
                    "operation": name,
                    "count": len(spans),
                    "error_rate": round(errors / len(spans), 3),
                    "p50_ms": round(statistics.median(durations), 1),
                    "p95_ms": round(
                        durations[min(len(durations) - 1, int(len(durations) * 0.95))], 1
                    ),
                    "status_codes": dict(codes),
                }
            )
        return {"operations": out}

    def clear(self) -> None:
        for p in [*self.directory.glob("logs-*.jsonl"), *self.directory.glob("traces-*.jsonl")]:
            p.write_text("")
