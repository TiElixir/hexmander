import type { GroupParams, Limits } from '../lib/params'
import { effectiveShare, shareSum } from '../lib/params'
import NumberSlider from './NumberSlider'

interface Props {
  names: string[]
  groups: Record<string, GroupParams>
  limits: Limits['group']
  onChange: (name: string, patch: Partial<GroupParams>) => void
}

const pct = (v: number, digits = 1) => `${(v * 100).toFixed(digits)}%`

export default function GroupEditor({ names, groups, limits, onChange }: Props) {
  const sum = shareSum(groups)
  const normalised = Math.abs(sum - 1) > 1e-9

  return (
    <details className="border-t border-rule pt-2">
      <summary className="flex min-h-11 items-center justify-between gap-2 text-sm font-semibold">
        <span>Social groups ({names.length})</span>
        <span className={`text-xs font-normal ${normalised ? 'text-alert' : 'text-ink-muted'}`}>
          shares sum to {pct(sum, 0)}
        </span>
      </summary>
      <p className="mt-1 text-xs text-ink-muted">
        {sum > 0
          ? normalised
            ? `Shares are normalised: each is divided by their sum (${sum.toFixed(3)}), so the effective shares add up to 100%.`
            : 'Shares add up to 100%.'
          : 'All shares are zero. Give at least one group a positive share.'}{' '}
        Default values are placeholders, not facts about any community.
      </p>
      <ul className="mt-2">
        {names.map((name) => {
          const g = groups[name]
          if (!g) return null
          return (
            <li key={name} className="border-t border-rule">
              <details>
                <summary className="flex min-h-11 items-center justify-between gap-2 text-sm">
                  <span className="font-medium">{name}</span>
                  <span className="text-xs text-ink-muted tabular-nums">
                    {pct(effectiveShare(groups, name))} · NDA {pct(g.p_nda, 0)} · turnout {pct(g.turnout, 0)}
                  </span>
                </summary>
                <div className="grid grid-cols-1 gap-2 pb-3">
                  <NumberSlider label="Share" value={g.share} min={limits.share[0]} max={limits.share[1]} step={0.01} onChange={(share) => onChange(name, { share })} />
                  <NumberSlider label="Clumping" value={g.clumping} min={limits.clumping[0]} max={limits.clumping[1]} step={0.05} onChange={(clumping) => onChange(name, { clumping })} />
                  <NumberSlider label="P(vote NDA)" value={g.p_nda} min={limits.p_nda[0]} max={limits.p_nda[1]} step={0.01} onChange={(p_nda) => onChange(name, { p_nda })} />
                  <p className="-mt-1 text-xs text-ink-muted tabular-nums">P(vote INDIA) = {(1 - g.p_nda).toFixed(2)}</p>
                  <NumberSlider label="Turnout" value={g.turnout} min={limits.turnout[0]} max={limits.turnout[1]} step={0.01} onChange={(turnout) => onChange(name, { turnout })} />
                </div>
              </details>
            </li>
          )
        })}
      </ul>
    </details>
  )
}
