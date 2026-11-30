"""Local secrets: random per installation instead of hardcoded defaults.

``get_secret("admin-token")`` returns, in order:
  1. env var ``BREAKFIX_SECRET_ADMIN_TOKEN`` (for containers / CI), or
  2. ``<var_dir>/secrets/admin-token``, created on first use with a random value (0600).

Several services start concurrently and must agree on the value, so the file is created
atomically with ``O_EXCL`` and losers of the race read the winner's value.
"""

from __future__ import annotations

import os
import re
import secrets
import time
from pathlib import Path

from .config import get_settings

_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")


def _env_name(name: str) -> str:
    return "BREAKFIX_SECRET_" + name.upper().replace("-", "_")


def get_secret(name: str, directory: Path | None = None) -> str:
    if not _NAME.match(name):
        raise ValueError(f"invalid secret name {name!r}")
    if value := os.environ.get(_env_name(name)):
        return value
    directory = directory or get_settings().secrets_dir
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return _read(path)
    value = secrets.token_urlsafe(32)
    with os.fdopen(fd, "w") as fh:
        fh.write(value)
    return value


def _read(path: Path, attempts: int = 50) -> str:
    # Another process created the file but may not have written it yet.
    for _ in range(attempts):
        if value := path.read_text().strip():
            return value
        time.sleep(0.01)
    raise RuntimeError(f"secret file {path} is empty")
