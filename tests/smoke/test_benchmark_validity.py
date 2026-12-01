"""The benchmark is only meaningful if every hidden acceptance test
FAILS on the shipped (buggy) code and PASSES once the reference fix is applied."""

import pytest

from breakfix.core.pack import load_pack
from breakfix.core.workspace import apply_patch, create_workspace, run_pytest, workspace_diff

PACK = load_pack("sap_p2p")


@pytest.mark.parametrize("scenario_id", list(PACK.scenarios))
def test_acceptance_discriminates(tmp_path, scenario_id):
    sc = PACK.scenarios[scenario_id]
    baseline_ok, out = run_pytest([sc.acceptance_path], PACK.app_source, PACK.acceptance_dir)
    assert not baseline_ok, f"acceptance passes on buggy code:\n{out}"

    ws = create_workspace(tmp_path, PACK)
    apply_patch(ws, sc.reference_fix_path)
    assert workspace_diff(ws, PACK.app_dirname), "reference fix changed nothing"
    fixed_ok, out = run_pytest(
        [sc.acceptance_path, PACK.acceptance_dir / PACK.smoke_test],
        ws / PACK.app_dirname,
        PACK.acceptance_dir,
    )
    assert fixed_ok, f"reference fix does not pass acceptance + smoke:\n{out}"
