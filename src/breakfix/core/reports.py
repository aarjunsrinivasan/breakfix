"""Run reports (JSON + standalone HTML) and the eval scoreboard."""

from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any

from .models import RunReport

CSS = """
:root{font-family:system-ui,sans-serif;color-scheme:light dark}
body{max-width:980px;margin:2rem auto;padding:0 1rem;line-height:1.5}
h1{font-size:1.35rem;margin-bottom:.2rem}h2{font-size:1.05rem;margin-top:1.6rem}
.muted{color:GrayText}.pass{color:#067647;font-weight:600}.fail{color:#b42318;font-weight:600}
table{border-collapse:collapse;width:100%;font-size:.9rem}
th,td{text-align:left;padding:.3rem .5rem;border-bottom:1px solid color-mix(in srgb,CanvasText 12%,transparent);vertical-align:top}
td.num{text-align:right;font-variant-numeric:tabular-nums}
pre{background:color-mix(in srgb,CanvasText 6%,transparent);padding:.75rem;overflow:auto;font-size:.8rem;border-radius:6px}
code{font-family:ui-monospace,monospace}
"""


def _e(value: Any) -> str:
    return html.escape(str(value if value is not None else ""))


def _regression_html(r: RunReport) -> str:
    c = r.regression
    if c is None:
        return ""
    if not c.present:
        return "<h2>Agents' regression test</h2><p class=muted>No regression test written.</p>"

    def mark(ok: bool) -> str:
        return f'<span class="{"pass" if ok else "fail"}">{"yes" if ok else "no"}</span>'

    return f"""
<h2>Agents' regression test (checked by breakfix, not scored)</h2>
<table><tbody>
<tr><th>Fails on the original code</th><td>{mark(c.fails_on_baseline)}</td></tr>
<tr><th>Passes on the fixed code</th><td>{mark(c.passes_on_patched)}</td></tr>
</tbody></table>
<pre>{_e(c.baseline_output)}</pre><pre>{_e(c.patched_output)}</pre>"""


def render_run_html(r: RunReport) -> str:
    verdict = (
        f'<span class="{"pass" if r.score.passed else "fail"}">'
        f"{'PASS' if r.score.passed else 'FAIL'} · {r.score.total:g}/{r.score.max_total:g}</span>"
        if r.score
        else f'<span class="fail">{_e(r.status.upper())}</span>'
    )
    rows = "".join(
        f"<tr><td>{_e(i.name)}</td><td class=num>{i.points:g}/{i.max_points:g}</td>"
        f"<td>{_e(i.detail)}</td></tr>"
        for i in (r.score.items if r.score else [])
    )
    triggers = "".join(
        f"<tr><td><code>{_e(t.method)} {_e(t.path)}</code></td><td class=num>{t.status}</td>"
        f"<td><code>{_e(t.correlation_id)}</code></td><td>{'symptom' if t.symptom else ''}</td>"
        f"<td><code>{_e(t.response)}</code></td></tr>"
        for t in r.triggers
    )
    rca = ""
    if r.rca:
        ev = "".join(
            f"<tr><td>{_e(e.source)}</td><td><code>{_e(e.reference)}</code></td>"
            f"<td>{_e(e.detail)}</td></tr>"
            for e in r.rca.evidence
        )
        rca = f"""
<h2>Root-cause analysis</h2>
<p><b>{_e(r.rca.summary)}</b></p>
<table><tbody>
<tr><th>Category</th><td>{_e(r.rca.category)}</td></tr>
<tr><th>Component</th><td>{_e(r.rca.component)}</td></tr>
<tr><th>Root cause</th><td>{_e(r.rca.root_cause)}</td></tr>
<tr><th>Trigger</th><td>{_e(r.rca.trigger)}</td></tr>
<tr><th>Fix</th><td>{_e(r.rca.fix_summary)}</td></tr>
<tr><th>Verification</th><td>{_e(r.rca.verification)}</td></tr>
<tr><th>Confidence</th><td>{r.rca.confidence:.2f}</td></tr>
</tbody></table>
<h2>Evidence</h2><table><thead><tr><th>Source</th><th>Reference</th><th>Detail</th></tr></thead>
<tbody>{ev}</tbody></table>"""
    return f"""<!doctype html><html lang=en><head><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1">
<title>{_e(r.run_id)}</title><style>{CSS}</style></head><body>
<h1>{_e(r.scenario_title)}</h1>
<p class=muted>Run <code>{_e(r.run_id)}</code> · mode {_e(r.mode)} · {_e(r.started_at)} ·
{r.usage.duration_s:g}s · ${r.usage.cost_usd:.2f} · {r.usage.tool_calls} tool calls</p>
<p>{verdict}</p>
{f"<p class=fail>{_e(r.error)}</p>" if r.error else ""}
<h2>Incident</h2><p>{_e(r.incident)}</p>
<h2>Reproduction</h2><table><thead><tr><th>Request</th><th>Status</th><th>Correlation id</th><th></th><th>Response</th></tr></thead><tbody>{triggers}</tbody></table>
{rca}
<h2>Score</h2><table><tbody>{rows}</tbody></table>
<h2>Fix (diff)</h2><pre>{_e(r.fix_diff) or "(no changes)"}</pre>
<h2>Hidden acceptance tests</h2><pre>{_e(r.acceptance_output)}</pre>
<h2>Smoke suite</h2><pre>{_e(r.smoke_output)}</pre>
{_regression_html(r)}
</body></html>"""


def write_run_report(report: RunReport, run_dir: Path) -> None:
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "report.json").write_text(report.model_dump_json(indent=2))
    (run_dir / "report.html").write_text(render_run_html(report))


def scoreboard(reports: list[RunReport]) -> dict[str, Any]:
    graded = [r for r in reports if r.score]
    return {
        "runs": len(reports),
        "passed": sum(1 for r in graded if r.score and r.score.passed),
        "mean_score": round(sum(r.score.total for r in graded if r.score) / len(graded), 1)
        if graded
        else 0.0,
        "total_cost_usd": round(sum(r.usage.cost_usd for r in reports), 2),
        "rows": [
            {
                "run_id": r.run_id,
                "scenario": r.scenario_id,
                "pack": r.pack,
                "mode": r.mode,
                "status": r.status,
                "score": r.score.total if r.score else None,
                "passed": r.score.passed if r.score else False,
                "category": r.rca.category if r.rca else None,
                "acceptance": r.acceptance_passed,
                "smoke": r.smoke_passed,
                "regression_test_valid": r.regression.valid if r.regression else None,
                "cost_usd": r.usage.cost_usd,
                "duration_s": r.usage.duration_s,
                "tool_calls": r.usage.tool_calls,
            }
            for r in reports
        ],
    }


# path -> (mtime_ns, parsed report). The dashboard polls /api/runs every few seconds.
_cache: dict[Path, tuple[int, RunReport]] = {}


def load_reports(runs_dir: Path) -> list[RunReport]:
    """All readable run reports, newest first. Unreadable files are skipped (a run may be
    mid-write); parsed reports are cached by file mtime."""
    out = []
    for path in sorted(runs_dir.glob("*/report.json")):
        try:
            mtime = path.stat().st_mtime_ns
            cached = _cache.get(path)
            if cached is None or cached[0] != mtime:
                cached = (mtime, RunReport.model_validate(json.loads(path.read_text())))
                _cache[path] = cached
            out.append(cached[1])
        except (ValueError, OSError):
            continue
    out.sort(key=lambda r: r.started_at, reverse=True)
    return out
