import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  createRun,
  type InitialPlan,
  type PlanLevel,
  fetchAssignment,
  fetchRun,
  isAbort,
  type PlanMetrics,
  type ReservationShares,
  type RunStatus,
  type RunView,
} from '../api/client'

/** A finished plan. It belongs to exactly one scenario id. */
export interface Plan {
  runId: number
  scenarioId: number
  seats: number
  /** Null for a real plan. */
  tolerance: number | null
  /** The stored real plan this started from, if any. */
  baseline: { planId: number; level: PlanLevel } | null
  assignment: Uint16Array
  metrics: PlanMetrics
  /** Changes whenever the assignment does, so a plan that is updated live is repainted. */
  frame?: number
  /** Set on a plan made by an optimisation run: share of each district's starting hexes it still holds. */
  keptArea?: (number | null)[]
  /** Plans with seats added: the count before, and for each added district the one it was split from. */
  baseSeats?: number
  parents?: number[]
}

export interface RunEntry {
  scenarioId: number
  runId?: number
  /** What the run starts from, for the wording of its status. */
  initial: 'random' | 'baseline'
  status: 'starting' | RunStatus | 'error'
  startedAt: number
  /** Why the run failed, from the server, or why a request failed. */
  error?: string
  plan?: Plan
}

const POLL_MIN_MS = 700
const POLL_MAX_MS = 2500

const sleep = (ms: number, signal: AbortSignal) =>
  new Promise<void>((resolve) => {
    const timer = setTimeout(resolve, ms)
    signal.addEventListener('abort', () => (clearTimeout(timer), resolve()), { once: true })
  })

/**
 * One run per state. Starting a run POSTs it and polls GET /runs/{id} until it is done or failed. A plan is
 * dropped as soon as the state's scenario id differs from the one it was made for.
 */
export function useRuns(scenarioIds: Record<string, number | undefined>) {
  const [entries, setEntries] = useState<Record<string, RunEntry>>({})
  const controllers = useRef(new Map<string, AbortController>())
  const idsRef = useRef(scenarioIds)
  idsRef.current = scenarioIds

  const patch = useCallback((state: string, scenarioId: number, change: Partial<RunEntry>) => {
    setEntries((prev) => {
      const old = prev[state]
      if (!old || old.scenarioId !== scenarioId) return prev
      return { ...prev, [state]: { ...old, ...change } }
    })
  }, [])

  const start = useCallback(
    async (
      state: string,
      scenarioId: number,
      seats: number,
      tolerance: number,
      seed: number,
      initial: InitialPlan,
      reservation: ReservationShares,
    ) => {
      controllers.current.get(state)?.abort()
      const controller = new AbortController()
      controllers.current.set(state, controller)
      const { signal } = controller
      setEntries((prev) => ({ ...prev, [state]: { scenarioId, initial: initial.kind, status: 'starting', startedAt: Date.now() } }))
      try {
        let run: RunView = await createRun(scenarioId, seats, tolerance, seed, initial, reservation, signal)
        patch(state, scenarioId, { runId: run.id, status: run.status })
        let wait = POLL_MIN_MS
        while (run.status === 'queued' || run.status === 'running') {
          await sleep(wait, signal)
          if (signal.aborted) return
          wait = Math.min(POLL_MAX_MS, wait * 1.4)
          run = await fetchRun(run.id, signal)
          patch(state, scenarioId, { status: run.status })
        }
        if (run.status === 'done' && run.metrics) {
          const assignment = await fetchAssignment(run.id, signal)
          patch(state, scenarioId, {
            status: 'done',
            plan: {
              runId: run.id,
              scenarioId,
              seats: run.seats,
              tolerance: run.tolerance,
              baseline:
                run.initial_plan.kind === 'baseline'
                  ? { planId: run.initial_plan.plan_id, level: run.initial_plan.level }
                  : null,
              assignment,
              metrics: run.metrics,
            },
          })
        } else {
          patch(state, scenarioId, { status: run.status, error: run.error ?? `the run ended as ${run.status}` })
        }
      } catch (error) {
        if (isAbort(error) || signal.aborted) return
        patch(state, scenarioId, { status: 'error', error: (error as Error).message })
      }
    },
    [patch],
  )

  // A scenario that changed makes its plan and any run in flight stale.
  const idKey = JSON.stringify(scenarioIds)
  useEffect(() => {
    setEntries((prev) => {
      let next = prev
      for (const [state, entry] of Object.entries(prev)) {
        const current = idsRef.current[state]
        if (current !== undefined && current !== entry.scenarioId) {
          controllers.current.get(state)?.abort()
          controllers.current.delete(state)
          if (next === prev) next = { ...prev }
          delete next[state]
        }
      }
      return next
    })
  }, [idKey])

  useEffect(() => {
    const all = controllers.current
    return () => all.forEach((c) => c.abort())
  }, [])

  const plans = useMemo(() => {
    const out: Record<string, Plan | undefined> = {}
    for (const [state, entry] of Object.entries(entries)) {
      if (entry.plan && entry.scenarioId === scenarioIds[state]) out[state] = entry.plan
    }
    return out
  }, [entries, scenarioIds])

  return { entries, plans, start }
}
