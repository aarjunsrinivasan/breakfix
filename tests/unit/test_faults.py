import pytest

from breakfix.packs.sap_p2p.sap_mock.faults import CATALOG, FaultRegistry


def test_enable_merges_defaults():
    reg = FaultRegistry()
    assert reg.enable("server_page_cap") == {"page_cap": 5}
    assert reg.enable("server_page_cap", {"page_cap": 2}) == {"page_cap": 2}
    assert reg.is_on("server_page_cap")
    reg.disable("server_page_cap")
    assert not reg.is_on("server_page_cap")


def test_unknown_fault_rejected():
    with pytest.raises(KeyError):
        FaultRegistry().enable("does_not_exist")


def test_tick_is_deterministic_per_fault():
    reg = FaultRegistry()
    reg.enable("stock_api_degraded")
    assert [reg.tick("stock_api_degraded") for _ in range(3)] == [0, 1, 2]
    reg.reset()
    assert reg.snapshot() == {}


def test_catalog_has_summaries():
    assert all(spec.summary for spec in CATALOG.values())
