import { MODE_LABELS } from '../labels'
import type { Mode, ScenarioSummary } from '../types'

interface Props {
  scenarios: ScenarioSummary[]
  modes: Mode[]
  mode: Mode
  onMode: (m: Mode) => void
  demo: boolean
  busy: boolean
  /** The scenario a Run click is being set up for (buttons show "Starting…"). */
  starting: string | null
  onRun: (scenarioId: string) => void
  /** Demo: recorded run to open for a scenario, if any. */
  recordedRun?: (scenarioId: string) => string | null
  onWatch?: (runId: string) => void
}

/** Scenarios as cards: what changed upstream and what the customer sees, in plain words. */
export function ScenarioList({ scenarios, modes, mode, onMode, demo, busy, starting, onRun, recordedRun, onWatch }: Props) {
  const packs = Array.from(new Set(scenarios.map((s) => s.pack).filter(Boolean))) as string[]
  const groups = packs.length > 1 ? packs.map((p) => [p, scenarios.filter((s) => s.pack === p)] as const) : [['', scenarios] as const]
  return (
    <section className="card">
      <header className="card-head">
        <h3>Incidents</h3>
        <span className="muted small">{scenarios.length} scenarios</span>
      </header>
      <p className="muted small">
        Each scenario is one realistic change outside the app that exposes a bug inside it.{' '}
        {demo ? 'Pick one to watch its recorded run.' : 'Pick who responds, then run one. Runs go one at a time.'}
      </p>
      {modes.length > 0 && (
        <>
          <div className="modes" role="radiogroup" aria-label="Who responds">
            {modes.map((m) => (
              <button key={m} className={m === mode ? 'on' : ''} onClick={() => onMode(m)} role="radio" aria-checked={m === mode}>
                {MODE_LABELS[m].label}
              </button>
            ))}
          </div>
          <p className="muted small">{MODE_LABELS[mode].help}</p>
        </>
      )}
      {groups.map(([pack, list]) => (
        <div key={pack}>
          {pack && <h4 className="pack-head">{packTitle(pack)}</h4>}
          <ul className="scenarios">
            {list.map((s) => (
              <li key={s.id} className="scenario">
                <div className="scenario-head">
                  <span className={`sev sev-${s.severity}`} title="Severity, P1 is the most urgent">
                    {s.severity}
                  </span>
                  <strong>{s.title}</strong>
                  {!demo && (
                    <button
                      disabled={busy}
                      onClick={() => onRun(s.id)}
                      title={busy ? 'A run is in progress; runs go one at a time' : `Run ${s.id}`}
                    >
                      {starting === s.id ? 'Starting…' : 'Run'}
                    </button>
                  )}
                  {demo && recordedRun && onWatch && recordedRun(s.id) && (
                    <button onClick={() => onWatch(recordedRun(s.id)!)} title="Replay the recorded run">
                      Watch
                    </button>
                  )}
                </div>
                {s.upstream_change && (
                  <p className="small">
                    <span className="muted">What changed upstream: </span>
                    {s.upstream_change}
                  </p>
                )}
                {s.customer_impact && (
                  <p className="small">
                    <span className="muted">What the customer sees: </span>
                    {s.customer_impact}
                  </p>
                )}
                <code className="muted small">{s.id}</code>
              </li>
            ))}
          </ul>
        </div>
      ))}
    </section>
  )
}

export function packTitle(pack: string): string {
  const names: Record<string, string> = {
    tau_airline: 'Airline customer service (τ²-bench domain)',
    sap_p2p: 'SAP procurement portal',
    toy: 'Toy calculator',
  }
  return names[pack] ?? pack
}
