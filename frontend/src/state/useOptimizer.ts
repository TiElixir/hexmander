import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  type BaselinePlan,
  cancelRun,
  createOptimisation,
  fetchAssignment,
  fetchRun,
  isAbort,
  type Objective,
  type OptimiseRequest,
  type OptStart,
  type PlanLevel,
  type PlanMetrics,
  type RunInfo,
  type RunStatus,
  type RunView,
  type SeatCounts,
} from '../api/client'
import { LiveSocket, type Connection, type LiveFrame, type LiveHeader } from '../lib/live'
import { liveMetrics } from '../lib/livePlan'
import type { Plan } from './useRuns'

/** What a live frame needs from the plan the run started from. */
export type StartInfo = Pick<Plan, 'runId' | 'baseline' | 'metrics' | 'tolerance'>

/** What an optimisation run starts from, chosen by the start selector. */
export type OptSource =
  | { kind: 'run'; info: StartInfo }
  | { kind: 'baseline'; plan: BaselinePlan }
  | { kind: 'random'; seats: number; seed: number }

export interface Base {
  /** The run this one started from, when it started from one. */
  startRunId: number | null
  /** Districts of the starting plan, before any new seats. */
  baseSeats: number
  seats: number
  tolerance: number
  baseline: { planId: number; level: PlanLevel } | null
  metrics: PlanMetrics
}

export interface OptEntry {
  scenarioId: number
  runId?: number
  objective: Objective
  status: 'starting' | RunStatus | 'error'
  connection: Connection
  startedAt: number
  error?: string
  /** The newest frame's header. After the end it is the final one. */
  header?: LiveHeader
  initialSeats?: SeatCounts
  /** The plan on the map: the newest frame while running, the stored final plan after. */
  plan?: Plan
  cancelling?: boolean
  /** The run ended without ever having a plan (cancelled while queued, or failed before the first frame). */
  noPlan?: boolean
  stoppedByTime?: boolean
  repair?: RunInfo['repair']
  coarse?: RunInfo['coarse']
  failing?: number
  /** After the end: false when the plan is outside the tolerance, with the districts that fail in `note`. */
  feasible?: boolean | null
  note?: string | null
  base?: Base
}

export type OptParams = Omit<OptimiseRequest, 'scenarioId' | 'start' | 'objective'>

const KEY = (scenarioId: number) => `hexmander.lastRun.${scenarioId}`
const TERMINAL: RunStatus[] = ['done', 'failed', 'cancelled']

function remember(scenarioId: number, runId: number | null) {
  try {
    if (runId === null) localStorage.removeItem(KEY(scenarioId))
    else localStorage.setItem(KEY(scenarioId), String(runId))
  } catch {
    // storage can be blocked; the run still works, it just is not offered again after a reload
  }
}

function remembered(scenarioId: number): number | null {
  try {
    const value = Number(localStorage.getItem(KEY(scenarioId)))
    return Number.isInteger(value) && value > 0 ? value : null
  } catch {
    return null
  }
}

let frameCounter = 0

export function planFromFrame(runId: number, base: Base, frame: LiveFrame): Plan | null {
  const h = frame.header
  if (!h.per_district || frame.assignment.length === 0) return null
  return {
    runId,
    scenarioId: 0,
    seats: h.districts,
    tolerance: base.tolerance,
    baseline: base.baseline,
    assignment: frame.assignment,
    metrics: liveMetrics(base.metrics, h),
    frame: ++frameCounter,
    keptArea: h.per_district.kept_area,
    baseSeats: h.base_districts,
    parents: h.parents,
  }
}

const sleep = (ms: number, signal: AbortSignal) =>
  new Promise<void>((resolve) => {
    const timer = setTimeout(resolve, ms)
    signal.addEventListener('abort', () => (clearTimeout(timer), resolve()), { once: true })
  })

/** Poll a run until it has a stored plan, or has ended without one (then `metrics` stays null). */
async function waitForMetrics(run: RunView, signal: AbortSignal): Promise<RunView> {
  let current = run
  while (!current.metrics && !TERMINAL.includes(current.status)) {
    await sleep(600, signal)
    if (signal.aborted) return current
    current = await fetchRun(run.id, signal)
  }
  return current
}

function baselineOf(run: RunView): Base['baseline'] {
  return run.initial_plan.kind === 'baseline' ? { planId: run.initial_plan.plan_id, level: run.initial_plan.level } : null
}

/**
 * The base of a run, which frames are measured against. From a run: the plan it started from, taken from that
 * run's stored result. From a real or random start: the run's own stored plan, since only the totals of the
 * scenario are taken from it.
 */
async function resolveBase(run: RunView, signal: AbortSignal): Promise<Base | null> {
  if (run.initial_plan.kind === 'run') {
    const start = await fetchRun(run.initial_plan.run_id, signal)
    if (!start.metrics) return null
    return {
      startRunId: start.id,
      baseSeats: run.base_seats ?? start.seats,
      seats: run.seats,
      tolerance: run.tolerance ?? start.tolerance ?? 0.1,
      baseline: baselineOf(start),
      metrics: start.metrics,
    }
  }
  const own = await waitForMetrics(run, signal)
  if (!own.metrics) return null
  return {
    startRunId: null,
    baseSeats: run.base_seats ?? run.seats,
    seats: run.seats,
    tolerance: run.tolerance ?? 0.1,
    baseline: baselineOf(run),
    metrics: own.metrics,
  }
}

/**
 * One optimisation run per state, watched over WS /runs/{id}/live. The run lives on the server: closing the tab
 * or changing the scenario only detaches this view, and the last run of each scenario is found again by its id,
 * kept in localStorage. Frames are painted at most once per animation frame; a frame that arrives while another
 * is waiting replaces it.
 */
export function useOptimizer(scenarioIds: Record<string, number | undefined>) {
  const [entries, setEntries] = useState<Record<string, OptEntry>>({})
  const watchers = useRef(new Map<string, { socket: LiveSocket | null; controller: AbortController }>())
  const pending = useRef(new Map<string, { scenarioId: number; runId: number; frame: LiveFrame }>())
  const raf = useRef(0)
  const tried = useRef(new Map<string, number>())
  const idsRef = useRef(scenarioIds)
  idsRef.current = scenarioIds

  const patch = useCallback((state: string, scenarioId: number, runId: number | undefined, change: Partial<OptEntry>) => {
    setEntries((prev) => {
      const old = prev[state]
      if (!old || old.scenarioId !== scenarioId || (runId !== undefined && old.runId !== runId)) return prev
      return { ...prev, [state]: { ...old, ...change } }
    })
  }, [])

  const flush = useCallback(() => {
    raf.current = 0
    const batch = [...pending.current.entries()]
    pending.current.clear()
    if (batch.length === 0) return
    setEntries((prev) => {
      let next = prev
      for (const [state, { scenarioId, runId, frame }] of batch) {
        const old = next[state]
        if (!old || old.scenarioId !== scenarioId || old.runId !== runId || !old.base) continue
        if (old.header?.kind === 'final' && frame.header.kind !== 'final') continue
        const plan = planFromFrame(runId, old.base, frame)
        const change: Partial<OptEntry> = {
          header: frame.header,
          initialSeats: frame.header.initial_seats ?? old.initialSeats,
          plan: plan ? { ...plan, scenarioId } : old.plan,
        }
        if (frame.header.kind === 'final') {
          change.status = frame.header.status === 'running' ? old.status : frame.header.status
          if (frame.header.status === 'failed') change.error = frame.header.error ?? 'the run failed'
        } else {
          change.status = 'running'
        }
        if (next === prev) next = { ...prev }
        next[state] = { ...old, ...change }
      }
      return next
    })
  }, [])

  const stopWatching = useCallback((state: string) => {
    const w = watchers.current.get(state)
    if (!w) return
    w.controller.abort()
    w.socket?.close()
    watchers.current.delete(state)
    pending.current.delete(state)
  }, [])

  /** Replace the live plan by the stored final one, with the server's own metrics. */
  const loadFinal = useCallback(
    async (state: string, scenarioId: number, runId: number, base: Base, signal: AbortSignal) => {
      try {
        const run = await fetchRun(runId, signal)
        if (run.status === 'failed') {
          patch(state, scenarioId, runId, { status: 'failed', error: run.error ?? 'the run failed' })
          return
        }
        if (!run.metrics) {
          patch(state, scenarioId, runId, { status: run.status, noPlan: true, connection: 'closed' })
          return
        }
        const assignment = await fetchAssignment(runId, signal)
        const info = run.metrics.run
        patch(state, scenarioId, runId, {
          status: run.status,
          feasible: run.feasible ?? null,
          note: run.note ?? null,
          noPlan: false,
          stoppedByTime: info?.stopped_by_time ?? false,
          repair: info?.repair,
          coarse: info?.coarse,
          failing: info?.failing.length,
          initialSeats: info?.initial_seats,
          plan: {
            runId,
            scenarioId,
            seats: run.seats,
            tolerance: run.tolerance,
            baseline: base.baseline,
            assignment,
            metrics: run.metrics,
            frame: ++frameCounter,
            keptArea: info?.kept_area,
            baseSeats: info?.base_seats,
            parents: info?.parents,
          },
        })
      } catch (error) {
        if (!isAbort(error)) patch(state, scenarioId, runId, { status: 'error', error: (error as Error).message })
      }
    },
    [patch],
  )

  const watch = useCallback(
    (state: string, scenarioId: number, runId: number, base: Base) => {
      stopWatching(state)
      const controller = new AbortController()
      const entry: { socket: LiveSocket | null; controller: AbortController } = { socket: null, controller }
      watchers.current.set(state, entry)
      let finished = false
      const finish = () => {
        if (finished) return
        finished = true
        void loadFinal(state, scenarioId, runId, base, controller.signal)
      }
      entry.socket = new LiveSocket({
        runId,
        onFrame: (frame) => {
          pending.current.set(state, { scenarioId, runId, frame })
          if (!raf.current) raf.current = requestAnimationFrame(flush)
          if (frame.header.kind === 'final' && frame.header.status !== 'failed') finish()
        },
        onConnection: (connection) => {
          patch(state, scenarioId, runId, { connection })
          if (connection === 'closed') finish()
        },
        isOver: async () => {
          try {
            const run = await fetchRun(runId, controller.signal)
            return TERMINAL.includes(run.status)
          } catch (error) {
            return !isAbort(error) && /^404/.test((error as Error).message)
          }
        },
      })
    },
    [flush, loadFinal, patch, stopWatching],
  )

  const start = useCallback(
    async (state: string, scenarioId: number, source: OptSource, objective: Objective, params: OptParams) => {
      stopWatching(state)
      const controller = new AbortController()
      watchers.current.set(state, { socket: null, controller })
      setEntries((prev) => ({
        ...prev,
        [state]: {
          scenarioId,
          objective,
          status: 'starting',
          connection: 'connecting',
          startedAt: Date.now(),
          initialSeats: source.kind === 'run' ? source.info.metrics.seats : undefined,
        },
      }))
      try {
        const start: OptStart =
          source.kind === 'run'
            ? { kind: 'run', run_id: source.info.runId }
            : source.kind === 'baseline'
              ? { kind: 'baseline', plan_id: source.plan.id }
              : { kind: 'random', seats: source.seats }
        const run = await createOptimisation(
          { ...params, seed: source.kind === 'random' ? source.seed : params.seed, scenarioId, start, objective },
          controller.signal,
        )
        remember(scenarioId, run.id)
        patch(state, scenarioId, undefined, { runId: run.id, status: run.status })
        let base: Base | null
        if (source.kind === 'run') {
          base = {
            startRunId: source.info.runId,
            baseSeats: run.base_seats ?? source.info.metrics.districts.population.length,
            seats: run.seats,
            tolerance: run.tolerance ?? params.tolerance,
            baseline: source.info.baseline,
            metrics: source.info.metrics,
          }
        } else {
          base = await resolveBase(run, controller.signal)
          if (controller.signal.aborted) return
        }
        if (!base) {
          const ended = await fetchRun(run.id, controller.signal)
          patch(state, scenarioId, run.id, { status: ended.status, noPlan: true, connection: 'closed', error: ended.error ?? undefined })
          return
        }
        patch(state, scenarioId, undefined, { base })
        watch(state, scenarioId, run.id, base)
      } catch (error) {
        if (isAbort(error)) return
        patch(state, scenarioId, undefined, { status: 'error', connection: 'closed', error: (error as Error).message })
      }
    },
    [patch, stopWatching, watch],
  )

  const cancel = useCallback(
    async (state: string) => {
      const entry = entries[state]
      if (!entry?.runId) return
      patch(state, entry.scenarioId, entry.runId, { cancelling: true })
      try {
        await cancelRun(entry.runId)
      } catch (error) {
        patch(state, entry.scenarioId, entry.runId, { cancelling: false, error: (error as Error).message })
      }
    },
    [entries, patch],
  )

  /** Show the last run of a scenario again by its remembered id. */
  const restore = useCallback(
    async (state: string, scenarioId: number) => {
      const runId = remembered(scenarioId)
      if (runId === null) return
      stopWatching(state)
      const controller = new AbortController()
      watchers.current.set(state, { socket: null, controller })
      const current = () => watchers.current.get(state)?.controller === controller
      try {
        const run = await fetchRun(runId, controller.signal)
        if (run.scenario_id !== scenarioId || (run.objective !== 'favour_nda' && run.objective !== 'favour_india' && run.objective !== 'fair')) {
          remember(scenarioId, null)
          return
        }
        const base = await resolveBase(run, controller.signal)
        if (!current()) return
        if (!base) {
          if (TERMINAL.includes(run.status)) {
            setEntries((prev) =>
              prev[state] ? prev : {
                ...prev,
                [state]: { scenarioId, runId, objective: run.objective as Objective, status: run.status, connection: 'closed', startedAt: Date.parse(run.created_at), noPlan: true, error: run.error ?? undefined },
              },
            )
          }
          return
        }
        setEntries((prev) =>
          prev[state] ? prev : {
            ...prev,
            [state]: { scenarioId, runId, objective: run.objective as Objective, status: run.status, connection: 'connecting', startedAt: Date.parse(run.created_at), base },
          },
        )
        if (TERMINAL.includes(run.status)) {
          await loadFinal(state, scenarioId, runId, base, controller.signal)
        } else {
          watch(state, scenarioId, runId, base)
        }
      } catch (error) {
        if (isAbort(error)) return
        if (/^404/.test((error as Error).message)) remember(scenarioId, null)
        watchers.current.delete(state)
      }
    },
    [loadFinal, stopWatching, watch],
  )

  // A changed scenario detaches the view without cancelling anything; the new scenario's last run comes back.
  const idKey = JSON.stringify(scenarioIds)
  useEffect(() => {
    setEntries((prev) => {
      let next = prev
      for (const [state, entry] of Object.entries(prev)) {
        const current = idsRef.current[state]
        if (current !== undefined && current !== entry.scenarioId) {
          stopWatching(state)
          if (next === prev) next = { ...prev }
          delete next[state]
        }
      }
      return next
    })
    for (const [state, id] of Object.entries(idsRef.current)) {
      if (id === undefined || tried.current.get(state) === id) continue
      tried.current.set(state, id)
      void restore(state, id)
    }
    // `idKey` stands for the scenario ids
  }, [idKey])

  useEffect(() => {
    const all = watchers.current
    return () => {
      all.forEach((w) => {
        w.controller.abort()
        w.socket?.close()
      })
      cancelAnimationFrame(raf.current)
    }
  }, [])

  const plans = useMemo(() => {
    const out: Record<string, Plan | undefined> = {}
    for (const [state, entry] of Object.entries(entries)) {
      if (entry.plan && entry.scenarioId === scenarioIds[state]) out[state] = entry.plan
    }
    return out
  }, [entries, scenarioIds])

  return { entries, plans, start, cancel }
}
