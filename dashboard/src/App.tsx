import { useEffect, useState } from 'react'
import { ApiError, DEMO, api } from './api'
import { BeforeAfter } from './components/BeforeAfter'
import { HowItWorks } from './components/HowItWorks'
import { RunReportView } from './components/RunReportView'
import { RunStatusBar } from './components/RunStatusBar'
import { ScenarioList, packTitle } from './components/ScenarioList'
import { StoryView } from './components/StoryView'
import { Timeline } from './components/Timeline'
import { TryYourOwn } from './components/TryYourOwn'
import { usePoll, useRunEvents } from './hooks'
import { MODE_LABELS, SCORE_HELP, statusLabel } from './labels'
import { groupByPhase, type Phase } from './story'
import type { AgentEvent, Mode, RunReport, Scoreboard, ScoreboardRow } from './types'

const MODE_RANK: Record<string, number> = { live: 0, pipeline: 1, solo: 2, scripted: 3, noop: 4 }
const RUN_SUFFIX = /-\d{8}-\d{6}-[0-9a-f]{4}$/

/** The run to open first in the demo: a passing live run, airline first, else the newest. */
function bestRun(board: Scoreboard): string | null {
  const rows = board.rows
  const live = rows.filter((r) => r.mode === 'live' && r.passed)
  return (live.find((r) => r.pack === 'tau_airline') ?? live[0] ?? rows[0])?.run_id ?? null
}

/** The most telling recorded run for a scenario: live before scripted before do-nothing. */
function recordedRunFor(board: Scoreboard | null, scenarioId: string): string | null {
  const rows = (board?.rows ?? []).filter((r) => r.scenario === scenarioId && r.status === 'completed')
  rows.sort((a, b) => (MODE_RANK[a.mode] ?? 9) - (MODE_RANK[b.mode] ?? 9) || Number(b.passed) - Number(a.passed))
  return rows[0]?.run_id ?? null
}

/** The phase a run is in: the first one started but not finished. */
function currentPhase(events: AgentEvent[], finished: boolean): Phase | null {
  if (finished || events.length === 0) return null
  const groups = groupByPhase(events)
  const started = groups.filter((g) => g.events.length > 0)
  return (started.find((g) => !g.done) ?? started[started.length - 1])?.id ?? null
}

/** Lets snake_case ids wrap after underscores so narrow tables don't overflow. */
function breakable(id: string) {
  const parts = id.split('_')
  return parts.flatMap((part, i) => (i < parts.length - 1 ? [part + '_', <wbr key={i} />] : [part]))
}

function ScoreCell({ row }: { row: ScoreboardRow }) {
  if (row.score !== null && row.status === 'completed') {
    return (
      <span className={`pill ${row.passed ? 'ok' : 'bad'}`} title={row.passed ? 'Passed' : 'Failed'}>
        {row.score} · {row.passed ? 'PASS' : 'FAIL'}
      </span>
    )
  }
  const s = statusLabel(row.status)
  const live = row.status === 'running' || row.status === 'starting'
  return (
    <span className={`pill ${live ? 'live pulse' : 'muted'}`} title={s.help}>
      {s.label}
    </span>
  )
}

export default function App() {
  const [mode, setMode] = useState<Mode>(DEMO ? 'live' : 'scripted')
  const [selected, setSelected] = useState<string | null>(null)
  const [report, setReport] = useState<RunReport | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [showLog, setShowLog] = useState(false)
  // Scenario whose run was requested but not yet reported as active by the API.
  const [starting, setStarting] = useState<string | null>(null)

  const config = usePoll(api.config, 60000).value
  const { value: services } = usePoll(api.services, 5000)
  const { value: scenarios } = usePoll(api.scenarios, 60000)
  const { value: board, error: boardError } = usePoll(api.runs, DEMO ? 600000 : 2000)
  const { events, done, error: streamError, replay } = useRunEvents(selected)
  const active = board?.active ?? null
  const modes = config?.modes ?? []
  const multiPack = new Set(board?.rows.map((r) => r.pack).filter(Boolean)).size > 1
  const busy = !!active || !!starting

  // Demo: open the best recorded run once, so the page is not empty. "All runs" then
  // shows the overview without being reselected.
  const [autoOpened, setAutoOpened] = useState(false)
  useEffect(() => {
    if (DEMO && !autoOpened && !selected && board?.rows.length) {
      setAutoOpened(true)
      setSelected(bestRun(board))
    }
  }, [board, selected, autoOpened])

  // "Starting" ends when the API reports the run as active (the poll catches up) or the run
  // is already over; until then it keeps the Run buttons disabled.
  useEffect(() => {
    if (starting && (active || done)) setStarting(null)
  }, [starting, active, done])

  // A "run in progress" error is stale once nothing is running.
  useEffect(() => {
    if (error && !active && !starting && /in progress/.test(error)) setError(null)
  }, [error, active, starting])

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
    setStarting(scenarioId)
    setShowLog(false)
    try {
      const { run_id } = await api.startRun(scenarioId, mode)
      setSelected(run_id)
    } catch (e) {
      setStarting(null)
      setError(e instanceof ApiError ? e.message : String(e))
    }
  }

  const scenarioId = report?.scenario_id ?? selected?.replace(RUN_SUFFIX, '')
  const scenario = scenarios?.find((s) => s.id === scenarioId)
  // In the demo the report exists from the start; the run counts as finished once the replay ends.
  const finished = !!report && report.status !== 'running' && (!replay || done)
  const phase = currentPhase(events, finished)
  const t0 = events[0]?.ts ?? 0
  const elapsed = events.length ? events[events.length - 1].ts - t0 : 0
  const runMode = (report?.mode ?? (selected && !DEMO ? mode : null)) as Mode | null

  // The in-progress run as the first row (its report only exists once it has finished).
  const rows: ScoreboardRow[] = [...(board?.rows ?? [])]
  const inProgress = active ?? (starting ? `${starting} (starting)` : null)
  if (inProgress && !rows.some((r) => r.run_id === inProgress)) {
    rows.unshift({
      run_id: inProgress,
      scenario: starting ?? inProgress.replace(RUN_SUFFIX, ''),
      pack: config?.pack ?? '',
      mode,
      status: active ? 'running' : 'starting',
      score: null,
      passed: false,
      category: null,
      acceptance: null,
      smoke: null,
      cost_usd: 0,
      duration_s: 0,
      tool_calls: 0,
    })
  }

  return (
    <div className="layout">
      <header className="top">
        <div>
          <h1>breakfix</h1>
          <p className="muted">
            Break a running app on purpose, let AI agents find and fix the bug, grade them with tests they never see.
            {config?.pack && (
              <>
                {' '}
                · {packTitle(config.pack)} (<code>{config.pack}</code>)
              </>
            )}
          </p>
        </div>
        {!DEMO && (
          <ul className="health" title="Services started by `breakfix up`">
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
        <ScenarioList
          scenarios={scenarios ?? []}
          modes={modes}
          mode={mode}
          onMode={setMode}
          demo={DEMO}
          busy={busy}
          starting={starting}
          onRun={start}
          recordedRun={DEMO ? (id) => recordedRunFor(board, id) : undefined}
          onWatch={DEMO ? setSelected : undefined}
        />
        {error && (
          <p className="banner bad dismiss">
            <span>{error}</span>
            <button className="ghost" onClick={() => setError(null)}>
              dismiss
            </button>
          </p>
        )}

        <section className="card">
          <header className="card-head">
            <h3>{DEMO ? 'Recorded runs' : 'Past runs'}</h3>
            {board && (
              <span className="muted small">
                {board.passed}/{board.runs} passed · mean score {board.mean_score}
                {board.total_cost_usd > 0 && ` · $${board.total_cost_usd} spent`}
              </span>
            )}
          </header>
          <table className="table compact">
            <thead>
              <tr>
                <th>Scenario</th>
                {multiPack && <th>Pack</th>}
                <th>Who</th>
                <th className="num help" title={SCORE_HELP}>
                  Score
                </th>
              </tr>
            </thead>
            <tbody>
              {rows.slice(0, 30).map((r) => (
                <tr
                  key={r.run_id}
                  className={r.run_id === selected ? 'sel' : ''}
                  onClick={() => r.status !== 'starting' && setSelected(r.run_id)}
                >
                  <td className="wrap">{breakable(r.scenario)}</td>
                  {multiPack && <td className="muted small wrap">{breakable(r.pack)}</td>}
                  <td className="muted" title={MODE_LABELS[r.mode as Mode]?.help}>
                    {MODE_LABELS[r.mode as Mode]?.label ?? r.mode}
                  </td>
                  <td className="num">
                    <ScoreCell row={r} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="table-note">
            Score out of 100. A run passes only when the root-cause category is right and both test suites pass.
            Click a row to open it.
          </p>
        </section>

        <TryYourOwn pack={config?.pack ?? ''} />
      </aside>

      <main className="main">
        {!selected && (
          <HowItWorks
            onWatch={board?.rows.length ? () => setSelected(bestRun(board)) : undefined}
            watchLabel={DEMO ? 'Watch a recorded run' : 'Open the latest run'}
          />
        )}
        {selected && (
          <>
            <HowItWorks compact current={phase} />
            <RunStatusBar
              runId={selected}
              title={report?.scenario_title ?? scenario?.title ?? selected}
              mode={runMode}
              report={report}
              finished={finished}
              current={phase}
              toolCalls={events.filter((e) => e.kind === 'tool_call').length}
              elapsedSeconds={elapsed}
              replay={replay}
            />
            <section className="card">
              <header className="card-head">
                <h3>{report?.scenario_title ?? scenario?.title ?? selected}</h3>
                {report?.pack && <span className="pill muted">{packTitle(report.pack)}</span>}
                <code className="muted small">{selected}</code>
                <button className="ghost" onClick={() => setSelected(null)} title="Back to the overview">
                  ← all runs
                </button>
              </header>
              {scenario?.upstream_change && (
                <p className="small">
                  <span className="muted">What changed upstream: </span>
                  {scenario.upstream_change}
                </p>
              )}
              {scenario?.customer_impact && (
                <p className="small">
                  <span className="muted">What the customer sees: </span>
                  {scenario.customer_impact}
                </p>
              )}
              {report?.incident && (
                <>
                  <p className="muted small">The ticket the agents received:</p>
                  <blockquote>{report.incident}</blockquote>
                </>
              )}
            </section>
            <StoryView events={events} report={report} />
            {finished && report && (
              <>
                <BeforeAfter report={report} scenario={scenario} />
                <RunReportView report={report} />
              </>
            )}
            {streamError && <p className="bad small">{streamError}</p>}
            <label className="toggle log-toggle">
              <input type="checkbox" checked={showLog} onChange={(e) => setShowLog(e.target.checked)} />
              Show the raw event log ({events.length} events)
            </label>
            {showLog && <Timeline events={events} />}
          </>
        )}
      </main>
    </div>
  )
}
