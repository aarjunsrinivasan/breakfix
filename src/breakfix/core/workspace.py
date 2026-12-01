"""Per-run sandbox workspace: what agents can see and change.

var/runs/<run_id>/
  events.jsonl            audit trail (all agents)
  verifier_kit/           files only the test-verifier may read (pack-provided)
  workspace/
    <app>/                editable copy of the app under test
    baseline/<app>/       pristine copy ("fails before fix" reference)
    tests_smoke/          release-gate smoke tests
    tests_regression/     regression tests written by agents
    conftest.py, pytest.ini  `--app baseline|patched` switch
    + pack workspace_files() (e.g. TESTING.md)
"""

from __future__ import annotations

import difflib
import os
import shutil
import subprocess
import sys
from pathlib import Path

from .models import RegressionCheck
from .pack import ScenarioPack

APP_PATH_ENV = "BREAKFIX_APP_PATH"
IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc")
# Only these variables reach code the agents wrote or modified. In particular no
# ANTHROPIC_API_KEY or cloud credentials.
SAFE_ENV = ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "VIRTUAL_ENV", "PYTHONPATH")

CONFTEST = '''\
"""Workspace test configuration: choose which copy of the app the in-process stack loads."""
import os
from pathlib import Path

HERE = Path(__file__).parent
APP_DIR = {app_dir!r}
os.environ.setdefault("BREAKFIX_LOG_STDOUT", "0")


def pytest_addoption(parser):
    parser.addoption("--app", choices=["patched", "baseline"], default="patched",
                     help="test ./{app_dir} (patched) or ./baseline/{app_dir}")


def pytest_configure(config):
    base = HERE if config.getoption("--app") == "patched" else HERE / "baseline"
    os.environ["{env}"] = str(base / APP_DIR)
'''

PYTEST_INI = """\
[pytest]
asyncio_mode = auto
asyncio_default_fixture_loop_scope = function
addopts = -p no:cacheprovider
"""


def safe_env(**extra: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k in SAFE_ENV or k.startswith("BREAKFIX_")}
    env = {k: v for k, v in env.items() if not k.startswith("BREAKFIX_SECRET_")}
    return {**env, "BREAKFIX_LOG_STDOUT": "0", **extra}


def create_workspace(run_dir: Path, pack: ScenarioPack) -> Path:
    ws = run_dir / "workspace"
    if ws.exists():
        shutil.rmtree(ws)
    app = pack.app_dirname
    shutil.copytree(pack.app_source, ws / app, ignore=IGNORE)
    shutil.copytree(pack.app_source, ws / "baseline" / app, ignore=IGNORE)
    (ws / "tests_smoke").mkdir()
    shutil.copy(pack.acceptance_dir / pack.smoke_test, ws / "tests_smoke" / pack.smoke_test)
    (ws / "tests_regression").mkdir()
    (ws / "conftest.py").write_text(CONFTEST.format(app_dir=app, env=APP_PATH_ENV))
    (ws / "pytest.ini").write_text(PYTEST_INI)
    for name, content in pack.workspace_files().items():
        (ws / name).write_text(content)
    kit = run_dir / "verifier_kit"
    kit.mkdir(exist_ok=True)
    for name, content in pack.verifier_kit().items():
        (kit / name).write_text(content)
    return ws


def _files(root: Path) -> set[Path]:
    return {
        p.relative_to(root) for p in root.rglob("*") if p.is_file() and "__pycache__" not in p.parts
    }


def workspace_diff(ws: Path, app_dir: str) -> str:
    """Unified diff baseline -> patched (what the agents changed)."""
    base, patched = ws / "baseline" / app_dir, ws / app_dir
    chunks: list[str] = []
    for rel in sorted(_files(base) | _files(patched)):
        a, b = base / rel, patched / rel
        a_lines = a.read_text().splitlines(keepends=True) if a.exists() else []
        b_lines = b.read_text().splitlines(keepends=True) if b.exists() else []
        if a_lines != b_lines:
            chunks.extend(
                difflib.unified_diff(a_lines, b_lines, f"a/{app_dir}/{rel}", f"b/{app_dir}/{rel}")
            )
    return "".join(chunks)


def apply_patch(ws: Path, patch: Path) -> None:
    subprocess.run(
        ["patch", "-p1", "--forward", "--silent", "-i", str(patch)],
        cwd=ws,
        check=True,
        capture_output=True,
    )


def run_pytest(
    targets: list[Path], app_path: Path, acceptance_dir: Path, timeout: int = 300
) -> tuple[bool, str]:
    """Run hidden acceptance / smoke tests against an app copy in a clean subprocess."""
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            *map(str, targets),
            "-c",
            str(acceptance_dir / "pytest.ini"),
            "--rootdir",
            str(acceptance_dir),
            "-q",
            "-p",
            "no:cacheprovider",
        ],
        env=safe_env(**{APP_PATH_ENV: str(app_path)}),
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    output = (proc.stdout + proc.stderr)[-4000:]
    return proc.returncode == 0, output


# pytest exit codes: 0 all passed, 1 some tests failed, 5 no tests collected.
PYTEST_FAILED, PYTEST_NO_TESTS = 1, 5


def run_workspace_tests(
    ws: Path, target: str, app: str = "patched", timeout: int = 300
) -> tuple[int, str]:
    """Run tests from the workspace (e.g. the agents' tests_regression) exactly as the agents
    were told to, with the workspace's own conftest and ``--app baseline|patched`` switch.
    Agent-written code, so it runs in a clean subprocess with no secrets in its environment."""
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            target,
            "-q",
            "--app",
            app,
            "-c",
            str(ws / "pytest.ini"),
            "--rootdir",
            str(ws),
            "-p",
            "no:cacheprovider",
        ],
        cwd=ws,
        env=safe_env(),
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    return proc.returncode, (proc.stdout + proc.stderr)[-4000:]


def check_regression_test(ws: Path) -> RegressionCheck:
    """Run the agents' tests_regression against the original and the patched app."""
    if not any((ws / "tests_regression").glob("test_*.py")):
        return RegressionCheck()
    base_rc, base_out = run_workspace_tests(ws, "tests_regression", app="baseline")
    if base_rc == PYTEST_NO_TESTS:
        return RegressionCheck(baseline_output=base_out)
    patched_rc, patched_out = run_workspace_tests(ws, "tests_regression", app="patched")
    return RegressionCheck(
        present=True,
        # Exit code 1 means tests ran and failed; import or collection errors (2-4) don't count.
        fails_on_baseline=base_rc == PYTEST_FAILED,
        passes_on_patched=patched_rc == 0,
        baseline_output=base_out,
        patched_output=patched_out,
    )
