import { agentHelp, agentTitle, roleOf } from '../labels'
import { agentsIn, countKind, deniedCalls, groupByPhase, prettyBody, type PhaseGroup } from '../story'
import type { AgentEvent, RunReport } from '../types'

interface Props {
  events: AgentEvent[]
  report: RunReport | null
}

function str(v: unknown): string {
  return v === undefined || v === null ? '' : String(v)
}

function n(count: number, noun: string): string {
  return `${count} ${noun}${count === 1 ? '' : 's'}`
}

function clip(text: string, n = 320): string {
  return text.length > n ? text.slice(0, n - 1) + '…' : text
}

function Status({ g }: { g: PhaseGroup }) {
  if (g.events.length === 0) return <span className="pill muted">waiting</span>
  if (!g.done) return <span className="pill live">in progress</span>
  return <span className="pill">done</span>
}

function Agents({ g }: { g: PhaseGroup }) {
  const agents = agentsIn(g)
  if (agents.length === 0) return null
  return (
    <span className="agents">
      {agents.map((a) => (
        <span key={a} className={`chip lane-${roleOf(a)}`} title={agentHelp(a)}>
          {agentTitle(a)} <code>{a}</code>
        </span>
      ))}
    </span>
  )
}

/** What happened in each phase, in a few lines, from the events alone. */
function Facts({ g, report }: { g: PhaseGroup; report: RunReport | null }) {
  const ev = g.events
  switch (g.id) {
    case 'break': {
      const faults = ev.find((e) => e.kind === 'faults_injected')
      const started = ev.find((e) => e.kind === 'run_started')
      return (
        <ul className="facts">
          {started && (
            <li>
              Environment reset, run started for <code>{str(started.scenario)}</code>.
            </li>
          )}
          {faults && (
            <li>
              {n(Number(faults.count), 'upstream change')} switched on in the backend through an admin endpoint the
              agents cannot reach.
            </li>
          )}
        </ul>
      )
    }
    case 'reproduce': {
      const triggers = ev.filter((e) => e.kind === 'trigger')
      const incident = ev.find((e) => e.kind === 'incident_opened')
      return (
        <ul className="facts">
          {triggers.map((t, i) => (
            <li key={i}>
              <code>
                {str(t.method)} {str(t.path)}
              </code>{' '}
              → <strong className={t.symptom ? 'bad' : ''}>{str(t.status)}</strong>
              {t.symptom ? ' (the symptom)' : ''} · ref <code>{str(t.correlation_id)}</code>
              {!!t.symptom && !!str(t.response) && <pre className="body">{clip(prettyBody(str(t.response)))}</pre>}
            </li>
          ))}
          {incident && (
            <li>
              Ticket opened, worded like a user complaint:
              <blockquote>{str(incident.user_report)}</blockquote>
            </li>
          )}
        </ul>
      )
    }
    case 'diagnose': {
      const delegations = ev.filter((e) => e.kind === 'a2a_delegate')
      const results = ev.filter((e) => e.kind === 'a2a_result')
      const tools = countKind(g, 'tool_call')
      const denied = deniedCalls(g)
      const noop = ev.find((e) => e.kind === 'noop')
      return (
        <ul className="facts">
          {noop && <li>Nothing happened on purpose: this is the do-nothing baseline.</li>}
          {tools > 0 && (
            <li>
              {n(tools, 'tool call')}{denied ? `, ${denied} blocked by the least-privilege policy` : ''}.
            </li>
          )}
          {delegations.map((d, i) => (
            <li key={i}>
              Commander asked <code>{str(d.to)}</code>: <span className="muted">{clip(str(d.request))}</span>
            </li>
          ))}
          {results.map((r, i) => (
            <li key={i}>
              <code>{str(r.agent)}</code> answered ({str(r.state)}): <span className="muted">{clip(str(r.text))}</span>
            </li>
          ))}
        </ul>
      )
    }
    case 'fix': {
      const sub = ev.filter((e) => e.kind === 'subagent_invoked')
      const scripted = ev.find((e) => e.kind === 'scripted_fix_applied')
      const verify = ev.filter((e) => e.kind === 'a2a_result' && roleOf(str(e.agent)) === 'verifier')
      const rca = ev.find((e) => e.kind === 'rca_submitted')
      const tools = countKind(g, 'tool_call')
      return (
        <ul className="facts">
          {scripted && <li>The reference patch was applied by the harness (no AI). This checks the benchmark itself.</li>}
          {sub.map((s, i) => (
            <li key={i}>
              Commander handed the code change to <code>{str(s.subagent)}</code>:{' '}
              <span className="muted">{clip(str(s.description))}</span>
            </li>
          ))}
          {tools > 0 && <li>{n(tools, 'tool call')} while fixing and verifying.</li>}
          {verify.map((v, i) => (
            <li key={i}>
              Verifier reported ({str(v.state)}): <span className="muted">{clip(str(v.text))}</span>
            </li>
          ))}
          {report?.rca?.files_changed?.length ? (
            <li>
              Files changed:{' '}
              {report.rca.files_changed.map((f) => (
                <code key={f}>{f} </code>
              ))}
            </li>
          ) : null}
          {rca && (
            <li>
              Root-cause report submitted:{' '}
              <span className="muted">{clip(str((rca.rca as { summary?: string } | undefined)?.summary))}</span>
            </li>
          )}
        </ul>
      )
    }
    case 'grade': {
      const graded = ev.find((e) => e.kind === 'graded')
      if (!graded) return <p className="muted small">Not graded yet.</p>
      return (
        <ul className="facts">
          <li>
            Hidden tests: <strong className={graded.acceptance ? 'ok' : 'bad'}>{graded.acceptance ? 'passed' : 'failed'}</strong>
            {' · '}Nothing else broke: <strong className={graded.smoke ? 'ok' : 'bad'}>{graded.smoke ? 'yes' : 'no'}</strong>
            {' · '}Score <strong>{str(graded.score)}/100</strong>{' '}
            <span className={`pill ${graded.passed ? 'ok' : 'bad'}`}>{graded.passed ? 'PASS' : 'FAIL'}</span>
          </li>
          <li className="muted">A run passes only when the category is right and both test suites pass.</li>
        </ul>
      )
    }
  }
}

/** The run as a five-step story. The raw event log is a separate, collapsed view. */
export function StoryView({ events, report }: Props) {
  const groups = groupByPhase(events)
  const t0 = events[0]?.ts ?? 0
  return (
    <section className="story">
      {groups.map((g) => (
        <details key={g.id} className={`card phase phase-${g.id}`} open={g.events.length > 0}>
          <summary>
            <span className="num">{g.step}</span>
            <strong>{g.title}</strong>
            <span className="muted small blurb">{g.blurb}</span>
            <Status g={g} />
            {g.startTs !== null && <span className="t muted">+{(g.startTs - t0).toFixed(0)}s</span>}
          </summary>
          <Agents g={g} />
          <Facts g={g} report={report} />
        </details>
      ))}
    </section>
  )
}
