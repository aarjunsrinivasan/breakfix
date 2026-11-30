from _app import calc


def test_add():
    assert calc().add(2, 2) == 4
