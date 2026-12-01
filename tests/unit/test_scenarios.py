import pytest

from breakfix.core.pack import load_pack
from breakfix.packs.sap_p2p.sap_mock.faults import CATALOG

SCENARIOS = load_pack("sap_p2p").scenarios


def test_six_scenarios_load():
    assert len(SCENARIOS) == 6


@pytest.mark.parametrize("sc", SCENARIOS.values(), ids=list(SCENARIOS))
def test_scenario_is_well_formed(sc):
    assert sc.acceptance_path.exists()
    assert sc.reference_fix_path.exists()
    assert all(f.id in CATALOG for f in sc.faults)
    assert sum(step.symptom for step in sc.trigger) == 1
    assert "{correlation_id}" in sc.report


def test_public_view_hides_answer():
    view = next(iter(SCENARIOS.values())).public_view()
    assert set(view) == {"id", "title", "severity", "upstream_change", "customer_impact"}


@pytest.mark.parametrize("sc", SCENARIOS.values(), ids=list(SCENARIOS))
def test_plain_language_lines_do_not_spoil_the_answer(sc):
    """The one-liners are public. They may describe the symptom, not name the cause."""
    assert sc.upstream_change and sc.customer_impact
    public = (sc.upstream_change + sc.customer_impact).lower()
    assert sc.expected.category.replace("_", " ") not in public
