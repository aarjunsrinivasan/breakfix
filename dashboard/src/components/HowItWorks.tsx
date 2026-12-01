import { PHASES, type Phase } from '../story'

interface Props {
  /** One row of five short steps (above a run) instead of the full explainer. */
  compact?: boolean
  /** Compact only: the phase a run or replay is in right now. */
  current?: Phase | null
  /** Shown as a button in the full version; opens the best recorded run. */
  onWatch?: () => void
  watchLabel?: string
}

/** The five things breakfix does, in order. The same five phases structure every run page. */
export function HowItWorks({ compact = false, current = null, onWatch, watchLabel }: Props) {
  if (compact) {
    return (
      <ol className="steps compact" aria-label="How a run works">
        {PHASES.map((p) => (
          <li
            key={p.id}
            className={`phase-${p.id}${p.id === current ? ' current' : ''}`}
            title={p.blurb}
            aria-current={p.id === current ? 'step' : undefined}
          >
            <span className="num">{p.step}</span> {p.title}
            {p.id === current && <span className="now">now</span>}
          </li>
        ))}
      </ol>
    )
  }
  return (
    <section className="card explainer">
      <header className="card-head">
        <h3>What this is</h3>
      </header>
      <p className="lead">
        breakfix is a test range for AI agents that debug and fix a running web app. It breaks a realistic system on
        purpose, hands the incident to a team of Claude agents, and grades the fix with tests the agents never see.
      </p>
      <ol className="steps">
        {PHASES.map((p) => (
          <li key={p.id} className={`phase-${p.id}`}>
            <span className="num">{p.step}</span>
            <div>
              <strong>{p.title}</strong>
              <p className="muted small">{p.blurb}</p>
            </div>
          </li>
        ))}
      </ol>
      <p className="muted small">
        Why it is hard: the root cause sits in a different system from the symptom, the tools are least-privilege, and
        the grading tests are hidden. A do-nothing baseline scores 5/100.
      </p>
      {onWatch && (
        <button className="primary" onClick={onWatch}>
          {watchLabel ?? 'Watch a recorded run'}
        </button>
      )}
    </section>
  )
}
