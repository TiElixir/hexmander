import { formatCount } from '../lib/format'
import { rampGradientCss, ticksFor } from '../lib/ramp'
import type { Legend as LegendInfo } from '../state/useLayerView'

export default function Legend({ legend }: { legend: LegendInfo }) {
  const ticks = ticksFor(legend.domain)
  const lo = formatCount(Math.round(legend.domain.lo))
  const hi = formatCount(Math.round(legend.domain.hi))
  const summary = `${legend.title}, ${legend.unit}, logarithmic scale from ${lo} (lightest) to ${hi} (darkest).`

  return (
    <figure
      className="absolute bottom-7 left-3 z-10 w-64 max-w-[calc(100%-1.5rem)] rounded-ctl border border-rule bg-paper px-3 py-2 text-xs shadow-sm"
      aria-label={summary}
    >
      <figcaption className="font-semibold text-sm">
        {legend.title}
        <span className="block font-normal text-ink-muted">
          {legend.unit}, log scale
        </span>
      </figcaption>
      <div aria-hidden="true" className="mx-4 mt-2">
        <div className="h-3 w-full rounded-[2px] border border-ink/30" style={{ background: rampGradientCss() }} />
        <div className="relative mt-0.5 h-8">
          {ticks.map((t) => (
            <span
              key={t.value}
              className="absolute top-0 flex -translate-x-1/2 flex-col items-center tabular-nums"
              style={{ left: `${(t.at * 100).toFixed(2)}%` }}
            >
              <span className="h-1.5 w-px bg-ink" />
              {formatCount(t.value)}
            </span>
          ))}
        </div>
      </div>
      <p className="text-ink-muted">
        Lightest shade: {lo} or fewer. Darkest: {hi} or more.
      </p>
      <p className="mt-1 font-semibold">Synthetic data — not real demographics or results.</p>
    </figure>
  )
}
