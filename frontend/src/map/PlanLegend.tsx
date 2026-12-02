import { AllianceMark } from '../panels/PlanMetrics'
import { divergingGradientCss, MARGIN_FULL, WINNER_FULL, TIE_FLAT } from '../lib/plan'
import type { PlanMode } from '../lib/plan'

const pct = (v: number) => `${Math.round(v * 100)}%`

const DASH_SC = '11 6'
const DASH_ST = '2.5 6'

/** The key to the reserved-seat outlines: line samples, so the two groups differ by pattern and by name. */
export function ReservedKey() {
  return (
    <div className="mt-1 border-t border-rule pt-1" role="group" aria-label="Reserved seats, simulated">
      <p className="font-semibold">Reserved seats (simulated)</p>
      <ul className="flex flex-col gap-1">
        {([['SC', DASH_SC, 'long dashes'], ['ST', DASH_ST, 'dots']] as const).map(([name, dash, what]) => (
          <li key={name} className="flex items-center gap-2">
            <svg width="40" height="10" aria-hidden="true">
              <line x1="1" x2="39" y1="5" y2="5" stroke="#fff" strokeWidth="6" />
              <line x1="1" x2="39" y1="5" y2="5" stroke="#1c2024" strokeWidth="3" strokeDasharray={dash} />
            </svg>
            Reserved for {name} ({what})
          </li>
        ))}
        <li className="text-ink-muted">Worked out from the synthetic SC and ST shares; not the legal reservation.</li>
      </ul>
    </div>
  )
}

/** The reserved key alone, when the overlay is on over a layer that has no plan legend; `beside` sits it next to a density legend. */
export function ReservedLegend({ beside }: { beside: boolean }) {
  return (
    <figure className={`absolute bottom-7 ${beside ? 'left-[17.5rem]' : 'left-3'} z-10 w-64 max-w-[calc(100%-1.5rem)] rounded-ctl border border-rule bg-paper px-3 py-2 text-xs shadow-sm`}>
      <ReservedKey />
      <p className="mt-1 font-semibold">Synthetic data — not real demographics or results.</p>
    </figure>
  )
}

export default function PlanLegend({ mode, reserved }: { mode: PlanMode; reserved: boolean }) {
  return (
    <figure
      className="absolute bottom-7 left-3 z-10 w-64 max-w-[calc(100%-1.5rem)] rounded-ctl border border-rule bg-paper px-3 py-2 text-xs shadow-sm"
      aria-label={mode === 'winner' ? 'District winner' : 'Winning margin'}
    >
      <figcaption className="text-sm font-semibold">{mode === 'winner' ? 'District winner' : 'Winning margin'}</figcaption>
      {mode === 'winner' ? (
        <ul className="mt-1 flex flex-col gap-1">
          <li>
            <AllianceMark alliance="NDA" /> NDA won (saffron)
          </li>
          <li>
            <AllianceMark alliance="INDIA" /> INDIA won (blue)
          </li>
          <li>
            <span aria-hidden="true" className="inline-block size-3 align-baseline" style={{ backgroundColor: TIE_FLAT }} /> Tied
          </li>
          <li className="text-ink-muted">Darker means a larger margin; darkest at {pct(WINNER_FULL)} or more.</li>
        </ul>
      ) : (
        <>
          <p className="text-ink-muted">Share of the district&rsquo;s votes between the two alliances</p>
          <div aria-hidden="true" className="mx-1 mt-2">
            <div className="h-3 w-full rounded-[2px] border border-ink/30" style={{ background: divergingGradientCss() }} />
            <div className="mt-0.5 flex justify-between tabular-nums">
              <span>{pct(MARGIN_FULL)}</span>
              <span>0</span>
              <span>{pct(MARGIN_FULL)}</span>
            </div>
            <div className="flex justify-between font-semibold">
              <span>
                <AllianceMark alliance="INDIA" /> INDIA ahead
              </span>
              <span>
                NDA ahead <AllianceMark alliance="NDA" />
              </span>
            </div>
          </div>
          <p className="mt-1 text-ink-muted">Darkest shade at {pct(MARGIN_FULL)} or more; grey is an even split.</p>
        </>
      )}
      {reserved && <ReservedKey />}
      <p className="mt-1 font-semibold">Synthetic data — not real demographics or results.</p>
    </figure>
  )
}
