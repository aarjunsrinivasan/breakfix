// Turns the flat event log of a run into the five-step story the dashboard tells:
// Break -> Reproduce -> Diagnose -> Fix -> Grade. Pure functions, no React.
import type { AgentEvent } from './types'

export type Phase = 'break' | 'reproduce' | 'diagnose' | 'fix' | 'grade'

export interface PhaseInfo {
  id: Phase
  step: number
  title: string
  /** One sentence for the "How it works" strip and the phase card header. */
  blurb: string
}

export const PHASES: PhaseInfo[] = [
  {
    id: 'break',
    step: 1,
    title: 'Break',
    blurb: 'The harness switches on a realistic change in the backend the app depends on. The app has a latent bug that this change exposes.',
  },
  {
    id: 'reproduce',
    step: 2,
    title: 'Reproduce',
    blurb: 'It drives the app the way a user would, records the failure with a correlation id, and opens an incident ticket.',
  },
  {
    id: 'diagnose',
    step: 3,
    title: 'Diagnose',
    blurb: 'An incident commander agent reads the ticket and delegates to a debugger with read-only access to logs, traces and backend data.',
  },
  {
    id: 'fix',
    step: 4,
    title: 'Fix',
    blurb: 'A code-fixer patches the app inside a sandbox; a test-verifier writes a regression test and runs the suites. The commander submits a root-cause report.',
  },
  {
    id: 'grade',
    step: 5,
    title: 'Grade',
    blurb: 'The harness scores the report against an answer key and runs hidden tests the agents never saw. No AI judge.',
  },
]

export interface PhaseGroup extends PhaseInfo {
  events: AgentEvent[]
  startTs: number | null
  /** A later phase has started, or the run is over. */
  done: boolean
}

function str(v: unknown): string {
  return v === undefined || v === null ? '' : String(v)
}

function phaseOf(e: AgentEvent, fixStarted: boolean): Phase {
  switch (e.kind) {
    case 'run_started':
    case 'faults_injected':
      return 'break'
    case 'trigger':
    case 'incident_opened':
      return 'reproduce'
    case 'graded':
    case 'run_finished':
      return 'grade'
    case 'scripted_fix_applied':
      return 'fix'
    case 'noop':
      return 'diagnose'
    default:
      return fixStarted ? 'fix' : 'diagnose'
  }
}

/** The first event that shows code is being changed (or a reference fix applied). */
export function startsFix(e: AgentEvent): boolean {
  if (e.kind === 'scripted_fix_applied') return true
  if (e.agent === 'code-fixer' || e.agent === 'oracle') return true
  if (e.kind === 'subagent_invoked' && str(e.subagent).includes('fixer')) return true
  if (e.kind === 'a2a_delegate' && str(e.to).endsWith('-verifier')) return true
  return false
}

export function groupByPhase(events: AgentEvent[]): PhaseGroup[] {
  const groups: PhaseGroup[] = PHASES.map((p) => ({ ...p, events: [], startTs: null, done: false }))
  const byId = Object.fromEntries(groups.map((g) => [g.id, g])) as Record<Phase, PhaseGroup>
  let fixStarted = false
  let finished = false
  for (const e of events) {
    if (!fixStarted && startsFix(e)) fixStarted = true
    const g = byId[phaseOf(e, fixStarted)]
    g.events.push(e)
    if (g.startTs === null) g.startTs = e.ts
    if (e.kind === 'run_finished') finished = true
  }
  groups.forEach((g, i) => {
    g.done = finished || groups.slice(i + 1).some((later) => later.events.length > 0)
  })
  return groups
}

/** Distinct agents that acted in a phase, in order of first appearance (harness excluded). */
export function agentsIn(group: PhaseGroup): string[] {
  const seen: string[] = []
  for (const e of group.events) {
    if (e.agent && e.agent !== 'harness' && !seen.includes(e.agent)) seen.push(e.agent)
  }
  return seen
}

export function countKind(group: PhaseGroup, kind: string): number {
  return group.events.filter((e) => e.kind === kind).length
}

export function deniedCalls(group: PhaseGroup): number {
  return group.events.filter((e) => e.kind === 'tool_call' && e.decision === 'deny').length
}

/** Pretty-print a JSON response body when it is one; otherwise return it as is. */
export function prettyBody(text: string): string {
  if (!text) return ''
  try {
    return JSON.stringify(JSON.parse(text), null, 2)
  } catch {
    return text
  }
}

/** The last non-empty line of pytest output, e.g. "2 passed in 0.50s". */
export function lastLine(text: string): string {
  const lines = text.split('\n').map((l) => l.trim()).filter(Boolean)
  return lines.length ? lines[lines.length - 1].replace(/^=+\s*|\s*=+$/g, '') : ''
}
