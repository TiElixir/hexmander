import type { BaselinePlan, StateInfo } from '../api/client'
import { colorOf, cssColor } from '../lib/colors'
import { formatCount, plainPct, signedPct } from '../lib/format'
import { INDIA_FLAT, NDA_FLAT } from '../lib/plan'
import type { Plan } from '../state/useRuns'
import SeatsVotesChart from './SeatsVotesChart'

interface Props {
  shown: StateInfo[]
  plans: Record<string, Plan | undefined>
  /** The stored real plan behind each state's current plan, when it started from one. */
  baselines: Record<string, BaselinePlan | undefined>
}

/** A district this far from the equal share is counted as off in the real-plan note. */
const FAR = 0.1

const KIND = { AC: 'assembly constituencies', PC: 'Lok Sabha seats' } as const

/** Square for NDA, diamond for INDIA, so the two never rest on colour alone. */
export function AllianceMark({ alliance }: { alliance: 'NDA' | 'INDIA' }) {
  return (
    <span
      aria-hidden="true"
      className={`inline-block size-3 align-baseline ${alliance === 'INDIA' ? 'rotate-45 scale-90' : ''}`}
      style={{ backgroundColor: alliance === 'NDA' ? NDA_FLAT : INDIA_FLAT }}
    />
  )
}

/** A signed efficiency gap with the side it favours, in words. */
export function egText(eg: number | null | undefined): string {
  if (eg === null || eg === undefined) return 'n/a'
  return egTextOf(eg)
}

function egTextOf(eg: number | null): string {
  if (eg === null) return 'n/a'
  if (Math.abs(eg) < 0.005) return `${signedPct(eg)} (no clear advantage)`
  return `${signedPct(eg)} (favours ${eg > 0 ? 'NDA' : 'INDIA'})`
}

export default function PlanMetrics({ shown, plans, baselines }: Props) {
  const withPlan = shown.filter((s) => plans[s.code])
  if (withPlan.length === 0) return null
  return (
    <section aria-labelledby="metrics-heading">
      <h2 id="metrics-heading" className="text-sm font-semibold">
        Plan result
      </h2>
      <ul className="mt-2">
        {withPlan.map((s) => (
          <PlanRow key={s.code} state={s} plan={plans[s.code]!} baseline={baselines[s.code]} />
        ))}
      </ul>
    </section>
  )
}

function PlanRow({ state, plan, baseline }: { state: StateInfo; plan: Plan; baseline: BaselinePlan | undefined }) {
  const m = plan.metrics
  const total = plan.seats
  const share = (n: number) => plainPct(total > 0 ? n / total : null)
  const tol = plan.tolerance
  const real = plan.baseline
  const added = plan.baseSeats !== undefined ? plan.seats - plan.baseSeats : 0
  const far = m.districts.deviation.filter((d) => Math.abs(d) > FAR).length
  return (
    <li className="border-t border-rule py-3 text-sm">
      <div className="flex items-baseline gap-2">
        <span
          aria-hidden="true"
          className="size-3 shrink-0 translate-y-0.5 rounded-[2px]"
          style={{ backgroundColor: cssColor(colorOf(state.code)) }}
        />
        <span>{state.name}</span>
        <span className="ml-auto text-ink-muted">
          {added > 0
            ? `${formatCount(plan.seats - added)} ${real ? `real ${KIND[real.level]}` : 'districts'} + ${formatCount(added)} new`
            : `${formatCount(plan.seats)} ${real ? `real ${KIND[real.level]}` : 'districts'}`}
        </span>
      </div>

      <p
        className="mt-2 flex flex-wrap items-baseline justify-center gap-x-3 text-center text-2xl font-semibold tabular-nums"
        aria-label={`Seats: NDA ${m.seats.NDA}, INDIA ${m.seats.INDIA}${m.seats.tie ? `, tied ${m.seats.tie}` : ''}`}
      >
        <span aria-hidden="true">
          <AllianceMark alliance="NDA" /> NDA {m.seats.NDA} &ndash; {m.seats.INDIA} INDIA <AllianceMark alliance="INDIA" />
        </span>
      </p>
      {m.seats.tie > 0 && <p className="text-center text-xs text-ink-muted">{m.seats.tie} tied, counted for neither.</p>}

      <div aria-hidden="true" className="mx-auto mt-2 flex h-2 w-full gap-0.5">
        <span style={{ flex: m.seats.NDA, backgroundColor: NDA_FLAT }} />
        <span style={{ flex: m.seats.tie, backgroundColor: '#8a8f95' }} />
        <span style={{ flex: m.seats.INDIA, backgroundColor: INDIA_FLAT }} />
      </div>

      <table className="mt-3 w-full text-left">
        <caption className="sr-only">Votes and seats by alliance</caption>
        <thead className="text-xs text-ink-muted">
          <tr>
            <th scope="col" className="pb-1 font-normal">
              Alliance
            </th>
            <th scope="col" className="pb-1 text-right font-normal">
              Votes
            </th>
            <th scope="col" className="pb-1 text-right font-normal">
              Seats
            </th>
          </tr>
        </thead>
        <tbody>
          {(['NDA', 'INDIA'] as const).map((a) => (
            <tr key={a} className="border-t border-rule">
              <th scope="row" className="py-1 font-normal">
                <AllianceMark alliance={a} /> {a}
              </th>
              <td className="py-1 text-right tabular-nums">{plainPct(m.vote_share[a])}</td>
              <td className="py-1 text-right tabular-nums">
                {m.seats[a]} ({share(m.seats[a])})
              </td>
            </tr>
          ))}
        </tbody>
      </table>

      <dl className="mt-2 grid grid-cols-[1fr_auto] gap-x-3 gap-y-0.5">
        <dt>Population deviation</dt>
        <dd className="text-right tabular-nums">
          {signedPct(m.population.min_deviation)} to {signedPct(m.population.max_deviation)}
        </dd>
        <dt className="text-xs text-ink-muted">Limit</dt>
        <dd className="text-right text-xs text-ink-muted tabular-nums">
          {tol === null ? 'none for real borders' : <>&plusmn;{(tol * 100).toFixed(1)}%</>}
        </dd>
        <dt>Competitive seats (margin under 5%)</dt>
        <dd className="text-right tabular-nums">{m.competitive_seats}</dd>
        <dt>Efficiency gap</dt>
        <dd className="text-right tabular-nums">{egText(m.efficiency_gap)}</dd>
        {m.mean_median !== undefined && (
          <>
            <dt>Mean-median difference</dt>
            <dd className="text-right tabular-nums">{egText(m.mean_median)}</dd>
          </>
        )}
        {m.compactness && (
          <>
            <dt>Compactness ({m.compactness.kind === 'cut_edges' ? 'cut edges, fewer is tighter' : 'mean Polsby-Popper, higher is rounder'})</dt>
            <dd className="text-right tabular-nums">
              {m.compactness.kind === 'cut_edges' ? formatCount(m.compactness.cut_edges) : m.compactness.mean_polsby_popper.toFixed(3)}
            </dd>
            <dt className="text-xs text-ink-muted">{m.compactness.kind === 'cut_edges' ? 'Mean Polsby-Popper' : 'Cut edges'}</dt>
            <dd className="text-right text-xs text-ink-muted tabular-nums">
              {m.compactness.kind === 'cut_edges' ? m.compactness.mean_polsby_popper.toFixed(3) : formatCount(m.compactness.cut_edges)}
            </dd>
          </>
        )}
      </dl>
      <p className="mt-1 text-xs text-ink-muted">
        Positive efficiency gap and mean-median favour NDA, negative favour INDIA.
      </p>
      {m.reserved && <ReservedList plan={plan} baseline={baseline} />}
      {m.seats_votes && <SeatsVotesChart curve={m.seats_votes} state={state.name} />}
      {real && !plan.keptArea ? (
        <>
          <p className="mt-2 rounded-ctl border border-rule p-2 text-xs">
            {formatCount(far)} of {formatCount(plan.seats)} districts are more than {FAR * 100}% from the equal population
            share. Real constituencies are not drawn to equal population on this synthetic map, so a large deviation is
            what the real borders give; it is not a failed plan.
          </p>
          <ProjectionLog baseline={baseline} kind={real.level} />
        </>
      ) : plan.keptArea ? (
        <p className="mt-1 text-xs text-ink-muted">
          Redrawn from the initial plan by the search. Efficiency gap is the net share of votes wasted; positive favours
          NDA.
        </p>
      ) : (
        <p className="mt-1 text-xs text-ink-muted">
          Drawn in {m.plan.seconds.toFixed(1)} s{m.plan.attempts > 1 ? `, ${m.plan.attempts} attempts` : ''}. Efficiency
          gap is the net share of votes wasted; positive favours NDA.
        </p>
      )}
    </li>
  )
}

/** Names a district: its real name when the plan is a real one, else its number. A new seat is never given a real name. */
function districtName(plan: Plan, baseline: BaselinePlan | undefined, d: number): string {
  const base = plan.baseSeats ?? plan.seats
  if (d >= base) return `New seat ${d - base + 1}`
  const real = baseline?.names[d]
  return real ? `${real.name} (${d + 1})` : `District ${d + 1}`
}

const GROUP = { SC: 'Scheduled Castes', ST: 'Scheduled Tribes' } as const

function ReservedList({ plan, baseline }: { plan: Plan; baseline: BaselinePlan | undefined }) {
  const r = plan.metrics.reserved
  if (!r) return null
  const short = r.shortfall.SC + r.shortfall.ST
  return (
    <details className="mt-2 text-xs">
      <summary className="min-h-11 py-3 text-sm">
        Reserved seats (simulated): {r.counts.SC} SC, {r.counts.ST} ST of {formatCount(plan.seats)}
      </summary>
      <p className="text-ink-muted">
        Simulated from the synthetic SC and ST shares ({(r.sc_fraction * 100).toFixed(1)}% and {(r.st_fraction * 100).toFixed(1)}%
        of the seats, rounded to whole seats). Not the legal reservation{baseline ? ', which is different for the real constituencies' : ''}.
        {short > 0 ? ` ${short} could not be filled: no other district has any people of that group.` : ''}
      </p>
      {r.seats.length === 0 ? (
        <p className="mt-1">No seats are reserved.</p>
      ) : (
        <table className="mt-1 w-full text-left">
          <caption className="sr-only">Reserved seats, simulated</caption>
          <thead className="text-ink-muted">
            <tr>
              <th scope="col" className="pb-1 font-normal">District</th>
              <th scope="col" className="pb-1 font-normal">For</th>
              <th scope="col" className="pb-1 text-right font-normal">Group share</th>
            </tr>
          </thead>
          <tbody>
            {r.seats.map((seat) => (
              <tr key={`${seat.kind}-${seat.district}`} className="border-t border-rule">
                <th scope="row" className="py-0.5 font-normal">{districtName(plan, baseline, seat.district)}</th>
                <td className="py-0.5" title={GROUP[seat.kind]}>{seat.kind}</td>
                <td className="py-0.5 text-right tabular-nums">{(seat.share * 100).toFixed(1)}%</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </details>
  )
}

function ProjectionLog({ baseline, kind }: { baseline: BaselinePlan | undefined; kind: 'AC' | 'PC' }) {
  if (!baseline) return null
  const l = baseline.log
  const rows: [string, number | undefined][] =
    kind === 'AC'
      ? [
          ['Hexes whose centre is inside a constituency', l.contained],
          ['Hexes outside all of them, given to the nearest', l.uncovered],
          ['Cut-off pieces merged into a neighbour', l.fragments],
          ['Constituencies with no hex that were given one', l.rescued?.length],
        ]
      : [['Cut-off pieces merged into a neighbour', l.fragments]]
  return (
    <details className="mt-2 text-xs">
      <summary className="min-h-11 py-3">
        How the real borders were put on the hexes: {formatCount(l.reassigned)} of {formatCount(l.hexes)} hexes reassigned
      </summary>
      <dl className="grid grid-cols-[1fr_auto] gap-x-3 gap-y-0.5">
        {rows.map(([label, n]) => (
          <div key={label} className="contents">
            <dt>{label}</dt>
            <dd className="text-right tabular-nums">{formatCount(n ?? 0)}</dd>
          </div>
        ))}
        <dt>Hexes moved by merging or by giving a hex</dt>
        <dd className="text-right tabular-nums">{formatCount(l.reassigned)}</dd>
      </dl>
      <p className="mt-1 text-ink-muted">
        {kind === 'AC'
          ? 'Hexes outside every constituency are not counted as reassigned; they are placed once, by distance to the polygon.'
          : 'Lok Sabha seats are the union of their assembly constituencies, then cut-off pieces are merged.'}{' '}
        Source: {baseline.source}.
      </p>
    </details>
  )
}
