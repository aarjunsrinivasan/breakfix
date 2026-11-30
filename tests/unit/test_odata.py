import pytest

from breakfix.packs.sap_p2p.sap_mock.odata import (
    ODataError,
    QueryOptions,
    next_link,
    parse_filter,
    parse_key,
    run_query,
)

ROWS = [
    {"Id": f"{i:03d}", "Qty": i, "Name": f"item {i}", "Plant": "FRE1" if i % 2 else "HAY1"}
    for i in range(1, 13)
]
FIELDS = set(ROWS[0])


def test_filter_eq_and_contains():
    clauses = parse_filter("Plant eq 'FRE1' and contains(Name,'1')", FIELDS)
    assert clauses == [("Plant", "eq", "FRE1"), ("Name", "contains", "1")]
    res = run_query(ROWS, QueryOptions(filter="Plant eq 'FRE1' and Qty ge 5"), 100)
    assert [r["Qty"] for r in res.rows] == [5, 7, 9, 11]


def test_quoted_and_inside_literal_is_not_split():
    assert parse_filter("Name eq 'salt and pepper'", FIELDS) == [("Name", "eq", "salt and pepper")]


@pytest.mark.parametrize("expr", ["Qty eq", "Nope eq 1", "Qty between 1"])
def test_invalid_filter_is_400(expr):
    with pytest.raises(ODataError) as e:
        parse_filter(expr, FIELDS)
    assert e.value.status == 400


def test_server_driven_paging_sets_next_skip():
    res = run_query(ROWS, QueryOptions(), page_cap=5)
    assert len(res.rows) == 5 and res.next_skip == 5 and res.total == 12
    last = run_query(ROWS, QueryOptions(skip=10), page_cap=5)
    assert len(last.rows) == 2 and last.next_skip is None


def test_client_top_within_cap_has_no_next_link():
    res = run_query(ROWS, QueryOptions(top=3), page_cap=5)
    assert len(res.rows) == 3 and res.next_skip is None


def test_next_link_preserves_options():
    link = next_link("/svc/A", QueryOptions(filter="Qty gt 1", top=10), 5)
    assert "%24skip=5" in link and "%24filter=Qty+gt+1" in link and "%24top=5" in link


def test_orderby_desc_and_select():
    res = run_query(ROWS, QueryOptions(orderby="Qty desc", select="Id", top=2), 100)
    assert res.rows == [{"Id": "012"}, {"Id": "011"}]


def test_parse_keys():
    assert parse_key("'4500000001'", ("PurchaseOrder",)) == {"PurchaseOrder": "4500000001"}
    composite = parse_key("A='1',B='00010'", ("A", "B"))
    assert composite == {"A": "1", "B": "00010"}
    with pytest.raises(ODataError):
        parse_key("A='1'", ("A", "B"))
