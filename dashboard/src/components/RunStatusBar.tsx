import { useEffect, useState } from 'react'
import { REPLAY_SPEEDS, type ReplayControls } from '../hooks'
import { MODE_EXPECT, MODE_LABELS } from '../labels'
import { PHASES, type Phase } from '../story'
import type { Mode, RunReport } from '../types'

interface Props {
  runId: string
  title: string
  mode: Mode | null
  report: RunReport | null
  /** Live: the report is in. Demo: the replay has reached the end. */
  finished: boolean
  current: Phase | null
  toolCalls: number
  /** Seconds since the first event (live) or of the original run (replay). */
  elapsedSeconds: number
  replay: ReplayControls | null
}

function clock(seconds: number): string {
  const s = Math.max(0, Math.round(seconds))
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`
}

/** Wall-clock "now", refreshed every second while active, so a live bar keeps moving. */
function useNow(active: boolean): number {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    if (!active) return
    const id = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(id)
  }, [active])
  return now
}

/** One line at the top of a run: what is happening now, how far along, what to expect. */
export function RunStatusBar({ runId, title, mode, report, finished, current, toolCalls, elapsedSeconds, replay }: Props) {
  const [startedAt] = useState(() => Date.now())
  const now = useNow(!finished && !replay)
  const liveSeconds = Math.max(elapsedSeconds, (now - startedAt) / 1000)
  const phase = PHASES.find((p) => p.id === current)
  const modeLabel = mode ? MODE_LABELS[mode].label : ''

  if (finished && report) {
    const score = report.score
    return (
      <div className={`status-bar ${score?.passed ? 'ok' : 'bad'}`}>
        <span className={`pill ${score?.passed ? 'ok' : 'bad'}`}>
          {score ? `${score.passed ? 'PASS' : 'FAIL'} · ${score.total}/${score.max_total}` : report.status}
        </span>
        <strong>{title}</strong>
        <span className="muted">
          {modeLabel} · {report.usage.tool_calls} tool calls · {clock(report.usage.duration_s)}
          {report.usage.cost_usd > 0 && ` · $${report.usage.cost_usd.toFixed(2)}`}
        </span>
        {replay && (
          <span className="muted small">Recorded run, replayed. Scroll down for the story, the fix and the score.</span>
        )}
        {report.error && <span className="bad small">{report.error}</span>}
      </div>
    )
  }

  if (replay) {
    const pct = replay.total ? Math.round((replay.index / replay.total) * 100) : 0
    return (
      <div className="status-bar replay">
        <span className="pill live">Replaying</span>
        <strong>{title}</strong>
        <span className="muted">
          recorded run · {modeLabel} · {clock(replay.elapsedSeconds)} of {clock(replay.runSeconds)} at {replay.speed}x
          {phase && (
            <>
              {' '}
              · now: <b>{phase.title}</b>
            </>
          )}
        </span>
        <span className="controls">
          <button className="ghost" onClick={replay.paused ? replay.resume : replay.pause}>
            {replay.paused ? 'Resume' : 'Pause'}
          </button>
          <button className="ghost" onClick={replay.skipToEnd}>
            Skip to result
          </button>
          <span className="speeds">
            {REPLAY_SPEEDS.map((s) => (
              <button key={s} className={`ghost${s === replay.speed ? ' on' : ''}`} onClick={() => replay.setSpeed(s)}>
                {s}x
              </button>
            ))}
          </span>
        </span>
        <div className="progress" role="progressbar" aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100}>
          <div style={{ width: `${pct}%` }} />
        </div>
      </div>
    )
  }

  return (
    <div className="status-bar running">
      <span className="pill live pulse">Running</span>
      <strong>{title}</strong>
      <span className="muted">
        {modeLabel} · {clock(liveSeconds)} elapsed · {toolCalls} tool calls
        {phase && (
          <>
            {' '}
            · now: <b>{phase.title}</b>
          </>
        )}
      </span>
      <code className="muted small">{runId}</code>
      <span className="muted small expect">{mode ? MODE_EXPECT[mode] : 'Setting up the run…'}</span>
    </div>
  )
}
