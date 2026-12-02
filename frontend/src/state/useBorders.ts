import { useEffect, useMemo, useRef, useState } from 'react'
import { buildBorders, type Borders } from '../lib/borders'
import { reservedKinds } from '../lib/reserved'
import type { HexSet } from './useHexes'
import type { Plan } from './useRuns'

interface Built {
  plan: Plan
  borders: Borders
}

/**
 * District outlines per state, built in slices so the page keeps responding. A build takes 170 to 420 ms, so
 * while a plan is changing live a new one is never started over one in progress: the newest plan waits, and when
 * the build in progress ends the newest is built (frames in between are skipped, never queued). A build for
 * another run is aborted. Outlines are only drawn for the run they were built for; during a live run they can be a
 * few frames behind the colours.
 */
export function useBorders(sets: readonly HexSet[], plans: Record<string, Plan | undefined>): Record<string, Borders> {
  const [built, setBuilt] = useState<Record<string, Built>>({})
  const inflight = useRef(new Map<string, { controller: AbortController; runId: number }>())
  const wanted = useRef(new Map<string, { plan: Plan; set: HexSet }>())
  const latest = useRef(built)
  latest.current = built
  const key = sets.map((s) => `${s.state}:${plans[s.state]?.runId ?? '-'}:${plans[s.state]?.frame ?? 0}`).join('|')

  useEffect(() => {
    const pump = (state: string) => {
      const job = wanted.current.get(state)
      if (!job || inflight.current.has(state)) return
      if (latest.current[state]?.plan === job.plan) return
      const controller = new AbortController()
      inflight.current.set(state, { controller, runId: job.plan.runId })
      buildBorders(job.set.ids, job.plan.assignment, job.plan.seats, { signal: controller.signal }).then((borders) => {
        if (inflight.current.get(state)?.controller === controller) inflight.current.delete(state)
        if (borders && !controller.signal.aborted) {
          borders.reserved = reservedKinds(job.plan.seats, job.plan.metrics.reserved)
          latest.current = { ...latest.current, [state]: { plan: job.plan, borders } }
          setBuilt(latest.current)
        }
        if (!controller.signal.aborted) pump(state)
      })
    }
    for (const set of sets) {
      const plan = plans[set.state]
      const running = inflight.current.get(set.state)
      if (!plan || set.ids.length !== plan.assignment.length) {
        wanted.current.delete(set.state)
        running?.controller.abort()
        inflight.current.delete(set.state)
        continue
      }
      if (running && running.runId !== plan.runId) {
        running.controller.abort()
        inflight.current.delete(set.state)
      }
      wanted.current.set(set.state, { plan, set })
      pump(set.state)
    }
    // `key` stands for the plans' identities; the objects themselves change on every render
  }, [key])

  useEffect(() => {
    const running = inflight.current
    return () => running.forEach((j) => j.controller.abort())
  }, [])

  return useMemo(() => {
    const out: Record<string, Borders> = {}
    for (const set of sets) {
      const entry = built[set.state]
      if (entry && entry.plan.runId === plans[set.state]?.runId) out[set.state] = entry.borders
    }
    return out
  }, [built, sets, plans])
}
