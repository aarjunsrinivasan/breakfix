from _app import calc


def test_add_zero():
    assert calc().add(3, 0) == 3
