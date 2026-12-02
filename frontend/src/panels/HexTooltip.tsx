import { colorOf, cssColor } from '../lib/colors'
import { formatCount } from '../lib/format'
import type { BaselinePlan } from '../api/client'
import type { HoverInfo } from '../map/layers'
import { signedPct } from '../lib/format'
import type { Plan } from '../state/useRuns'
import type { ScenarioData } from '../state/useScenarios'

interface Props {
  hover: HoverInfo
  stateName: string
  data: ScenarioData | undefined
  plan: Plan | undefined
  /** The real plan behind `plan`, which gives its districts their names. */
  baseline: BaselinePlan | undefined
  stale: boolean
}

const n = (v: number) => formatCount(Math.round(v))

export default function HexTooltip({ hover, stateName, data, plan, baseline, stale }: Props) {
  const i = hover.index
  const usable = data !== undefined && i < data.n
  const expected = data?.meta.votes.mode !== 'binomial'

  return (
    <>
      <p className="font-mono">{hover.hexId}</p>
      <p>
        idx {formatCount(i)} ·{' '}
        <span
          aria-hidden="true"
          className="mr-1 inline-block size-2.5 rounded-[2px] align-baseline"
          style={{ backgroundColor: cssColor(colorOf(hover.state)) }}
        />
        {stateName}
      </p>
      {plan && <DistrictBlock plan={plan} baseline={baseline} index={i} />}
      {usable && (
        <>
          <p className="mt-1.5 border-t border-paper/30 pt-1.5">
            Population <span className="tabular-nums">{n(data.total[i]!)}</span>
          </p>
          <table className="mt-0.5 w-full">
            <caption className="sr-only">Population by group</caption>
            <tbody>
              {data.groups.map((name, g) => (
                <tr key={name}>
                  <th scope="row" className="pr-3 text-left font-normal">
                    {name}
                  </th>
                  <td className="text-right tabular-nums">{n(data.population[g]![i]!)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="mt-1.5 border-t border-paper/30 pt-1.5">
            {expected ? 'Expected votes' : 'Votes (binomial draw)'}
          </p>
          <p className="flex justify-between gap-4 tabular-nums">
            <span>NDA {n(data.nda[i]!)}</span>
            <span>INDIA {n(data.india[i]!)}</span>
          </p>
          {stale && <p className="mt-1 text-xs opacity-80">Previous parameters; updating.</p>}
        </>
      )}
    </>
  )
}

/** A district's name: the real one if it has it, else its number. Added districts are "New seat k" so they never pass for real ones. */
function districtLabel(plan: Plan, baseline: BaselinePlan | undefined, d: number): string {
  const base = plan.baseSeats ?? plan.seats
  if (d >= base) return `New seat ${d - base + 1}`
  return baseline?.names[d]?.name ?? `District ${d + 1}`
}

function DistrictBlock({ plan, baseline, index }: { plan: Plan; baseline: BaselinePlan | undefined; index: number }) {
  const d = plan.assignment[index]
  if (d === undefined) return null
  const f = plan.metrics.districts
  const margin = f.margin[d]!
  const winner = f.winner[d]!
  const base = plan.baseSeats ?? plan.seats
  const added = d >= base
  const parent = added ? plan.parents?.[d - base] : undefined
  const name = added ? undefined : baseline?.names[d]
  const kept = plan.keptArea?.[d]
  const reserved = plan.metrics.reserved?.seats.find((r) => r.district === d)
  return (
    <div className="mt-1.5 border-t border-paper/30 pt-1.5">
      <p className="font-semibold">
        {added
          ? `New seat ${d - base + 1} of ${plan.seats}`
          : name
            ? name.name
            : `District ${d + 1} of ${plan.seats}`}
      </p>
      {added && parent !== undefined && <p>New seat, split from {districtLabel(plan, baseline, parent)}</p>}
      {name && baseline && (
        <p>
          {baseline.level === 'AC' ? 'Assembly constituency' : 'Lok Sabha constituency'} {name.number} of {base}
          {name.reserved ? `, filed as reserved ${name.reserved} in the source data` : ''}
          {name.pc_name ? ` · in ${name.pc_name} Lok Sabha seat` : ''}
        </p>
      )}
      <p>
        {winner === 'tie' ? 'Tied' : `${winner} ahead by ${(Math.abs(margin) * 100).toFixed(1)}%`}
      </p>
      <p className="flex justify-between gap-4 tabular-nums">
        <span>NDA {n(f.nda[d]!)}</span>
        <span>INDIA {n(f.india[d]!)}</span>
      </p>
      <p className="tabular-nums">
        Population {n(f.population[d]!)} ({signedPct(f.deviation[d]!)} of equal)
      </p>
      {reserved && (
        <p className="font-semibold">
          Reserved seat for {reserved.kind} (simulated), {reserved.kind} share {(reserved.share * 100).toFixed(1)}%
        </p>
      )}
      {typeof kept === 'number' && <p className="tabular-nums">Keeps {(kept * 100).toFixed(0)}% of its starting area</p>}
    </div>
  )
}
