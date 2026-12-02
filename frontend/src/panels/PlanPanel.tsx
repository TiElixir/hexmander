import { useEffect, useId, useState } from 'react'
import type { BaselinePlan, StateInfo } from '../api/client'
import { colorOf, cssColor } from '../lib/colors'
import { formatCount } from '../lib/format'
import { randomSeed, SEED_MAX } from '../lib/params'
import type { CapEntry } from '../state/useSeatCaps'
import type { RunEntry } from '../state/useRuns'
import NumberSlider from './NumberSlider'

export const TOLERANCE_LIMITS: [number, number] = [0.01, 0.3]

/** Where a run starts: a random plan, or the stored real plan of this level. */
export type StartKind = 'random' | 'AC' | 'PC'

const STARTS: { kind: StartKind; label: string }[] = [
  { kind: 'random', label: 'Random' },
  { kind: 'AC', label: 'Real assembly (2008 delimitation)' },
  { kind: 'PC', label: 'Real Lok Sabha' },
]

/** The stored real plan of the chosen level for one state. `plan` is null when none is stored. */
export type RealEntry = { status: 'loading' } | { status: 'error'; message: string } | { status: 'ready'; plan: BaselinePlan | null }

const NOUN = { AC: 'assembly constituencies', PC: 'Lok Sabha seats' } as const

interface StateControls {
  state: StateInfo
  /** The stored real plan of the chosen level, when a real start is chosen. */
  real: RealEntry
  seats: number
  cap: CapEntry
  entry: RunEntry | undefined
  /** The scenario for this state is final and can be districted. */
  scenarioReady: boolean
  onSeats: (seats: number) => void
  onRun: () => void
}

interface Props {
  start: StartKind
  onStart: (kind: StartKind) => void
  tolerance: number
  onTolerance: (tolerance: number) => void
  planSeed: number
  onPlanSeed: (seed: number) => void
  states: StateControls[]
}

export default function PlanPanel({ start, onStart, tolerance, onTolerance, planSeed, onPlanSeed, states }: Props) {
  const seedId = useId()
  const [seedText, setSeedText] = useState<string | null>(null)
  const seedValid = seedText === null || (/^\d+$/.test(seedText) && Number(seedText) <= SEED_MAX)
  const groupId = useId()

  return (
    <section aria-labelledby="plan-heading">
      <h2 id="plan-heading" className="text-sm font-semibold">
        Districts
      </h2>
      <fieldset className="mt-2">
        <legend className="text-sm">Initial plan</legend>
        {STARTS.map((s) => (
          <label key={s.kind} className="flex min-h-11 items-center gap-2 text-sm">
            <input
              type="radio"
              name={`${groupId}-start`}
              checked={start === s.kind}
              onChange={() => onStart(s.kind)}
              className="size-4 accent-ink"
            />
            {s.label}
          </label>
        ))}
      </fieldset>
      <p className="mt-1 text-xs text-ink-muted">
        {start === 'random'
          ? 'A random plan from gerrychain\u2019s recursive tree partition. Every district is one connected piece and stays within the population tolerance; the same seed gives the same plan.'
          : `The real ${NOUN[start]}, drawn on the hexes. Each hex goes to the constituency that contains its centre, so the edges follow hexes, not the true line. The real seat count is fixed, and the districts are not equal in population.`}
      </p>

      <div className="mt-3 flex flex-col gap-3">
        {start === 'random' && (
          <>
            <NumberSlider
              label="Population tolerance"
              unit="%"
              value={Number((tolerance * 100).toFixed(2))}
              min={TOLERANCE_LIMITS[0] * 100}
              max={TOLERANCE_LIMITS[1] * 100}
              step={0.5}
              onChange={(pct) => onTolerance(pct / 100)}
            />
            <p className="-mt-2 text-xs text-ink-muted">
              Hard limit: each district is within this share of the equal population. Tighter limits take longer and can
              fail.
            </p>

            <div>
              <label htmlFor={seedId} className="text-sm">
                Plan seed
              </label>
              <div className="mt-1 flex gap-2">
                <input
                  id={seedId}
                  type="text"
                  inputMode="numeric"
                  value={seedText ?? String(planSeed)}
                  aria-invalid={!seedValid}
                  onChange={(e) => {
                    setSeedText(e.target.value)
                    if (/^\d+$/.test(e.target.value) && Number(e.target.value) <= SEED_MAX) onPlanSeed(Number(e.target.value))
                  }}
                  onBlur={() => setSeedText(null)}
                  className="min-h-11 min-w-0 flex-1 rounded-ctl border border-ink bg-paper px-2 text-sm tabular-nums aria-invalid:border-alert aria-invalid:bg-alert/10"
                />
                <button
                  type="button"
                  onClick={() => {
                    setSeedText(null)
                    onPlanSeed(randomSeed())
                  }}
                  className="min-h-11 shrink-0 rounded-ctl border border-ink px-3 text-sm transition-colors hover:bg-ink/10 active:bg-ink/20"
                >
                  Randomise
                </button>
              </div>
              {!seedValid && (
                <p className="mt-1 text-xs text-alert">
                  Use a whole number from 0 to {formatCount(SEED_MAX)}. The last valid seed is still in use.
                </p>
              )}
            </div>
          </>
        )}

        <ul>
          {states.map((s) => (
            <StateBlock key={s.state.code} start={start} {...s} />
          ))}
        </ul>
      </div>
    </section>
  )
}

function StateBlock({ state, start, real, seats, cap, entry, scenarioReady, onSeats, onRun }: StateControls & { start: StartKind }) {
  const busy = entry?.status === 'starting' || entry?.status === 'queued' || entry?.status === 'running'
  const isReal = start !== 'random'
  const plan = real.status === 'ready' ? real.plan : null
  const capReady = cap.status === 'ready'
  const max = capReady ? cap.cap.max_seats : seats
  const min = capReady ? cap.cap.min_seats : 2
  const canRun = isReal ? plan !== null : capReady
  const idle = entry?.plan ? (isReal ? 'Show the real plan again' : 'Draw a new plan') : isReal ? `Show real ${NOUN[start]}` : 'Draw initial plan'

  return (
    <li className="border-t border-rule py-3 text-sm">
      <div className="flex items-baseline gap-2">
        <span
          aria-hidden="true"
          className="size-3 shrink-0 translate-y-0.5 rounded-[2px]"
          style={{ backgroundColor: cssColor(colorOf(state.code)) }}
        />
        <span className="font-semibold">{state.name}</span>
      </div>

      <div className="mt-2">
        {isReal ? (
          <>
            <NumberSlider
              label="Seats"
              value={plan ? plan.n_districts : seats}
              min={plan ? plan.n_districts : 2}
              max={plan ? plan.n_districts : 2}
              step={1}
              onChange={() => {}}
              lockedReason={
                plan
                  ? `Fixed at ${formatCount(plan.n_districts)}, the number of ${NOUN[start]} in ${state.name}${
                      start === 'AC' ? ' (2008 delimitation)' : ''
                    }.`
                  : 'Fixed at the real seat count once the plan has loaded.'
              }
            />
            {real.status === 'loading' && <p className="text-xs text-ink-muted">Loading the real boundaries…</p>}
            {real.status === 'error' && (
              <p role="alert" className="text-xs text-alert">
                Could not load the real boundaries: {real.message}
              </p>
            )}
            {real.status === 'ready' && real.plan === null && (
              <p role="alert" className="text-xs text-alert">
                No real {NOUN[start]} plan is stored for {state.name} at this resolution.
              </p>
            )}
          </>
        ) : (
          <>
            <NumberSlider
              label="Seats"
              value={Math.min(seats, max)}
              min={min}
              max={max}
              step={1}
              onChange={(n) => onSeats(Math.round(n))}
            />
            {cap.status === 'loading' && <p className="text-xs text-ink-muted">Checking how many districts fit…</p>}
            {cap.status === 'error' && (
              <p role="alert" className="text-xs text-alert">
                Could not check the seat limit: {cap.message}
              </p>
            )}
            {cap.status === 'ready' && (
              <p className="text-xs text-ink-muted">
                Up to {formatCount(cap.cap.max_seats)}.{' '}
                {cap.cap.limit === 'hexes'
                  ? `Limit: ${cap.cap.hexes_per_district} hexes per district on average.`
                  : `Limit: the largest hex (${formatCount(Math.round(cap.cap.max_hex_population))} people) must fit in one district at this tolerance.`}
              </p>
            )}
            {seats > 150 && <p className="text-xs text-ink-muted">Plans with many districts can take a few minutes.</p>}
          </>
        )}
      </div>

      <button
        type="button"
        onClick={onRun}
        disabled={busy || !canRun || !scenarioReady}
        className="mt-2 min-h-11 w-full rounded-ctl border border-ink bg-ink px-4 text-sm text-paper transition-colors hover:bg-ink/85 active:bg-ink/70 disabled:border-rule disabled:bg-transparent disabled:text-ink-muted disabled:hover:bg-transparent"
      >
        {busy ? (entry?.initial === 'baseline' ? 'Loading…' : 'Drawing…') : idle}
      </button>
      {!scenarioReady && <p className="mt-1 text-xs text-ink-muted">Waiting for the scenario to finish.</p>}

      <RunStatus entry={entry} />
    </li>
  )
}

function RunStatus({ entry }: { entry: RunEntry | undefined }) {
  if (!entry) return null
  if (entry.status === 'starting' || entry.status === 'queued' || entry.status === 'running') {
    return (
      <p role="status" className="mt-2 text-xs text-ink-muted">
        {entry.status === 'running' ? (entry.initial === 'baseline' ? 'Measuring the real plan' : 'Drawing districts') : 'Waiting for the worker'}
        {' · '}
        <Elapsed since={entry.startedAt} />
      </p>
    )
  }
  if (entry.status === 'failed' || entry.status === 'error' || entry.status === 'cancelled') {
    return (
      <div role="alert" className="mt-2 rounded-ctl border border-alert p-3">
        <p className="font-semibold text-alert">{entry.status === 'error' ? 'Could not run the plan' : 'No plan was made'}</p>
        <p className="mt-1 break-words">{entry.error}</p>
      </div>
    )
  }
  return null
}

function Elapsed({ since }: { since: number }) {
  const [now, setNow] = useState(Date.now())
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(timer)
  }, [])
  const s = Math.max(0, Math.round((now - since) / 1000))
  return <span className="tabular-nums">{s < 60 ? `${s} s` : `${Math.floor(s / 60)} min ${s % 60} s`}</span>
}
