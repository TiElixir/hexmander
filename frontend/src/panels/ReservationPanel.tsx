import { useId } from 'react'
import type { ReservationShares } from '../api/client'
import NumberSlider from './NumberSlider'

interface Props {
  reservation: ReservationShares
  onReservation: (r: ReservationShares) => void
  asObjective: boolean
  onAsObjective: (on: boolean) => void
  weight: number
  onWeight: (w: number) => void
}

/**
 * Simulated reservation: what share of the seats is set aside for SC and for ST. It applies to every plan drawn or
 * optimised from here on, and does not change who votes. The real reservation is fixed by law and is not this.
 */
export default function ReservationPanel({ reservation, onReservation, asObjective, onAsObjective, weight, onWeight }: Props) {
  const checkId = useId()
  const sc = Number((reservation.sc * 100).toFixed(2))
  const st = Number((reservation.st * 100).toFixed(2))
  return (
    <section aria-labelledby="reservation-heading">
      <h2 id="reservation-heading" className="text-sm font-semibold">
        Reserved seats (simulated)
      </h2>
      <p className="mt-1 text-xs text-ink-muted">
        Set aside a share of the seats of every plan. The districts with the largest SC share are reserved for SC, then
        the largest ST share among the rest for ST. Counts are rounded to the nearest whole seat, halves up. This is
        worked out from the synthetic shares and is not the legal reservation. It changes nothing about who votes.
      </p>
      <div className="mt-2 flex flex-col gap-3">
        <NumberSlider
          label="Reserved for SC"
          unit="% of seats"
          value={sc}
          min={0}
          max={Number((100 - st).toFixed(2))}
          sliderMax={Math.min(50, Number((100 - st).toFixed(2)))}
          step={1}
          onChange={(v) => onReservation({ ...reservation, sc: v / 100 })}
        />
        <NumberSlider
          label="Reserved for ST"
          unit="% of seats"
          value={st}
          min={0}
          max={Number((100 - sc).toFixed(2))}
          sliderMax={Math.min(25, Number((100 - sc).toFixed(2)))}
          step={0.5}
          onChange={(v) => onReservation({ ...reservation, st: v / 100 })}
        />
        <p className="-mt-2 text-xs text-ink-muted">
          0% reserves none. The seats added up cannot pass 100%. A group with no population in a district never gets it
          reserved.
        </p>
        <label htmlFor={checkId} className="flex min-h-11 items-start gap-2 text-sm">
          <input
            id={checkId}
            type="checkbox"
            checked={asObjective}
            onChange={(e) => onAsObjective(e.target.checked)}
            className="mt-3 size-4 accent-ink"
          />
          <span className="py-2.5">
            Also reward the search when reserved seats sit where their group is largest
            <span className="block text-xs text-ink-muted">
              Off by default. Optimiser only: adds the weight below times the SC share of the SC seats plus the ST share
              of the ST seats, measured from the start, to the score.
            </span>
          </span>
        </label>
        {asObjective && (
          <NumberSlider label="Weight (seats per unit of share)" value={weight} min={0} max={100} sliderMax={10} step={0.1} onChange={onWeight} />
        )}
      </div>
    </section>
  )
}
