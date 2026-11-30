"""Release gate: the same smoke suite agents must keep green (high-traffic flows)."""

from breakfix.packs.sap_p2p.acceptance.test_smoke import (  # noqa: F401 - collected by pytest
    test_alt_unit_po_matches_without_faults,
    test_large_po_returns_all_lines,
    test_part_availability,
    test_post_goods_receipt,
    test_three_way_match_happy_path,
    test_unknown_po_is_reported_as_upstream_error,
)
