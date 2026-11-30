import os

from breakfix.core.loader import load_package_from


def calc():
    return load_package_from(os.environ["BREAKFIX_APP_PATH"], "calc_ws")
