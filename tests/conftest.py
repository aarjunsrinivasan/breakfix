import os
import tempfile

os.environ.setdefault("BREAKFIX_LOG_STDOUT", "0")
# Keep generated secrets, keys and telemetry out of the repo's var/ during tests.
os.environ.setdefault("BREAKFIX_VAR_DIR", tempfile.mkdtemp(prefix="breakfix-tests-"))

# The toy pack's hidden tests are run by the harness under test, not collected directly.
collect_ignore = ["fixtures"]

import pytest  # noqa: E402

from breakfix.packs.sap_p2p.stack import make_stack  # noqa: E402


@pytest.fixture
async def stack():
    async with make_stack() as s:
        yield s
