import { api } from '../api'
import type { RunReport } from '../types'

function TestResult({ value }: { value: boolean | null }) {
  if (value === null) return <dd className="muted">not run</dd>
  return <dd className={value ? 'ok' : 'bad'}>{value ? 'passed' : 'failed'}</dd>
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
          <div>
            <dt>Hidden acceptance</dt>
            <TestResult value={report.acceptance_passed} />
          </div>
          <div>
            <dt>Smoke (no regressions)</dt>
            <TestResult value={report.smoke_passed} />
          </div>
          <div>
            <dt>Cost</dt>
            <dd>${usage.cost_usd.toFixed(2)}</dd>
          </div>
          <div>
            <dt>Duration</dt>
            <dd>{usage.duration_s}s</dd>
          </div>
          <div>
            <dt>Tool calls</dt>
            <dd>{usage.tool_calls}</dd>
          </div>
        </dl>
        {report.error && <p className="bad">{report.error}</p>}
        {score && (
          <table className="table">
            <tbody>
              {score.items.map((item) => (
                <tr key={item.name}>
                  <td>{item.name.replaceAll('_', ' ')}</td>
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
            <h3>Root-cause analysis</h3>
            <span className="pill">{rca.category}</span>
            <span className="pill">{rca.component}</span>
            <span className="muted">confidence {Math.round(rca.confidence * 100)}%</span>
          </header>
          <p className="lead">{rca.summary}</p>
          <dl className="rca">
            <dt>Root cause</dt>
            <dd>{rca.root_cause}</dd>
            <dt>Trigger</dt>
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

      <section className="card">
        <header className="card-head">
          <h3>Fix (diff vs. shipped code)</h3>
        </header>
        <pre className="diff">
          {report.fix_diff
            ? report.fix_diff.split('\n').map((line, i) => (
                <span key={i} className={line.startsWith('+') ? 'add' : line.startsWith('-') ? 'del' : ''}>
                  {line + '\n'}
                </span>
              ))
            : '(no changes)'}
        </pre>
      </section>
    </>
  )
}
