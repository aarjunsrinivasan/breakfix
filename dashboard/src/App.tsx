import { useEffect, useState } from 'react'
import { ApiError, DEMO, api } from './api'
import { RunReportView } from './components/RunReportView'
import { Timeline } from './components/Timeline'
import { usePoll, useRunEvents } from './hooks'
import type { Mode, RunReport } from './types'

const MODE_HELP: Record<Mode, string> = {
  live: 'Claude agents (Agent SDK + MCP + A2A) diagnose, fix and verify. Uses API credits.',
  scripted: 'Applies the reference fix: validates the harness and the pack itself. Free.',
  noop: 'Does nothing: the graders must fail it. Free.',
}

export default function App() {
  const [mode, setMode] = useState<Mode>('scripted')
  const [selected, setSelected] = useState<string | null>(null)
  const [report, setReport] = useState<RunReport | null>(null)
  const [error, setError] = useState<string | null>(null)

  const config = usePoll(api.config, 60000).value
  const { value: services } = usePoll(api.services, 5000)
  const { value: scenarios } = usePoll(api.scenarios, 60000)
  const { value: board, error: boardError } = usePoll(api.runs, DEMO ? 600000 : 3000)
  const { events, done, error: streamError } = useRunEvents(selected)
  const active = board?.active ?? null
  const modes = config?.modes ?? []

  // Demo: open the most recent recorded run so the page is not empty.
  useEffect(() => {
    if (DEMO && !selected && board?.rows.length) setSelected(board.rows[0].run_id)
  }, [board, selected])

  useEffect(() => {
    setReport(null)
    if (!selected) return
    let cancelled = false
    api
      .run(selected)
      .then((r) => {
        if (!cancelled && 'scenario_id' in r) setReport(r)
      })
      .catch((e: unknown) => !cancelled && setError(e instanceof ApiError ? e.message : String(e)))
    return () => {
      cancelled = true
    }
  }, [selected, done])

  async function start(scenarioId: string) {
    setError(null)
    try {
      const { run_id } = await api.startRun(scenarioId, mode)
      setSelected(run_id)
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e))
    }
  }

  return (
    <div className="layout">
      <header className="top">
        <div>
          <h1>breakfix</h1>
          <p className="muted">
            Break an environment, let AI agents fix it, grade them with hidden tests · pack{' '}
            <code>{config?.pack ?? '…'}</code>
          </p>
        </div>
        {!DEMO && (
          <ul className="health">
            {(config?.services ?? []).map((name) => (
              <li key={name} className={services?.[name] ? 'up' : 'down'} title={services?.[name] ? 'healthy' : 'down'}>
                {name}
              </li>
            ))}
          </ul>
        )}
        {DEMO && (
          <p className="banner">
            Recorded runs, replayed in your browser. To run scenarios yourself, start breakfix locally (see the README).
          </p>
        )}
        {!DEMO && boardError && !board && (
          <p className="banner bad">Cannot reach the harness API ({boardError}). Is `breakfix up` running?</p>
        )}
      </header>

      <aside className="side">
        <section className="card">
          <header className="card-head">
            <h3>Scenarios</h3>
          </header>
          {modes.length > 0 && (
            <>
              <div className="modes" role="radiogroup" aria-label="Responder">
                {modes.map((m) => (
                  <button
                    key={m}
                    className={m === mode ? 'on' : ''}
                    onClick={() => setMode(m)}
                    role="radio"
                    aria-checked={m === mode}
                  >
                    {m}
                  </button>
                ))}
              </div>
              <p className="muted small">{MODE_HELP[mode]}</p>
            </>
          )}
          <ul className="scenarios">
            {scenarios?.map((s) => (
              <li key={s.id}>
                <div>
                  <span className={`sev sev-${s.severity}`}>{s.severity}</span>
                  <strong>{s.title}</strong>
                  <div className="muted small">{s.id}</div>
                </div>
                {!DEMO && (
                  <button disabled={!!active} onClick={() => start(s.id)}>
                    Run
                  </button>
                )}
              </li>
            ))}
          </ul>
          {error && <p className="bad small">{error}</p>}
          {active && <p className="muted small">Running {active}…</p>}
        </section>

        <section className="card">
          <header className="card-head">
            <h3>Scoreboard</h3>
            {board && (
              <span className="muted">
                {board.passed}/{board.runs} passed · mean {board.mean_score} · ${board.total_cost_usd}
              </span>
            )}
          </header>
          <table className="table compact">
            <tbody>
              {board?.rows.slice(0, 25).map((r) => (
                <tr key={r.run_id} className={r.run_id === selected ? 'sel' : ''} onClick={() => setSelected(r.run_id)}>
                  <td>{r.scenario}</td>
                  <td className="muted">{r.mode}</td>
                  <td className={`num ${r.passed ? 'ok' : 'bad'}`}>{r.score ?? r.status}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      </aside>

      <main className="main">
        {!selected && (
          <section className="card empty-state">
            <h3>Pick a scenario and run it</h3>
            <p className="muted">
              The harness injects a realistic environment change, reproduces the user-visible symptom through the app,
              then hands the incident to the agents. Agents never see the hidden acceptance tests used for grading.
            </p>
          </section>
        )}
        {selected && (
          <>
            <section className="card">
              <header className="card-head">
                <h3>{report?.scenario_title ?? selected}</h3>
                <code className="muted">{selected}</code>
              </header>
              {report?.incident && <blockquote>{report.incident}</blockquote>}
            </section>
            {report && report.status !== 'running' && <RunReportView report={report} />}
            {streamError && <p className="bad small">{streamError}</p>}
            <Timeline events={events} />
          </>
        )}
      </main>
    </div>
  )
}
