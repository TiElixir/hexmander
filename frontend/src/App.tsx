import { useCallback, useMemo, useRef, useState } from 'react'
import { unionBounds } from './lib/bounds'
import { sameParams, type ScenarioParams } from './lib/params'
import Legend from './map/Legend'
import type { Basemap } from './map/basemaps'
import { borderLayer, hexLayer, reservedLayers, type HoverInfo } from './map/layers'
import FloatingTip from './map/FloatingTip'
import PlanLegend, { ReservedLegend } from './map/PlanLegend'
import MapView from './map/MapView'
import HexTooltip from './panels/HexTooltip'
import OptimizePanel, { DEFAULT_OPT, isActive } from './panels/OptimizePanel'
import LayerPanel from './panels/LayerPanel'
import Panel from './panels/Panel'
import PlanMetrics from './panels/PlanMetrics'
import ReplayPanel from './panels/ReplayPanel'
import ViewSwitch from './compare/ViewSwitch'
import PlanPanel, { type RealEntry, type StartKind } from './panels/PlanPanel'
import ReservationPanel from './panels/ReservationPanel'
import ResultSummary from './panels/ResultSummary'
import ScenarioPanel from './panels/ScenarioPanel'
import { useDefaults } from './state/useDefaults'
import { useHexes } from './state/useHexes'
import { createCompare, isAbort, type BaselinePlan, type Objective, type OptStart, type StateInfo } from './api/client'
import { useBorders } from './state/useBorders'
import { useLayerView, type LayerMode } from './state/useLayerView'
import { usePlans } from './state/usePlans'
import { useOptimizer, type OptParams, type OptSource } from './state/useOptimizer'
import { useRuns, type Plan } from './state/useRuns'
import { useSeatCaps } from './state/useSeatCaps'
import { useScenarios } from './state/useScenarios'
import { useStates } from './state/useStates'

const NO_STATES: StateInfo[] = []
const DEFAULT_SEED = 42
const DEFAULT_TOLERANCE = 0.1
const DEFAULT_SEATS: Record<string, number> = { UP: 80, BR: 40 }

export default function App({ onOpenCompare }: { onOpenCompare: (id: number) => void }) {
  const [states, retryStates] = useStates()
  const [selection, setSelection] = useState('both')
  const [basemap, setBasemap] = useState<Basemap>('openfreemap')
  const [hover, setHover] = useState<HoverInfo | null>(null)
  const [mode, setMode] = useState<LayerMode>({ kind: 'grid' })
  const [lastGroup, setLastGroup] = useState('')
  const [seed, setSeed] = useState(DEFAULT_SEED)
  const [edited, setEdited] = useState<ScenarioParams | null>(null)
  const [tolerance, setTolerance] = useState(DEFAULT_TOLERANCE)
  const [planSeed, setPlanSeed] = useState(DEFAULT_SEED)
  const [seatChoice, setSeatChoice] = useState<Record<string, number>>({})
  const [start, setStart] = useState<StartKind>('random')
  const [objective, setObjective] = useState<Objective>('favour_nda')
  const [optParams, setOptParams] = useState<OptParams>(DEFAULT_OPT)
  const [newSeats, setNewSeats] = useState<Record<string, number>>({})
  const [showReserved, setShowReserved] = useState(true)
  const [replayPlans, setReplayPlans] = useState<Record<string, Plan | undefined>>({})
  const [comparing, setComparing] = useState(false)
  const [compareError, setCompareError] = useState<string | null>(null)

  const mainRef = useRef<HTMLElement>(null)
  const all = states.status === 'ready' ? states.states : NO_STATES
  const shown = useMemo(
    () => (selection === 'both' ? all : all.filter((s) => s.code === selection)),
    [all, selection],
  )
  const res = all[0]?.default_res
  const [entries, retryHexes] = useHexes(
    useMemo(() => shown.map((s) => s.code), [shown]),
    res,
  )

  const ready = useMemo(
    () => shown.flatMap((s) => {
      const entry = entries[s.code]
      return entry?.status === 'ready' ? [entry.data] : []
    }),
    [shown, entries],
  )
  const shownCodes = useMemo(() => shown.map((s) => s.code), [shown])

  const [defaults, retryDefaults] = useDefaults(all[0]?.code)
  const defaultParams = defaults.status === 'ready' ? defaults.defaults.params : null
  const params = edited ?? defaultParams
  const request = useMemo(() => (params ? { seed, params } : null), [seed, params])
  const { entries: scenarios, settling, retry: retryScenarios } = useScenarios(shownCodes, res, request)
  const sizes = useMemo(
    () => Object.fromEntries(ready.map((set) => [set.state, set.ids.length])),
    [ready],
  )
  const scenarioIds = useMemo(
    () => Object.fromEntries(shownCodes.map((code) => [code, scenarios[code]?.data?.meta.id])),
    [shownCodes, scenarios],
  )
  const { entries: runEntries, plans: initialPlans, start: run } = useRuns(scenarioIds)
  const { entries: optEntries, plans: optPlans, start: optimise, cancel: cancelOpt } = useOptimizer(scenarioIds)
  // The map and the numbers show the optimised plan, until a newer initial plan is drawn.
  const plans = useMemo(() => {
    const out: Record<string, Plan | undefined> = { ...initialPlans }
    for (const [code, plan] of Object.entries(optPlans)) {
      const initial = initialPlans[code]
      if (plan && (!initial || initial.runId < plan.runId)) out[code] = plan
    }
    // A replay frame replaces the run's own result for as long as the slider is not at the end.
    for (const [code, plan] of Object.entries(replayPlans)) if (plan) out[code] = plan
    return out
  }, [initialPlans, optPlans, replayPlans])
  const onReplayPlan = useCallback(
    (state: string, plan: Plan | null) =>
      setReplayPlans((prev) => (prev[state] === (plan ?? undefined) ? prev : { ...prev, [state]: plan ?? undefined })),
    [],
  )
  const caps = useSeatCaps(shownCodes, scenarios, tolerance)
  const [realPlans, retryPlans] = usePlans(shownCodes)
  const borders = useBorders(ready, plans)
  const layerView = useLayerView(mode, shownCodes, scenarios, sizes, plans)

  const layers = useMemo(
    () => [
      ...ready.map((set) => hexLayer(set, layerView.views[set.state] ?? { kind: 'grid' }, setHover)),
      ...ready.flatMap((set) => (borders[set.state] ? [borderLayer(set.state, borders[set.state]!)] : [])),
      ...(showReserved ? ready.flatMap((set) => (borders[set.state] ? reservedLayers(set.state, borders[set.state]!) : [])) : []),
    ],
    [ready, layerView, borders, showReserved],
  )
  const anyReserved = shown.some((s) => (plans[s.code]?.metrics.reserved?.seats.length ?? 0) > 0)
  const realFor = (code: string): RealEntry => {
    const entry = realPlans[code]
    if (!entry || entry.status === 'loading') return { status: 'loading' }
    if (entry.status === 'error') return entry
    return { status: 'ready', plan: start === 'random' ? null : (entry.plans.find((p) => p.level === start) ?? null) }
  }
  const baselineOf = (code: string): BaselinePlan | undefined => {
    const entry = realPlans[code]
    const id = plans[code]?.baseline?.planId
    return entry?.status === 'ready' && id !== undefined ? entry.plans.find((p) => p.id === id) : undefined
  }
  const baselines = Object.fromEntries(shownCodes.map((code) => [code, baselineOf(code)]))
  const seatsFor = (code: string) => {
    const real = realFor(code)
    if (start !== 'random' && real.status === 'ready' && real.plan) return real.plan.n_districts
    const cap = caps[code]
    const wanted = seatChoice[code] ?? DEFAULT_SEATS[code] ?? 20
    return cap?.status === 'ready' ? Math.max(cap.cap.min_seats, Math.min(wanted, cap.cap.max_seats)) : wanted
  }
  /** What the start selector says each state's optimisation starts from. The drawn plan is used only when it is that start. */
  const sourceFor = (code: string): { source?: OptSource; label: string | null; problem: string; baseSeats: number } => {
    const initial = initialPlans[code]
    const seats = seatsFor(code)
    if (start === 'random') {
      if (initial && !initial.baseline && initial.seats === seats) {
        return { source: { kind: 'run', info: initial }, label: `the random plan drawn above (${seats} seats)`, problem: '', baseSeats: seats }
      }
      return { source: { kind: 'random', seats, seed: planSeed }, label: `a new random plan with ${seats} seats (seed ${planSeed})`, problem: '', baseSeats: seats }
    }
    const real = realFor(code)
    const noun = start === 'AC' ? 'assembly constituencies' : 'Lok Sabha seats'
    if (real.status !== 'ready' || !real.plan) {
      return {
        label: null,
        problem: real.status === 'loading' ? `The real ${noun} are still loading.` : `No real ${noun} are stored for this state.`,
        baseSeats: 0,
      }
    }
    const n = real.plan.n_districts
    if (initial?.baseline?.planId === real.plan.id) {
      return { source: { kind: 'run', info: initial }, label: `the real ${noun} (${n} seats)`, problem: '', baseSeats: n }
    }
    return { source: { kind: 'baseline', plan: real.plan }, label: `the real ${noun} (${n} seats), taken directly`, problem: '', baseSeats: n }
  }
  const planMode = mode.kind === 'winner' || mode.kind === 'margin'
  const missingPlan = planMode && shown.some((s) => !plans[s.code])
  const fitTo = useMemo(() => unionBounds(ready.map((set) => set.bounds)), [ready])
  const loading = shown.some((s) => !entries[s.code] || entries[s.code]?.status === 'loading')
  const hoverName = all.find((s) => s.code === hover?.state)?.name ?? hover?.state ?? ''
  const hoverEntry = hover ? scenarios[hover.state] : undefined
  const groupNames = defaults.status === 'ready' ? defaults.defaults.groupNames : []

  // A compare takes the start and settings the Optimise panel would run with, for one state.
  const compareProblem =
    shown.length !== 1
      ? 'Pick one state under Show: a compare runs one state at a time.'
      : (() => {
          const chosen = sourceFor(shown[0]!.code)
          if (!scenarios[shown[0]!.code]?.data?.meta || settling) return 'The scenario is still being generated.'
          return chosen.source ? null : chosen.problem
        })()
  const startCompare = async () => {
    const state = shown[0]
    const meta = state && scenarios[state.code]?.data?.meta
    if (!state || !meta || compareProblem !== null) return
    const { source } = sourceFor(state.code)
    if (!source) return
    const start: OptStart =
      source.kind === 'run'
        ? { kind: 'run', run_id: source.info.runId }
        : source.kind === 'baseline'
          ? { kind: 'baseline', plan_id: source.plan.id }
          : { kind: 'random', seats: source.seats }
    const drawn = source.kind === 'run' ? source.info.tolerance : null
    setComparing(true)
    setCompareError(null)
    try {
      const made = await createCompare(
        {
          scenarioId: meta.id,
          start,
          params: {
            ...optParams,
            seed: source.kind === 'random' ? source.seed : optParams.seed,
            tolerance: drawn ?? tolerance,
            newSeats: newSeats[state.code] ?? 0,
          },
        },
        new AbortController().signal,
      )
      onOpenCompare(made.id)
    } catch (error) {
      if (!isAbort(error)) setCompareError((error as Error).message)
    } finally {
      setComparing(false)
    }
  }

  return (
    <div className="flex h-full flex-col lg:flex-row">
      <Panel
        states={states}
        onRetryStates={retryStates}
        selection={selection}
        onSelect={(id) => {
          setSelection(id)
          setHover(null)
        }}
        shown={shown}
        res={res}
        entries={entries}
        onRetryHexes={retryHexes}
        basemap={basemap}
        nav={<ViewSwitch current="map" />}
      >
        <LayerPanel
          mode={mode}
          groupNames={groupNames}
          lastGroup={lastGroup}
          onMode={(next) => {
            if (next.kind === 'group') setLastGroup(next.group)
            setMode(next)
          }}
          showReserved={showReserved}
          onShowReserved={setShowReserved}
        />
        <ScenarioPanel
          defaults={defaults}
          onRetryDefaults={retryDefaults}
          seed={seed}
          onSeed={setSeed}
          params={params}
          onParams={setEdited}
          modified={edited !== null && defaultParams !== null && !sameParams(edited, defaultParams)}
          onReset={() => setEdited(null)}
        />
        <ResultSummary shown={shown} entries={scenarios} settling={settling} onRetry={retryScenarios} />
        <PlanPanel
          start={start}
          onStart={(kind) => {
            setStart(kind)
            if (kind !== 'random') retryPlans()
          }}
          tolerance={tolerance}
          onTolerance={setTolerance}
          planSeed={planSeed}
          onPlanSeed={setPlanSeed}
          states={shown.map((state) => {
            const meta = scenarios[state.code]?.data?.meta
            return {
              state,
              real: realFor(state.code),
              seats: seatsFor(state.code),
              cap: caps[state.code] ?? { status: 'loading' as const },
              entry: runEntries[state.code],
              scenarioReady: meta !== undefined && !settling && !scenarios[state.code]?.pending,
              onSeats: (n: number) => setSeatChoice((prev) => ({ ...prev, [state.code]: n })),
              onRun: () => {
                const real = realFor(state.code)
                if (!meta) return
                if (start === 'random') run(state.code, meta.id, seatsFor(state.code), tolerance, planSeed, { kind: 'random' }, optParams.reservation)
                else if (real.status === 'ready' && real.plan) {
                  run(state.code, meta.id, real.plan.n_districts, tolerance, planSeed, { kind: 'baseline', plan_id: real.plan.id }, optParams.reservation)
                }
              },
            }
          })}
        />
        <ReservationPanel
          reservation={optParams.reservation}
          onReservation={(reservation) => setOptParams({ ...optParams, reservation })}
          asObjective={optParams.reservationObjective ?? false}
          onAsObjective={(on) => setOptParams({ ...optParams, reservationObjective: on })}
          weight={optParams.reservationWeight ?? 1}
          onWeight={(w) => setOptParams({ ...optParams, reservationWeight: w })}
        />
        <OptimizePanel
          objective={objective}
          onObjective={setObjective}
          params={{ ...optParams, tolerance }}
          onParams={setOptParams}
          states={shown.map((state) => {
            const chosen = sourceFor(state.code)
            return {
              state,
              startLabel: chosen.label,
              startProblem: chosen.problem,
              baseSeats: chosen.baseSeats,
              entry: optEntries[state.code],
              cap: caps[state.code] ?? { status: 'loading' as const },
              newSeats: newSeats[state.code] ?? 0,
              onNewSeats: (n: number) => setNewSeats((prev) => ({ ...prev, [state.code]: n })),
            }
          })}
          onRun={() => {
            for (const state of shown) {
              const meta = scenarios[state.code]?.data?.meta
              const { source } = sourceFor(state.code)
              if (!meta || !source || isActive(optEntries[state.code])) continue
              const drawn = source.kind === 'run' ? source.info.tolerance : null
              void optimise(state.code, meta.id, source, objective, {
                ...optParams,
                tolerance: drawn ?? tolerance,
                newSeats: newSeats[state.code] ?? 0,
              })
            }
          }}
          onCancel={() => shown.forEach((state) => isActive(optEntries[state.code]) && void cancelOpt(state.code))}
          onCompare={() => void startCompare()}
          compareProblem={compareProblem}
          comparing={comparing}
          compareError={compareError}
        />
        <ReplayPanel shown={shown} entries={optEntries} onPlan={onReplayPlan} />
        <PlanMetrics shown={shown} plans={plans} baselines={baselines} />
      </Panel>
      <main
        ref={mainRef}
        aria-label="Map"
        className="relative min-h-0 flex-1 overflow-hidden"
        onPointerLeave={() => setHover(null)}
      >
        <MapView layers={layers} fitTo={fitTo} onBasemap={setBasemap} />
        {loading && (
          <p
            role="status"
            className="absolute top-3 left-3 z-10 rounded-ctl bg-ink px-3 py-1.5 text-sm text-paper"
          >
            Loading hexes…
          </p>
        )}
        {layerView.legend && <Legend legend={layerView.legend} />}
        {layerView.plan && <PlanLegend mode={layerView.plan} reserved={showReserved && anyReserved} />}
        {!layerView.plan && showReserved && anyReserved && <ReservedLegend beside={layerView.legend !== null} />}
        {missingPlan && !loading && (
          <p
            role="status"
            className="absolute top-3 left-3 z-10 max-w-72 rounded-ctl bg-ink px-3 py-1.5 text-sm text-paper"
          >
            No plan for the current scenario yet. Draw one under Districts.
          </p>
        )}
        {hover && (
          <FloatingTip x={hover.x} y={hover.y} container={mainRef}>
            <HexTooltip
              hover={hover}
              stateName={hoverName}
              data={hoverEntry?.data}
              plan={plans[hover.state]}
              baseline={baselines[hover.state]}
              stale={settling || hoverEntry?.pending === true}
            />
          </FloatingTip>
        )}
      </main>
    </div>
  )
}
