import { useEffect, useState } from 'react'
import { DEMO, api } from './api'
import type { AgentEvent } from './types'

// Demo replay: real gaps between events, compressed so a 5-minute run plays in ~1 minute.
const REPLAY_MAX_GAP_MS = 600
const REPLAY_SPEED = 5

export interface RunEvents {
  events: AgentEvent[]
  done: boolean
  error: string | null
}

/** Live: subscribe to the run's server-sent events. Demo: replay the recorded events. */
export function useRunEvents(runId: string | null): RunEvents {
  const [events, setEvents] = useState<AgentEvent[]>([])
  const [done, setDone] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    setEvents([])
    setDone(false)
    setError(null)
    if (!runId) return
    return DEMO ? replay(runId, setEvents, setDone, setError) : stream(runId, setEvents, setDone, setError)
  }, [runId])

  return { events, done, error }
}

type Set<T> = (value: T | ((prev: T) => T)) => void

function stream(
  runId: string,
  setEvents: Set<AgentEvent[]>,
  setDone: Set<boolean>,
  setError: Set<string | null>,
): () => void {
  const source = new EventSource(api.eventsUrl(runId))
  source.addEventListener('agent_event', (msg) => {
    try {
      const event = JSON.parse((msg as MessageEvent).data) as AgentEvent
      setEvents((prev) => [...prev, event])
    } catch {
      // a malformed event must not break the timeline
    }
  })
  source.addEventListener('done', () => {
    setDone(true)
    source.close()
  })
  source.onerror = () => {
    // EventSource retries on its own; stop when the run does not exist or the API is gone.
    if (source.readyState === EventSource.CLOSED) setError('Event stream closed.')
    else setError('Event stream interrupted, retrying…')
  }
  source.onopen = () => setError(null)
  return () => source.close()
}

function replay(
  runId: string,
  setEvents: Set<AgentEvent[]>,
  setDone: Set<boolean>,
  setError: Set<string | null>,
): () => void {
  let timer: ReturnType<typeof setTimeout> | undefined
  let cancelled = false
  api
    .recordedEvents(runId)
    .then((all) => {
      let i = 0
      const next = () => {
        if (cancelled) return
        if (i >= all.length) {
          setDone(true)
          return
        }
        const event = all[i++]
        setEvents((prev) => [...prev, event])
        const gap = i < all.length ? (all[i].ts - event.ts) * 1000 : 0
        timer = setTimeout(next, Math.min(REPLAY_MAX_GAP_MS, Math.max(0, gap / REPLAY_SPEED)))
      }
      next()
    })
    .catch((e: unknown) => setError(String(e)))
  return () => {
    cancelled = true
    clearTimeout(timer)
  }
}

export interface Polled<T> {
  value: T | null
  error: string | null
}

/** Re-run `load` every `ms` milliseconds (and once immediately). Keeps the last good value. */
export function usePoll<T>(load: () => Promise<T>, ms: number, key = ''): Polled<T> {
  const [state, setState] = useState<Polled<T>>({ value: null, error: null })
  useEffect(() => {
    let alive = true
    const tick = () =>
      load()
        .then((value) => alive && setState({ value, error: null }))
        .catch((e: unknown) => alive && setState((s) => ({ value: s.value, error: String(e) })))
    tick()
    const id = setInterval(tick, ms)
    return () => {
      alive = false
      clearInterval(id)
    }
    // `load` is intentionally excluded: callers pass stable API functions + a key.
  }, [ms, key]) // eslint-disable-line react-hooks/exhaustive-deps
  return state
}
