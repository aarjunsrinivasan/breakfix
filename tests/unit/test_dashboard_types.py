"""The dashboard's hand-written TS types must list the same fields as the Python models."""

import re
from pathlib import Path

import pytest

from breakfix.core.models import RCA, RegressionCheck, RunReport, Score, TriggerOutcome

TYPES = Path(__file__).resolve().parents[2] / "dashboard" / "src" / "types.ts"


def ts_fields(interface: str) -> set[str]:
    body = re.search(rf"export interface {interface} \{{(.*?)\n\}}", TYPES.read_text(), re.S)
    assert body, f"interface {interface} not found in {TYPES}"
    return set(re.findall(r"^  (\w+)\??:", body.group(1), re.M))


@pytest.mark.parametrize("model", [RunReport, RCA, Score, TriggerOutcome, RegressionCheck])
def test_ts_interface_matches_model(model):
    assert ts_fields(model.__name__) == set(model.model_fields)
