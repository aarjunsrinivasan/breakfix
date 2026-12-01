// Mirrors src/breakfix/core/models.py (RunReport, RCA, Score) and the event stream.
// tests/unit/test_dashboard_types.py fails if RunReport drifts from the Python model.

export type Mode = 'live' | 'pipeline' | 'solo' | 'scripted' | 'noop'

/** GET /api/config */
export interface ApiConfig {
  pack: string
  modes: Mode[]
  services: string[]
}

export interface ScenarioSummary {
  id: string
  title: string
  severity: string
  /** Plain language: what changed outside the app (never the root cause). */
  upstream_change: string
  /** Plain language: what the customer or user sees. */
  customer_impact: string
  /** Present in the demo's scenarios.json; absent from the live API (one pack at a time). */
  pack?: string
}

export interface Evidence {
  source: string
  reference: string
  detail: string
}

export interface RCA {
  summary: string
  category: string
  component: string
  root_cause: string
  trigger: string
  evidence: Evidence[]
  fix_summary: string
  files_changed: string[]
  verification: string
  confidence: number
  follow_ups: string[]
}

export interface ScoreItem {
  name: string
  points: number
  max_points: number
  detail: string
}

export interface Score {
  total: number
  max_total: number
  passed: boolean
  items: ScoreItem[]
}

export interface TriggerOutcome {
  method: string
  path: string
  status: number
  expected_status: number | null
  correlation_id: string
  symptom: boolean
  /** Truncated response body on the shipped code; empty for older recordings. */
  response: string
}

export interface RegressionCheck {
  present: boolean
  fails_on_baseline: boolean
  passes_on_patched: boolean
  baseline_output: string
  patched_output: string
}

export interface RunReport {
  run_id: string
  scenario_id: string
  scenario_title: string
  mode: string
  started_at: string
  pack: string
  finished_at: string | null
  status: 'running' | 'completed' | 'failed' | 'invalid'
  incident: string
  symptom_correlation_id: string | null
  triggers: TriggerOutcome[]
  rca: RCA | null
  fix_diff: string
  acceptance_passed: boolean | null
  acceptance_output: string
  smoke_passed: boolean | null
  smoke_output: string
  // Missing in reports recorded before breakfix checked the agents' own test.
  regression?: RegressionCheck | null
  score: Score | null
  usage: { cost_usd: number; turns: number; tool_calls: number; duration_s: number }
  error: string | null
}

export interface ScoreboardRow {
  run_id: string
  scenario: string
  pack: string
  mode: string
  status: string
  score: number | null
  passed: boolean
  category: string | null
  acceptance: boolean | null
  smoke: boolean | null
  cost_usd: number
  duration_s: number
  tool_calls: number
}

export interface Scoreboard {
  runs: number
  passed: number
  mean_score: number
  total_cost_usd: number
  rows: ScoreboardRow[]
  active: string | null
}

/** One line of var/runs/<id>/events.jsonl (see agents/events.py). */
export interface AgentEvent {
  ts: number
  run_id: string
  kind: string
  agent: string
  [key: string]: unknown
}
