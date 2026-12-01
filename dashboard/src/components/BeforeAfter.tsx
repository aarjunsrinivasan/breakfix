import { lastLine, prettyBody } from '../story'
import type { RunReport, ScenarioSummary } from '../types'

interface Props {
  report: RunReport
  scenario?: ScenarioSummary
}

function Diff({ diff }: { diff: string }) {
  if (!diff) return <pre className="diff">(no changes)</pre>
  return (
    <pre className="diff">
      {diff.split('\n').map((line, i) => (
        <span key={i} className={line.startsWith('+') ? 'add' : line.startsWith('-') ? 'del' : ''}>
          {line + '\n'}
        </span>
      ))}
    </pre>
  )
}

/** The symptom on the shipped code next to the proof after the fix, with the patch below. */
export function BeforeAfter({ report, scenario }: Props) {
  const symptom = report.triggers.find((t) => t.symptom) ?? report.triggers[0]
  const after = report.acceptance_passed
  return (
    <section className="card">
      <header className="card-head">
        <h3>Before and after</h3>
        <span className="muted small">what the customer got on the shipped code, and the proof the fix is right</span>
      </header>
      <div className="before-after">
        <div className="pane">
          <h4>
            Before <span className="muted small">shipped code, upstream change on</span>
          </h4>
          {symptom ? (
            <>
              <p>
                <code>
                  {symptom.method} {symptom.path}
                </code>{' '}
                → <strong className="bad">HTTP {symptom.status}</strong>
                {symptom.expected_status !== null && symptom.expected_status !== symptom.status && (
                  <span className="muted small"> (expected {symptom.expected_status})</span>
                )}
              </p>
              {symptom.response ? (
                <pre className="body">{prettyBody(symptom.response)}</pre>
              ) : (
                <p className="muted small">
                  {scenario?.customer_impact ?? 'Response body not recorded for this run.'}
                </p>
              )}
            </>
          ) : (
            <p className="muted small">No reproduction recorded.</p>
          )}
        </div>
        <div className="pane">
          <h4>
            After <span className="muted small">patched code, upstream change still on</span>
          </h4>
          <p>
            Hidden tests that exercise this flow:{' '}
            {after === null ? (
              <span className="muted">not run</span>
            ) : (
              <strong className={after ? 'ok' : 'bad'}>{after ? 'passed' : 'failed'}</strong>
            )}
            {report.acceptance_output && <code className="muted small"> {lastLine(report.acceptance_output)}</code>}
          </p>
          <p>
            Existing smoke tests:{' '}
            {report.smoke_passed === null ? (
              <span className="muted">not run</span>
            ) : (
              <strong className={report.smoke_passed ? 'ok' : 'bad'}>
                {report.smoke_passed ? 'still green' : 'broken'}
              </strong>
            )}
          </p>
          <p className="muted small">
            The harness does not replay the request above after the fix. The hidden tests are the proof: they call the
            same flow against the patched app and compare the result with the known-good outcome.
          </p>
        </div>
      </div>
      <h4 className="diff-head">
        The fix <span className="muted small">diff against the shipped code</span>
      </h4>
      <Diff diff={report.fix_diff} />
    </section>
  )
}
