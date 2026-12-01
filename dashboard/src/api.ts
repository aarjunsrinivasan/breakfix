import type { AgentEvent, ApiConfig, Mode, RunReport, ScenarioSummary, Scoreboard } from './types'

/** Static replay of recorded runs (GitHub Pages build) instead of the live harness API. */
export const DEMO = import.meta.env.VITE_DEMO === '1'
const API_BASE = import.meta.env.VITE_API_BASE ?? '/api' // dev: proxied by vite.config.ts
const DEMO_BASE = `${import.meta.env.BASE_URL}data`

/** Error carrying the HTTP status and FastAPI's `detail` message. */
export class ApiError extends Error {
  status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, init)
  const body = await res.json().catch(() => null)
  if (!res.ok) {
    const detail = body?.detail
    throw new ApiError(res.status, typeof detail === 'string' ? detail : res.statusText)
  }
  return body as T
}

/** Parse JSON lines, skipping blank or malformed ones. */
export function parseJsonl(text: string): AgentEvent[] {
  const out: AgentEvent[] = []
  for (const line of text.split('\n')) {
    if (!line.trim()) continue
    try {
      out.push(JSON.parse(line) as AgentEvent)
    } catch {
      // ignore a truncated line
    }
  }
  return out
}

const live = {
  config: () => request<ApiConfig>(`${API_BASE}/config`),
  services: () => request<Record<string, boolean>>(`${API_BASE}/services`),
  scenarios: () => request<ScenarioSummary[]>(`${API_BASE}/scenarios`),
  runs: () => request<Scoreboard>(`${API_BASE}/runs`),
  run: (id: string) => request<RunReport | { run_id: string; status: 'running' }>(`${API_BASE}/runs/${id}`),
  startRun: (scenario_id: string, mode: Mode) =>
    request<{ run_id: string }>(`${API_BASE}/runs`, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ scenario_id, mode }),
    }),
  eventsUrl: (id: string) => `${API_BASE}/runs/${id}/events`,
  reportUrl: (id: string): string | null => `${API_BASE}/runs/${id}/report.html`,
  recordedEvents: async (_id: string): Promise<AgentEvent[]> => [],
}

const demo: typeof live = {
  // Recorded runs may come from several packs; the scenario list carries each one's pack.
  config: async () => ({ pack: '', modes: [], services: [] }),
  services: async () => ({}),
  scenarios: () => request<ScenarioSummary[]>(`${DEMO_BASE}/scenarios.json`),
  runs: () => request<Scoreboard>(`${DEMO_BASE}/index.json`),
  run: (id) => request<RunReport>(`${DEMO_BASE}/runs/${id}/report.json`),
  startRun: async () => {
    throw new ApiError(405, 'This is a recorded demo. Run breakfix locally to start new runs.')
  },
  eventsUrl: () => '',
  reportUrl: () => null,
  recordedEvents: async (id) => {
    const res = await fetch(`${DEMO_BASE}/runs/${id}/events.jsonl`)
    if (!res.ok) throw new ApiError(res.status, 'recording not found')
    return parseJsonl(await res.text())
  },
}

export const api = DEMO ? demo : live
