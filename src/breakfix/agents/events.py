"""Run event stream: an append-only JSONL audit trail plus live fan-out (dashboard SSE)."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

Listener = Callable[[dict[str, Any]], None]


class EventSink:
    """Collects events for one run. Thread-/task-safe enough for a single event loop."""

    def __init__(self, run_id: str, path: Path | None = None) -> None:
        self.run_id = run_id
        self.path = path
        self._listeners: list[Listener] = []
        self.events: list[dict[str, Any]] = []
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)

    def subscribe(self, listener: Listener) -> None:
        self._listeners.append(listener)

    def emit(self, kind: str, agent: str, **data: Any) -> dict[str, Any]:
        event = {"ts": time.time(), "run_id": self.run_id, "kind": kind, "agent": agent, **data}
        self.events.append(event)
        if self.path is not None:
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(event, default=str) + "\n")
        for listener in list(self._listeners):
            try:
                listener(event)
            except Exception:  # noqa: BLE001 - a broken listener must never break a run
                pass
        return event


class NullSink(EventSink):
    def __init__(self) -> None:
        super().__init__("null", None)


def summarize(value: Any, limit: int = 400) -> str:
    text = value if isinstance(value, str) else json.dumps(value, default=str)
    return text if len(text) <= limit else text[: limit - 3] + "..."


async def tail_jsonl(path: Path, poll: float = 0.4) -> AsyncIterator[dict[str, Any]]:
    """Yield JSON objects appended to ``path`` (used for SSE). A line still being written
    (no trailing newline yet) is picked up on the next poll."""
    offset = 0
    while True:
        if path.exists():
            with path.open("rb") as fh:
                fh.seek(offset)
                for raw in fh:
                    if not raw.endswith(b"\n"):
                        break
                    offset += len(raw)
                    if raw.strip():
                        try:
                            yield json.loads(raw)
                        except json.JSONDecodeError:
                            continue
        await asyncio.sleep(poll)
