import { api } from '../api'
import { scoreLabel } from '../labels'
import type { RunReport } from '../types'

function TestResult({ value }: { value: boolean | null }) {
  if (value === null) return <dd className="muted">not run</dd>
  return <dd className={value ? 'ok' : 'bad'}>{value ? 'passed' : 'failed'}</dd>
}

function AgentTest({ check }: { check: RunReport['regression'] }) {
  if (!check) return <dd className="muted">not checked</dd>
  if (!check.present) return <dd className="muted">none written</dd>
  const valid = check.fails_on_baseline && check.passes_on_patched
  const why = !check.fails_on_baseline ? 'passes on the broken code' : 'fails on the fix'
  return <dd className={valid ? 'ok' : 'bad'}>{valid ? 'valid' : `invalid: ${why}`}</dd>
}

function Verdict({ report }: { report: RunReport }) {
  if (!report.score) return <span className="pill bad">{report.status}</span>
  return (
    <span className={`pill ${report.score.passed ? 'ok' : 'bad'}`}>
      {report.score.passed ? 'PASS' : 'FAIL'} · {report.score.total}/{report.score.max_total}
    </span>
  )
}

export function RunReportView({ report }: { report: RunReport }) {
  const { rca, score, usage } = report
  const reportUrl = api.reportUrl(report.run_id)
  return (
    <>
      <section className="card">
        <header className="card-head">
          <h3>Result</h3>
          <Verdict report={report} />
          {reportUrl && (
            <a className="link" href={reportUrl} target="_blank" rel="noreferrer">
              full report ↗
            </a>
          )}
        </header>
        <dl className="stats">
          <div title={scoreLabel('fix_verified_hidden_tests').help}>
            <dt className="help">Hidden tests</dt>
            <TestResult value={report.acceptance_passed} />
          </div>
          <div title={scoreLabel('no_regressions').help}>
            <dt className="help">Nothing else broke</dt>
            <TestResult value={report.smoke_passed} />
          </div>
          <div title="breakfix re-runs the test the agents wrote. A valid test fails on the original code and passes on the fix. Shown, not scored.">
            <dt className="help">Agents' own test</dt>
            <AgentTest check={report.regression} />
          </div>
          <div>
            <dt>Cost</dt>
            <dd>${usage.cost_usd.toFixed(2)}</dd>
          </div>
          <div>
            <dt>Duration</dt>
            <dd>{usage.duration_s}s</dd>
          </div>
          <div title="Every tool call an agent made: file reads, searches, backend queries, test runs.">
            <dt className="help">Tool calls</dt>
            <dd>{usage.tool_calls}</dd>
          </div>
        </dl>
        {report.error && <p className="bad">{report.error}</p>}
        {score && (
          <table className="table">
            <tbody>
              {score.items.map((item) => (
                <tr key={item.name} title={scoreLabel(item.name).help}>
                  <td className="help">{scoreLabel(item.name).label}</td>
                  <td className="num">
                    {item.points}/{item.max_points}
                  </td>
                  <td className="muted">{item.detail}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>

      {rca && (
        <section className="card">
          <header className="card-head">
            <h3>Root cause, as the agents reported it</h3>
            <span className="pill" title="Category from the pack's fixed list">
              {rca.category.replaceAll('_', ' ')}
            </span>
            <span className="pill" title="Component the agents blame">
              {rca.component}
            </span>
            <span className="muted">confidence {Math.round(rca.confidence * 100)}%</span>
          </header>
          <p className="lead">{rca.summary}</p>
          <dl className="rca">
            <dt>Root cause</dt>
            <dd>{rca.root_cause}</dd>
            <dt>What changed</dt>
            <dd>{rca.trigger}</dd>
            <dt>Fix</dt>
            <dd>{rca.fix_summary}</dd>
            <dt>Verification</dt>
            <dd>{rca.verification}</dd>
          </dl>
          <table className="table">
            <thead>
              <tr>
                <th>Evidence</th>
                <th>Reference</th>
                <th>Detail</th>
              </tr>
            </thead>
            <tbody>
              {rca.evidence.map((e, i) => (
                <tr key={i}>
                  <td>{e.source}</td>
                  <td>
                    <code>{e.reference}</code>
                  </td>
                  <td>{e.detail}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      )}

    </>
  )
}
