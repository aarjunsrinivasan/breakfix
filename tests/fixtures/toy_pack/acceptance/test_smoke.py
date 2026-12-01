import os

from breakfix.core.loader import load_package_from


def calc():
    # Self-contained (no _app import): this file is also copied into run workspaces.
    return load_package_from(os.environ["BREAKFIX_APP_PATH"], "calc_ws")


def test_add_zero():
    assert calc().add(3, 0) == 3
