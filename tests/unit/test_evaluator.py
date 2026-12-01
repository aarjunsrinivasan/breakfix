from breakfix.core.evaluator import score_run
from breakfix.core.models import RCA, Evidence, RunReport
from breakfix.core.pack import load_pack

SC = load_pack("sap_p2p").scenarios["pagination_truncation"]


def report(rca=None, acceptance=True, smoke=True):
    return RunReport(
        run_id="r",
        scenario_id=SC.id,
        scenario_title=SC.title,
        mode="test",
        started_at="now",
        symptom_correlation_id="inc-abcd-0",
        rca=rca,
        acceptance_passed=acceptance,
        smoke_passed=smoke,
    )


def rca(category="pagination", ref="inc-abcd-0"):
    return RCA(
        summary="BFF ignores @odata.nextLink",
        category=category,
        component="portal_bff",
        root_cause="_list reads only the first page",
        trigger="gateway page size lowered",
        evidence=[Evidence(source="logs", reference=ref, detail="nextLink present, page of 5")],
        fix_summary="follow nextLink",
        verification="regression test",
        confidence=0.9,
    )


def test_perfect_run_scores_100():
    s = score_run(SC, report(rca()))
    assert s.total == 100 and s.passed


def test_wrong_category_fails_even_with_working_fix():
    s = score_run(SC, report(rca(category="infrastructure")))
    assert not s.passed and s.total == 65


def test_right_diagnosis_without_verified_fix_fails():
    s = score_run(SC, report(rca(), acceptance=False))
    assert not s.passed and s.total == 70


def test_trace_id_counts_for_traceability():
    s = score_run(SC, report(rca(ref="trace 0af7651916cd43dd")), trace_ids={"0af7651916cd43dd"})
    assert next(i for i in s.items if i.name == "traceability").points == 10


def test_no_rca():
    s = score_run(SC, report(None))
    assert not s.passed and s.total == 35
