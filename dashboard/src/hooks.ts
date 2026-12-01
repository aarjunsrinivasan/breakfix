import { useCallback, useEffect, useRef, useState } from 'react'
import { DEMO, api } from './api'
import type { AgentEvent } from './types'

// Demo replay: real gaps between events, compressed so a 5-minute run plays in ~1 minute.
const REPLAY_MAX_GAP_MS = 600
export const REPLAY_SPEEDS = [5, 20] as const

export interface ReplayControls {
  /** Events shown so far, out of the recording. */
  index: number
  total: number
  /** Seconds of the original run shown so far, and its full length. */
  elapsedSeconds: number
  runSeconds: number
  paused: boolean
  speed: number
  pause: () => void
  resume: () => void
  skipToEnd: () => void
  setSpeed: (speed: number) => void
}

export interface RunEvents {
  events: AgentEvent[]
  done: boolean
  error: string | null
  /** Only in the recorded demo. */
  replay: ReplayControls | null
}

/** Live: subscribe to the run's server-sent events. Demo: replay the recorded events. */
export function useRunEvents(runId: string | null): RunEvents {
  const live = useStream(DEMO ? null : runId)
  const replay = useReplay(DEMO ? runId : null)
  return DEMO ? replay : live
}

type Set<T> = (value: T | ((prev: T) => T)) => void

function useStream(runId: string | null): RunEvents {
  const [events, setEvents] = useState<AgentEvent[]>([])
  const [done, setDone] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    setEvents([])
    setDone(false)
    setError(null)
    if (!runId) return
    return stream(runId, setEvents, setDone, setError)
  }, [runId])

  return { events, done, error, replay: null }
}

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

/** Plays a recording back with the original gaps between events, compressed. */
function useReplay(runId: string | null): RunEvents {
  const [all, setAll] = useState<AgentEvent[]>([])
  const [index, setIndex] = useState(0)
  const [paused, setPaused] = useState(false)
  const [speed, setSpeed] = useState<number>(REPLAY_SPEEDS[0])
  const [error, setError] = useState<string | null>(null)
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined)

  useEffect(() => {
    setAll([])
    setIndex(0)
    setPaused(false)
    setError(null)
    if (!runId) return
    let cancelled = false
    api
      .recordedEvents(runId)
      .then((events) => !cancelled && setAll(events))
      .catch((e: unknown) => !cancelled && setError(String(e)))
    return () => {
      cancelled = true
    }
  }, [runId])

  // Schedule the next event. Re-runs whenever the position, pause state or speed changes.
  useEffect(() => {
    clearTimeout(timer.current)
    if (paused || index >= all.length) return
    const prev = index > 0 ? all[index - 1].ts : all[index].ts
    const gap = (all[index].ts - prev) * 1000
    timer.current = setTimeout(
      () => setIndex((i) => i + 1),
      Math.min(REPLAY_MAX_GAP_MS, Math.max(0, gap / speed)),
    )
    return () => clearTimeout(timer.current)
  }, [all, index, paused, speed])

  const pause = useCallback(() => setPaused(true), [])
  const resume = useCallback(() => setPaused(false), [])
  const skipToEnd = useCallback(() => setIndex(all.length), [all.length])

  const events = all.slice(0, index)
  const t0 = all[0]?.ts ?? 0
  const replay: ReplayControls = {
    index,
    total: all.length,
    elapsedSeconds: index > 0 ? all[index - 1].ts - t0 : 0,
    runSeconds: all.length ? all[all.length - 1].ts - t0 : 0,
    paused,
    speed,
    pause,
    resume,
    skipToEnd,
    setSpeed,
  }
  return { events, done: all.length > 0 && index >= all.length, error, replay }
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
