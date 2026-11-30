import { useMemo, useState } from 'react'
import type { AgentEvent } from '../types'

const AGENT_CLASS: Record<string, string> = {
  harness: 'lane-harness',
  'incident-commander': 'lane-commander',
  'code-fixer': 'lane-fixer',
  'sap-debugger': 'lane-debugger',
  'test-verifier': 'lane-verifier',
  oracle: 'lane-harness',
  baseline: 'lane-harness',
}

const HIDDEN = new Set(['cli_stderr'])

type Badge = 'allow' | 'deny' | 'ok' | 'bad'

function str(v: unknown): string {
  return v === undefined || v === null ? '' : String(v)
}

function toolName(v: unknown): string {
  return str(v).split('mcp__').join('').split('__').join(' · ')
}

function describe(e: AgentEvent): { label: string; text: string; badge?: Badge } {
  switch (e.kind) {
    case 'run_started':
      return { label: 'run started', text: `${str(e.scenario)} · mode ${str(e.mode)}` }
    case 'faults_injected':
      return { label: 'environment', text: `${str(e.count)} environmental change(s) injected` }
    case 'trigger':
      return {
        label: 'reproduce',
        text: `${str(e.method)} ${str(e.path)} → ${str(e.status)}  (${str(e.correlation_id)})`,
        badge: e.symptom ? 'bad' : undefined,
      }
    case 'incident_opened':
      return { label: 'incident', text: str(e.user_report) }
    case 'agent_started':
      return { label: 'agent started', text: `model ${str(e.model)}` }
    case 'assistant_text':
      return { label: 'thinks', text: str(e.text) }
    case 'tool_call':
      return {
        label: toolName(e.tool),
        text: e.decision === 'deny' ? `${str(e.reason)} — ${str(e.input)}` : str(e.input),
        badge: e.decision === 'deny' ? 'deny' : 'allow',
      }
    case 'tool_result':
      return { label: `↳ ${toolName(e.tool)}`, text: str(e.output) }
    case 'tool_error':
      return { label: 'tool error', text: str(e.error), badge: 'bad' }
    case 'a2a_task_received':
      return { label: 'A2A task', text: `task ${str(e.task_id)}` }
    case 'a2a_delegate':
      return { label: `A2A → ${str(e.to)}`, text: str(e.request) }
    case 'a2a_update':
      return { label: 'A2A status', text: str(e.text) }
    case 'a2a_result':
      return { label: 'A2A result', text: `${str(e.state)} · ${str(e.text)}`, badge: 'ok' }
    case 'subagent_invoked':
      return { label: `sub-agent → ${str(e.subagent)}`, text: str(e.description) }
    case 'agent_finished':
      return {
        label: 'agent finished',
        text: `${str(e.turns)} turns · ${str(e.tool_calls)} tools (${str(e.denied_calls)} denied) · $${Number(e.cost_usd ?? 0).toFixed(2)} · ${str(e.duration_s)}s`,
      }
    case 'rca_submitted':
      return { label: 'RCA submitted', text: str((e.rca as { summary?: string } | undefined)?.summary), badge: 'ok' }
    case 'graded':
      return {
        label: 'graded',
        text: `hidden acceptance ${e.acceptance ? 'passed' : 'failed'} · smoke ${e.smoke ? 'passed' : 'failed'} · score ${str(e.score)}`,
        badge: e.passed ? 'ok' : 'bad',
      }
    case 'run_finished':
      return { label: 'run finished', text: `status ${str(e.status)}` }
    default:
      return { label: e.kind, text: JSON.stringify(e).slice(0, 200) }
  }
}

export function Timeline({ events }: { events: AgentEvent[] }) {
  const [showResults, setShowResults] = useState(false)
  const t0 = events[0]?.ts ?? 0
  const visible = useMemo(
    () => events.filter((e) => !HIDDEN.has(e.kind) && (showResults || e.kind !== 'tool_result')),
    [events, showResults],
  )
  const tools = events.filter((e) => e.kind === 'tool_call')
  const denied = tools.filter((e) => e.decision === 'deny').length

  return (
    <section className="card">
      <header className="card-head">
        <h3>Agent timeline</h3>
        <span className="muted">
          {tools.length} tool calls · {denied} blocked by policy
        </span>
        <label className="toggle">
          <input type="checkbox" checked={showResults} onChange={(e) => setShowResults(e.target.checked)} />
          show tool results
        </label>
      </header>
      <ol className="timeline">
        {visible.map((e, i) => {
          const d = describe(e)
          return (
            <li key={i} className={AGENT_CLASS[e.agent] ?? 'lane-harness'}>
              <span className="t">+{(e.ts - t0).toFixed(1)}s</span>
              <span className="agent">{e.agent}</span>
              <span className="label">
                {d.label}
                {d.badge && <span className={`badge ${d.badge}`}>{d.badge}</span>}
              </span>
              <span className="text">{d.text}</span>
            </li>
          )
        })}
        {visible.length === 0 && <li className="empty">Waiting for events…</li>}
      </ol>
    </section>
  )
}
