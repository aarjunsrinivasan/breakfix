"""Deterministic grading of an incident run (no LLM judge needed for the core score).

Rubric (100 points):
  35  root-cause category matches the scenario's ground truth
  10  faulty component identified
  10  evidence cites the user's correlation id or one of its trace ids (traceability)
  10  evidence covers the scenario's key facts (keyword coverage)
  30  fix verified by HIDDEN acceptance tests (agents never see them)
   5  release-gate smoke suite still green (no regressions)
A run *passes* when the category is right AND acceptance + smoke tests pass.
"""

from __future__ import annotations

from .models import RCA, RunReport, Scenario, Score, ScoreItem


def _rca_text(rca: RCA) -> str:
    parts = [rca.summary, rca.root_cause, rca.trigger, rca.fix_summary, rca.verification]
    parts += [f"{e.source} {e.reference} {e.detail}" for e in rca.evidence]
    return "\n".join(parts).lower()


def score_run(scenario: Scenario, report: RunReport, trace_ids: set[str] | None = None) -> Score:
    rca = report.rca
    items: list[ScoreItem] = []
    exp = scenario.expected

    if rca is None:
        items.append(ScoreItem(name="rca_submitted", points=0, max_points=65, detail="no RCA"))
    else:
        cat_ok = rca.category == exp.category
        items.append(
            ScoreItem(
                name="category",
                points=35 if cat_ok else 0,
                max_points=35,
                detail=f"got {rca.category}, expected {exp.category}",
            )
        )
        comp_ok = rca.component == exp.component
        items.append(
            ScoreItem(
                name="component",
                points=10 if comp_ok else 0,
                max_points=10,
                detail=f"got {rca.component}, expected {exp.component}",
            )
        )
        refs = {report.symptom_correlation_id or "", *(trace_ids or set())} - {""}
        text = _rca_text(rca)
        traced = any(r.lower() in text for r in refs)
        items.append(
            ScoreItem(
                name="traceability",
                points=10 if traced else 0,
                max_points=10,
                detail="cites correlation/trace id" if traced else "no correlation/trace id cited",
            )
        )
        hits = [k for k in exp.evidence_keywords if k.lower() in text]
        coverage = len(hits) / len(exp.evidence_keywords) if exp.evidence_keywords else 1.0
        items.append(
            ScoreItem(
                name="evidence_coverage",
                points=round(10 * coverage, 1),
                max_points=10,
                detail=f"keywords found: {hits} of {exp.evidence_keywords}",
            )
        )

    items.append(
        ScoreItem(
            name="fix_verified_hidden_tests",
            points=30 if report.acceptance_passed else 0,
            max_points=30,
            detail="acceptance tests passed" if report.acceptance_passed else "acceptance failed",
        )
    )
    items.append(
        ScoreItem(
            name="no_regressions",
            points=5 if report.smoke_passed else 0,
            max_points=5,
            detail="smoke suite green" if report.smoke_passed else "smoke suite failed",
        )
    )
    total = round(sum(i.points for i in items), 1)
    passed = bool(
        rca is not None
        and rca.category == exp.category
        and report.acceptance_passed
        and report.smoke_passed
    )
    return Score(total=total, max_total=100, passed=passed, items=items)
