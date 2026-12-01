// Human wording for the harness's internal names. The evaluator, the modes and the agent
// roles all have short machine names; this is the one place that explains them.
import type { Mode } from './types'

export interface Label {
  label: string
  help: string
}

/** Score criteria, keyed by `ScoreItem.name` (see core/evaluator.py). */
export const SCORE_LABELS: Record<string, Label> = {
  rca_submitted: {
    label: 'Handed in a root-cause report',
    help: 'The agents submitted a structured answer at all: cause, component, evidence and a fix summary.',
  },
  category: {
    label: 'Named the right kind of bug',
    help: 'The root-cause category matches the answer key. Categories come from a fixed list the pack defines, so this is an exact comparison, not an opinion.',
  },
  component: {
    label: 'Blamed the right component',
    help: 'The report points at the component that actually holds the bug (the app under test, not the backend that changed).',
  },
  traceability: {
    label: "Tied it to the customer's ticket",
    help: 'The report cites the correlation id from the incident, or a trace that carries it. It shows the agents worked from the real evidence.',
  },
  evidence_coverage: {
    label: 'Showed the evidence',
    help: 'The report mentions the key facts of this scenario, for example the field that was renamed or the unit that changed.',
  },
  fix_verified_hidden_tests: {
    label: 'Fix passes the hidden tests',
    help: 'Tests the agents never saw exercise the broken flow against the patched code, with the upstream change still on. This is the main proof that the fix is right.',
  },
  no_regressions: {
    label: 'Nothing else broke',
    help: "The app's existing smoke tests still pass on the patched code.",
  },
}

export function scoreLabel(name: string): Label {
  return SCORE_LABELS[name] ?? { label: name.replaceAll('_', ' '), help: '' }
}

/** Who answers the incident. */
export const MODE_LABELS: Record<Mode, Label> = {
  live: {
    label: 'Claude agents',
    help: 'A lead agent hands the work to a debugger, a fixer and a tester, then writes the report. Spends API credits, about $1 to $2 per run.',
  },
  pipeline: {
    label: 'Agents, fixed order',
    help: 'Same debugger, fixer and tester, but plain code decides who goes next and reruns the tests itself. No lead agent. Spends API credits.',
  },
  solo: {
    label: 'One agent',
    help: 'A single agent does the whole job: finds the cause, fixes it, tests it, writes the report. Baseline for the team designs. Spends API credits.',
  },
  scripted: {
    label: 'Known-good fix',
    help: 'Applies the reference patch, no AI involved. Proves that the harness and its hidden tests work. Free.',
  },
  noop: {
    label: 'Do nothing',
    help: 'Baseline. Changes nothing, so the grader must fail it. Free.',
  },
}

export type Role = 'harness' | 'commander' | 'fixer' | 'debugger' | 'verifier'

/** Agents are named per pack (sap-debugger, airline-debugger ...); the role is the suffix. */
export function roleOf(agent: string): Role {
  if (agent.endsWith('-commander')) return 'commander'
  if (agent.endsWith('-fixer')) return 'fixer'
  if (agent.endsWith('-debugger')) return 'debugger'
  if (agent.endsWith('-verifier')) return 'verifier'
  return 'harness'
}

const ROLE_HELP: Record<Role, string> = {
  harness: 'The harness itself: breaks the environment, reproduces the symptom, grades the result.',
  commander: 'Lead agent. Reads the ticket, delegates to the specialists, writes the root-cause report.',
  fixer: 'Edits the app under test. May only write inside the app folder of the run sandbox.',
  debugger: 'Diagnoses. Read-only access to logs, traces and backend data. Cannot edit code.',
  verifier: 'Writes a regression test for the incident and runs the test suites. May only run pytest.',
}

export function agentHelp(agent: string): string {
  if (agent === 'oracle') return 'Not an agent: the reference fix, applied by the harness.'
  if (agent === 'baseline') return 'Not an agent: the do-nothing baseline.'
  return ROLE_HELP[roleOf(agent)]
}

export function agentTitle(agent: string): string {
  const titles: Record<Role, string> = {
    harness: 'Harness',
    commander: 'Incident commander',
    fixer: 'Code fixer',
    debugger: 'Debugger',
    verifier: 'Test verifier',
  }
  if (agent === 'oracle') return 'Reference fix'
  if (agent === 'baseline') return 'Do-nothing baseline'
  return titles[roleOf(agent)]
}

/** Run status, for runs that have no score (see RunStatus in core/models.py). */
export const STATUS_LABELS: Record<string, Label> = {
  running: { label: 'running', help: 'In progress. Events stream in as they happen.' },
  starting: { label: 'starting', help: 'The run was requested and is being set up.' },
  failed: { label: 'error', help: 'The run crashed before it could be graded. Open it to see the error.' },
  invalid: {
    label: 'not reproduced',
    help: 'The symptom did not appear after the upstream change was switched on, so the run was not graded.',
  },
  completed: { label: 'done', help: 'Graded.' },
}

export function statusLabel(status: string): Label {
  return STATUS_LABELS[status] ?? { label: status, help: '' }
}

export const SCORE_HELP =
  'Out of 100. PASS needs the right root-cause category and both test suites green. The do-nothing baseline scores 5: only the "nothing else broke" points.'

/** What to expect while a run of this mode is in progress. */
export const MODE_EXPECT: Record<Mode, string> = {
  live: 'Claude agents are working: expect 3 to 5 minutes. Events stream in below as each tool call happens.',
  pipeline: 'Agents are working in a fixed order: expect 3 to 5 minutes. Events stream in below.',
  solo: 'One agent is working the incident: expect 2 to 5 minutes. Events stream in below.',
  scripted: 'The known-good fix is being applied and graded: about 10 seconds.',
  noop: 'Nothing is being fixed, only reproduced and graded: about 10 seconds. The grade must be a FAIL.',
}
