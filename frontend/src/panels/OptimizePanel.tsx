import { useId } from 'react'
import type { Objective, SeatCounts, StateInfo } from '../api/client'
import { colorOf, cssColor } from '../lib/colors'
import { formatCount, plainPct } from '../lib/format'
import type { OptEntry, OptParams } from '../state/useOptimizer'
import type { CapEntry } from '../state/useSeatCaps'
import NumberSlider from './NumberSlider'
import { AllianceMark, egText } from './PlanMetrics'

export const OBJECTIVES: { id: Objective; label: string; alliance: 'NDA' | 'INDIA' | null; hint?: string }[] = [
  { id: 'favour_nda', label: 'Favour NDA', alliance: 'NDA' },
  { id: 'favour_india', label: 'Favour INDIA', alliance: 'INDIA' },
  {
    id: 'fair',
    label: 'Fair: smallest efficiency gap',
    alliance: null,
    hint: 'Neither alliance is the target. The search drives the efficiency gap towards zero, whichever side it starts on.',
  },
]

export const DEFAULT_OPT: OptParams = {
  steps: 2000,
  seed: 1,
  tempStart: 0.03,
  tempEnd: 0.002,
  schedule: 'geometric',
  k: 0.005,
  compactnessWeight: 0.05,
  compactness: 'cut_edges',
  proposal: 'hybrid',
  coarse: false,
  tolerance: 0.1,
  newSeats: 0,
  timeLimitSeconds: 1800,
  fairMeanMedian: false,
  reservation: { sc: 0.15, st: 0.02 },
  reservationObjective: false,
  reservationWeight: 1,
}

const ACTIVE = ['starting', 'queued', 'running']

export const isActive = (entry: OptEntry | undefined) => entry !== undefined && ACTIVE.includes(entry.status)

export interface OptStateControls {
  state: StateInfo
  /** What the start selector says this state's run starts from, in words; null when it cannot run yet. */
  startLabel: string | null
  /** Why it cannot run yet, when startLabel is null. */
  startProblem: string
  /** Districts of that start, before any new seats. */
  baseSeats: number
  entry: OptEntry | undefined
  /** The seat limit of this state's scenario, which bounds the total after new seats. */
  cap: CapEntry
  newSeats: number
  onNewSeats: (n: number) => void
}

interface Props {
  objective: Objective
  onObjective: (o: Objective) => void
  params: OptParams
  onParams: (p: OptParams) => void
  states: OptStateControls[]
  onRun: () => void
  onCancel: () => void
  /** Start a compare of the three objectives from the start this panel would use. */
  onCompare: () => void
  /** Why a compare cannot be started now; null when it can. */
  compareProblem: string | null
  comparing: boolean
  compareError: string | null
}

export default function OptimizePanel({ objective, onObjective, params, onParams, states, onRun, onCancel, onCompare, compareProblem, comparing, compareError }: Props) {
  const groupId = useId()
  const set = <K extends keyof OptParams>(key: K, value: OptParams[K]) => onParams({ ...params, [key]: value })
  const anyActive = states.some((s) => isActive(s.entry))
  const runnable = states.filter((s) => s.startLabel && !isActive(s.entry))
  const missing = states.filter((s) => !s.startLabel)

  return (
    <section aria-labelledby="opt-heading">
      <h2 id="opt-heading" className="text-sm font-semibold">
        Optimise
      </h2>
      <p className="mt-1 text-xs text-ink-muted">
        Starts from the start chosen under Districts (a real plan is used as it is, not the plan drawn before) and moves hexes between neighbouring districts, keeping every district in one
        piece. The search runs on the server, so it carries on if you close this tab.
      </p>

      <fieldset className="mt-2" disabled={anyActive}>
        <legend className="text-sm">Objective</legend>
        {OBJECTIVES.map((o) => (
          <label key={o.id} className="flex min-h-11 items-center gap-2 text-sm">
            <input
              type="radio"
              name={`${groupId}-objective`}
              checked={objective === o.id}
              onChange={() => onObjective(o.id)}
              className="size-4 accent-ink"
            />
            {o.alliance && <AllianceMark alliance={o.alliance} />}
            {o.label}
          </label>
        ))}
        {OBJECTIVES.find((o) => o.id === objective)?.hint && (
          <p className="text-xs text-ink-muted">{OBJECTIVES.find((o) => o.id === objective)!.hint}</p>
        )}
        {objective === 'fair' && (
          <label className="flex min-h-11 items-start gap-2 text-sm">
            <input
              type="checkbox"
              checked={params.fairMeanMedian ?? false}
              onChange={(e) => set('fairMeanMedian', e.target.checked)}
              className="mt-3 size-4 accent-ink"
            />
            <span className="py-2.5">
              Also minimise the mean-median difference
              <span className="block text-xs text-ink-muted">
                Adds the absolute difference between the median and the mean NDA share of the districts to what is
                minimised.
              </span>
            </span>
          </label>
        )}
      </fieldset>

      <details className="mt-1">
        <summary className="min-h-11 py-3 text-sm">Search settings</summary>
        <div className="flex flex-col gap-3 pb-2">
          <NumberSlider
            label="Steps"
            value={params.steps}
            min={10}
            max={200000}
            sliderMin={100}
            sliderMax={20000}
            step={100}
            onChange={(v) => set('steps', Math.round(v))}
          />
          <NumberSlider
            label="Time limit (minutes)"
            value={Math.round((params.timeLimitSeconds ?? 1800) / 60)}
            min={1}
            max={360}
            sliderMax={60}
            step={1}
            onChange={(v) => set('timeLimitSeconds', Math.round(v) * 60)}
          />
          <p className="-mt-2 text-xs text-ink-muted">
            A run that reaches the limit stops with the best plan so far and says so; it is not a failure.
          </p>
          <NumberSlider
            label="Temperature at the start"
            value={params.tempStart}
            min={0.0005}
            max={5}
            sliderMin={0.005}
            sliderMax={0.5}
            step={0.005}
            onChange={(v) => set('tempStart', v)}
          />
          <NumberSlider
            label="Temperature at the end"
            value={params.tempEnd}
            min={0.0001}
            max={5}
            sliderMin={0.0005}
            sliderMax={0.1}
            step={0.0005}
            onChange={(v) => set('tempEnd', v)}
          />
          <p className="-mt-2 text-xs text-ink-muted">
            A warm search accepts some worse plans to escape a poor one; a cold one only keeps gains. Temperature is in
            seats: 0.03 accepts losing a small part of a seat now and then.
          </p>
          <Choice
            label="Cooling"
            value={params.schedule}
            options={[
              ['geometric', 'Geometric (fast at first)'],
              ['linear', 'Linear'],
            ]}
            onChange={(v) => set('schedule', v)}
          />
          <NumberSlider
            label="Compactness weight"
            value={params.compactnessWeight}
            min={0}
            max={5}
            sliderMax={1}
            step={0.05}
            onChange={(v) => set('compactnessWeight', v)}
          />
          <Choice
            label="Compactness measure"
            value={params.compactness}
            options={[
              ['cut_edges', 'Cut edges (fewer is more compact)'],
              ['polsby_popper', 'Mean Polsby-Popper (higher is rounder)'],
            ]}
            onChange={(v) => set('compactness', v)}
          />
          <NumberSlider
            label="Seat sharpness (k)"
            value={params.k}
            min={0.001}
            max={1}
            sliderMax={0.1}
            step={0.001}
            onChange={(v) => set('k', v)}
          />
          <p className="-mt-2 text-xs text-ink-muted">
            A seat counts as a smooth step of the vote margin with this width, so a close seat is worth part of a seat
            and the search can see it coming. Keep it below the spread of district margins; in the default scenario
            those are within a point or two.
          </p>
          <Choice
            label="Move"
            value={params.proposal}
            options={[
              ['hybrid', 'Re-split districts, then move single hexes'],
              ['pair_recom', 'Re-split two neighbouring districts only'],
              ['recom', 'gerrychain ReCom'],
            ]}
            onChange={(v) => set('proposal', v)}
          />
          <p className="-mt-2 text-xs text-ink-muted">
            The first option also moves single hexes across district borders after each re-split, which is what lets the
            search use the whole population tolerance. It is switched off while reservation is a secondary objective.
          </p>
          <Choice
            label="Resolution"
            value={params.coarse ? 'coarse' : 'fine'}
            options={[
              ['fine', 'Full resolution throughout'],
              ['coarse', 'Coarse first, then full resolution'],
            ]}
            onChange={(v) => set('coarse', v === 'coarse')}
          />
          <p className="-mt-2 text-xs text-ink-muted">
            The second option spends the first half of the steps on hexes seven times as big (one resolution coarser),
            which makes each step several times cheaper, then projects the plan onto the full grid and spends the rest
            moving single hexes. It helps with large districts (Lok Sabha size). With fewer than 30 coarse hexes per
            district (assembly seats) it would cost seats, so the run stays at full resolution and says so.
          </p>
        </div>
      </details>

      <div className="mt-2 flex gap-2">
        <button
          type="button"
          onClick={onRun}
          disabled={runnable.length === 0}
          className="min-h-11 flex-1 rounded-ctl border border-ink bg-ink px-4 text-sm text-paper transition-colors hover:bg-ink/85 active:bg-ink/70 disabled:border-rule disabled:bg-transparent disabled:text-ink-muted disabled:hover:bg-transparent"
        >
          {states.length > 1 ? 'Run on both states' : 'Run'}
        </button>
        <button
          type="button"
          onClick={onCancel}
          disabled={!anyActive}
          className="min-h-11 shrink-0 rounded-ctl border border-ink px-4 text-sm transition-colors hover:bg-ink/10 active:bg-ink/20 disabled:border-rule disabled:text-ink-muted disabled:hover:bg-transparent"
        >
          Cancel
        </button>
      </div>
      {missing.length > 0 && (
        <p className="mt-1 text-xs text-ink-muted">
          {missing.map((s) => `${s.state.name}: ${s.startProblem}`).join(' ')}
        </p>
      )}
      <button
        type="button"
        onClick={onCompare}
        disabled={compareProblem !== null || comparing}
        className="mt-2 min-h-11 w-full rounded-ctl border border-ink px-4 text-sm transition-colors hover:bg-ink/10 active:bg-ink/20 disabled:border-rule disabled:text-ink-muted disabled:hover:bg-transparent"
      >
        {comparing ? 'Starting the compare…' : 'Compare three ways'}
      </button>
      <p className="mt-1 text-xs text-ink-muted">
        {compareProblem ??
          'Runs favour NDA, fair and favour INDIA together from the same start with these settings, and opens them side by side.'}
      </p>
      {compareError && (
        <p role="alert" className="mt-1 text-xs text-alert">
          {compareError}
        </p>
      )}

      <ul className="mt-2">
        {states.map((s) => (
          <StateRun key={s.state.code} {...s} />
        ))}
      </ul>
    </section>
  )
}

function Choice<T extends string>({
  label,
  value,
  options,
  onChange,
}: {
  label: string
  value: T
  options: [T, string][]
  onChange: (v: T) => void
}) {
  const id = useId()
  return (
    <div className="flex items-center justify-between gap-2">
      <label htmlFor={id} className="text-sm">
        {label}
      </label>
      <select
        id={id}
        value={value}
        onChange={(e) => onChange(e.target.value as T)}
        className="min-h-11 min-w-0 max-w-[60%] rounded-ctl border border-ink bg-paper px-2 text-sm"
      >
        {options.map(([v, text]) => (
          <option key={v} value={v}>
            {text}
          </option>
        ))}
      </select>
    </div>
  )
}

const CONNECTION = {
  connecting: 'Connecting to the live stream',
  reconnecting: 'Live stream lost; reconnecting',
  live: '',
  closed: '',
} as const

const total = (c: SeatCounts) => c.NDA + c.INDIA + c.tie

/** "153 of 403 (38.0%)": seats are always given with the total they are out of, since totals can differ. */
function share(c: SeatCounts, alliance: 'NDA' | 'INDIA'): string {
  return `${formatCount(c[alliance])} of ${formatCount(total(c))} (${plainPct(c[alliance] / total(c))})`
}

function StateRun({ state, startLabel, baseSeats, entry, cap, newSeats, onNewSeats }: OptStateControls) {
  const active = isActive(entry)
  const base = baseSeats
  const room = cap.status === 'ready' ? cap.cap.max_seats - base : null
  return (
    <li className="border-t border-rule py-3 text-sm">
      <div className="flex items-baseline gap-2">
        <span
          aria-hidden="true"
          className="size-3 shrink-0 translate-y-0.5 rounded-[2px]"
          style={{ backgroundColor: cssColor(colorOf(state.code)) }}
        />
        <span className="font-semibold">{state.name}</span>
        {entry && <span className="ml-auto text-xs text-ink-muted">{OBJECTIVES.find((o) => o.id === entry.objective)!.label}</span>}
      </div>

      {startLabel && (
        <div className="mt-2">
          <p className="text-xs text-ink-muted">Starts from: {startLabel}</p>
          <NumberSlider
            label="New seats"
            value={Math.min(newSeats, Math.max(room ?? newSeats, 0))}
            min={0}
            max={Math.max(room ?? newSeats, 0)}
            sliderMax={Math.min(Math.max(room ?? 0, 0), Math.max(base, 20))}
            step={1}
            onChange={(n) => onNewSeats(Math.round(n))}
            lockedReason={
              active
                ? 'Fixed while the search runs.'
                : room !== null && room <= 0
                  ? `No seats can be added: the limit is ${formatCount(cap.status === 'ready' ? cap.cap.max_seats : 0)} districts here.`
                  : undefined
            }
          />
          <p className="text-xs text-ink-muted">
            {newSeats > 0
              ? `The plan is redrawn with ${formatCount(base)} + ${formatCount(newSeats)} = ${formatCount(base + newSeats)} seats. The starting plan is shown first, then the plan with the new seats.`
              : `Adds districts before the search: the real count is ${formatCount(base)}, which stays as it is with 0.`}
            {room !== null && room > 0 ? ` Up to ${formatCount(room)} more.` : ''}
          </p>
        </div>
      )}

      {entry && <RunBlock state={state} entry={entry} active={active} />}
    </li>
  )
}

function RunBlock({ state, entry, active }: { state: StateInfo; entry: OptEntry; active: boolean }) {
  const h = entry.header
  const objective = OBJECTIVES.find((o) => o.id === entry.objective)!
  const target = objective.alliance
  const other = target === 'NDA' ? 'INDIA' : 'NDA'
  const fair = entry.objective === 'fair'
  const mmOn = fair && (h?.fair_mean_median ?? false)
  const start = entry.initialSeats
  // A restored run has no live header; its stored plan has the final counts.
  const now = h?.seats ?? entry.plan?.metrics.seats
  const best = h?.best_seats
  const repair = entry.repair ?? h?.repair
  const repaired = repair?.enabled && repair.feasible_step ? repair : null
  const tolerance = entry.plan?.tolerance ?? h?.tolerance
  const outside = entry.failing ?? h?.out_of_tolerance.length
  const stopped = entry.stoppedByTime || h?.stopped_by_time
  const sameTotal = now && start ? total(now) === total(start) : false
  const change = now && start && target ? now[target] / total(now) - start[target] / total(start) : null
  const egNow = h?.metrics?.efficiency_gap ?? entry.plan?.metrics.efficiency_gap
  const egStart = entry.base?.metrics.efficiency_gap
  const mmNow = h?.metrics?.mean_median ?? entry.plan?.metrics.mean_median
  const mmStart = entry.base?.metrics.mean_median
  return (
    <>
      {entry.noPlan && entry.status !== 'error' && entry.status !== 'failed' ? (
        <p role="status" className="mt-2 text-xs text-ink-muted">
          {entry.status === 'cancelled'
            ? 'Cancelled before a plan was made, so there is no plan to show.'
            : 'The run ended before a plan was made, so there is no plan to show.'}
        </p>
      ) : entry.status === 'error' || entry.status === 'failed' ? (
        <div role="alert" className="mt-2 rounded-ctl border border-alert p-3">
          <p className="font-semibold text-alert">{entry.status === 'error' ? 'Could not run the search' : 'The search failed'}</p>
          <p className="mt-1 break-words">{entry.error}</p>
        </div>
      ) : (
        <>
          <p role="status" className="mt-2 text-xs text-ink-muted">
            {entry.status === 'starting' || entry.status === 'queued'
              ? 'Waiting for the worker'
              : entry.status === 'cancelled'
                ? 'Cancelled; showing the best plan found'
                : stopped
                  ? 'Stopped at the time limit; showing the best plan found'
                  : entry.status === 'done'
                    ? 'Finished; showing the best plan found'
                  : h
                    ? `Step ${formatCount(h.step)} of ${formatCount(h.steps)}${
                        h.temperature !== undefined ? ` · temperature ${h.temperature.toPrecision(2)}` : ''
                      }`
                    : 'Starting'}
            {active && CONNECTION[entry.connection] ? ` · ${CONNECTION[entry.connection]}` : ''}
          </p>
          {active && h && h.steps > 0 && (
            <progress
              className="mt-1 block h-1.5 w-full accent-ink"
              max={h.steps}
              value={h.step}
              aria-label={`${state.name} search progress`}
            />
          )}

          {start && fair && (
            <dl className="mt-2 grid grid-cols-[1fr_auto] gap-x-3 gap-y-0.5">
              <dt>Efficiency gap now</dt>
              <dd className="text-right text-lg font-semibold tabular-nums">{egText(egNow)}</dd>
              <dt className="text-xs text-ink-muted">At the start</dt>
              <dd className="text-right text-xs text-ink-muted tabular-nums">{egText(egStart)}</dd>
              {repaired && repaired.feasible_efficiency_gap !== undefined && (
                <>
                  <dt className="text-xs text-ink-muted">When first within tolerance (step {formatCount(repaired.feasible_step!)})</dt>
                  <dd className="text-right text-xs text-ink-muted tabular-nums">{egText(repaired.feasible_efficiency_gap)}</dd>
                </>
              )}
              {h?.best_efficiency_gap !== undefined && (
                <>
                  <dt className="text-xs text-ink-muted">Best so far (smallest gap{mmOn ? ' plus mean-median' : ''})</dt>
                  <dd className="text-right text-xs text-ink-muted tabular-nums">{egText(h.best_efficiency_gap)}</dd>
                </>
              )}
              {mmOn && (
                <>
                  <dt>Mean-median difference now</dt>
                  <dd className="text-right tabular-nums">{egText(mmNow)}</dd>
                  <dt className="text-xs text-ink-muted">At the start</dt>
                  <dd className="text-right text-xs text-ink-muted tabular-nums">{egText(mmStart)}</dd>
                  {h?.best_mean_median !== undefined && (
                    <>
                      <dt className="text-xs text-ink-muted">Best so far</dt>
                      <dd className="text-right text-xs text-ink-muted tabular-nums">{egText(h.best_mean_median)}</dd>
                    </>
                  )}
                </>
              )}
              {now && (['NDA', 'INDIA'] as const).map((a) => (
                <div key={a} className="contents">
                  <dt>
                    <AllianceMark alliance={a} /> {a} seats now
                  </dt>
                  <dd className="text-right tabular-nums">{share(now, a)}</dd>
                  <dt className="text-xs text-ink-muted">At the start</dt>
                  <dd className="text-right text-xs text-ink-muted tabular-nums">{share(start, a)}</dd>
                </div>
              ))}
              {h?.best_objective_value !== undefined && (
                <>
                  <dt className="text-xs text-ink-muted">Best score (higher is better, in seats)</dt>
                  <dd className="text-right text-xs text-ink-muted tabular-nums">{h.best_objective_value.toFixed(3)}</dd>
                </>
              )}
            </dl>
          )}
          {start && target && (
            <dl className="mt-2 grid grid-cols-[1fr_auto] gap-x-3 gap-y-0.5">
              <dt>
                <AllianceMark alliance={target} /> {target} seats now
              </dt>
              <dd className="text-right text-lg font-semibold tabular-nums">
                {share(now ?? start, target)}
              </dd>
              <dt className="text-xs text-ink-muted">At the start</dt>
              <dd className="text-right text-xs text-ink-muted tabular-nums">{share(start, target)}</dd>
              {change !== null && change !== 0 && (
                <>
                  <dt className="text-xs text-ink-muted">Change in share</dt>
                  <dd className="text-right text-xs text-ink-muted tabular-nums">
                    {change > 0 ? '+' : '\u2212'}
                    {Math.abs(change * 100).toFixed(1)} points
                    {sameTotal && now && start ? ` (${now[target] - start[target] > 0 ? '+' : '\u2212'}${Math.abs(now[target] - start[target])} seats)` : ''}
                  </dd>
                </>
              )}
              {repaired && repaired.feasible_seats && (
                <>
                  <dt className="text-xs text-ink-muted">When first within tolerance (step {formatCount(repaired.feasible_step!)})</dt>
                  <dd className="text-right text-xs text-ink-muted tabular-nums">{share(repaired.feasible_seats, target)}</dd>
                </>
              )}
              {best && (
                <>
                  <dt className="text-xs text-ink-muted">Best so far</dt>
                  <dd className="text-right text-xs text-ink-muted tabular-nums">{share(best, target)}</dd>
                </>
              )}
              {now && (
                <>
                  <dt className="text-xs text-ink-muted">{other} seats now</dt>
                  <dd className="text-right text-xs text-ink-muted tabular-nums">{share(now, other)}</dd>
                </>
              )}
            </dl>
          )}

          {repair?.start_compactness && (
            <ShapeLine
              start={repair.start_compactness}
              repaired={repaired ? repair?.feasible_compactness : null}
              now={h?.metrics?.compactness ?? entry.plan?.metrics.compactness}
            />
          )}

          {h && active && h.out_of_tolerance.length > 0 && (
            <p className="mt-1 text-xs text-ink-muted">
              {formatCount(h.out_of_tolerance.length)} {h.out_of_tolerance.length === 1 ? 'district is' : 'districts are'} still
              outside the population tolerance; the first part of the run moves population between districts until
              they are all inside.
            </p>
          )}
          {!active && entry.plan && entry.feasible !== undefined && entry.feasible !== null && (
            <p
              role={entry.feasible ? 'status' : 'alert'}
              className={`mt-2 rounded-ctl border p-2 text-sm font-semibold ${entry.feasible ? 'border-rule' : 'border-alert'}`}
            >
              {entry.feasible
                ? `Within tolerance${tolerance !== undefined ? ` (\u00b1${(tolerance * 100).toFixed(0)}%)` : ''}`
                : `${formatCount(outside ?? 0)} ${outside === 1 ? 'district' : 'districts'} outside tolerance${tolerance !== undefined ? ` (\u00b1${(tolerance * 100).toFixed(0)}%)` : ''}`}
            </p>
          )}
          {!active && entry.coarse?.used && (
            <p className="mt-1 text-xs text-ink-muted">
              Coarse first: {formatCount(entry.coarse.coarse_steps ?? 0)} steps on {formatCount(entry.coarse.coarse_cells ?? 0)} coarse
              cells ({entry.coarse.coarse_seconds}s), then {formatCount(entry.coarse.fine_steps ?? 0)} at full resolution.
            </p>
          )}
          {!active && entry.note && <p className="mt-1 text-xs text-ink-muted">{entry.note}</p>}
          {entry.error && <p className="mt-1 text-xs text-alert">{entry.error}</p>}
        </>
      )}
    </>
  )
}

type Shape = { cut_edges: number; mean_polsby_popper: number }

/** Shapes at the start, when first inside the tolerance and now, so a gain in seats is not paid for silently in ragged districts. */
function ShapeLine({ start, repaired, now }: { start: Shape; repaired?: Shape | null; now?: Shape | null }) {
  const text = (s: Shape) => `${formatCount(s.cut_edges)} cut edges, roundness ${s.mean_polsby_popper.toFixed(3)}`
  return (
    <p className="mt-1 text-xs text-ink-muted">
      Shapes (cut edges fewer is tighter; roundness is mean Polsby-Popper, higher is rounder): start {text(start)}
      {repaired ? `; within tolerance ${text(repaired)}` : ''}
      {now ? `; now ${text(now)}` : ''}.
    </p>
  )
}
