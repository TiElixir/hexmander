import type { StateInfo } from '../api/client'
import { colorOf, cssColor } from '../lib/colors'
import { formatCount } from '../lib/format'
import type { ScenarioEntry } from '../state/useScenarios'

interface Props {
  shown: StateInfo[]
  entries: Record<string, ScenarioEntry>
  settling: boolean
  onRetry: () => void
}

const pct = (v: number | null) => (v === null ? 'n/a' : `${(v * 100).toFixed(1)}%`)
const million = (v: number) => `${(v / 1e6).toFixed(1)} million`

export default function ResultSummary({ shown, entries, settling, onRetry }: Props) {
  if (shown.length === 0) return null
  return (
    <section aria-labelledby="result-heading">
      <h2 id="result-heading" className="text-sm font-semibold">
        Result
      </h2>
      <ul className="mt-2">
        {shown.map((s) => (
          <ResultRow key={s.code} state={s} entry={entries[s.code]} settling={settling} onRetry={onRetry} />
        ))}
      </ul>
    </section>
  )
}

function ResultRow({
  state,
  entry,
  settling,
  onRetry,
}: {
  state: StateInfo
  entry: ScenarioEntry | undefined
  settling: boolean
  onRetry: () => void
}) {
  const data = entry?.data
  const meta = data?.meta
  const busy = settling || entry?.pending

  return (
    <li className="border-t border-rule py-3 text-sm">
      <div className="flex items-baseline gap-2">
        <span aria-hidden="true" className="size-3 shrink-0 translate-y-0.5 rounded-[2px]" style={{ backgroundColor: cssColor(colorOf(state.code)) }} />
        <span>{state.name}</span>
        {busy && (
          <span role="status" className="ml-auto text-ink-muted">
            {data ? 'Updating…' : 'Generating…'}
          </span>
        )}
      </div>

      {entry?.error && (
        <div role="alert" className="mt-2 ml-5 rounded-ctl border border-alert p-3">
          <p className="font-semibold text-alert">Could not generate the scenario</p>
          <p className="mt-1 break-words">{entry.error}</p>
          {data && <p className="mt-1 text-ink-muted">The map still shows the last scenario that worked.</p>}
          <button
            type="button"
            onClick={onRetry}
            className="mt-2 min-h-11 rounded-ctl border border-ink px-4 text-sm transition-colors hover:bg-ink/10 active:bg-ink/20"
          >
            Retry
          </button>
        </div>
      )}

      {!data && !entry?.error && !busy && <p className="mt-1 pl-5 text-ink-muted">Waiting for the parameters.</p>}

      {meta && (
        <div className="mt-2 pl-5">
          <dl className="grid grid-cols-[1fr_auto] gap-x-3 gap-y-0.5">
            <dt>Population</dt>
            <dd className="text-right tabular-nums">{million(meta.total_population)}</dd>
            <dt>Largest hex</dt>
            <dd className="text-right tabular-nums">{formatCount(Math.round(meta.max_hex_population))}</dd>
            <dt>{meta.votes.mode === 'binomial' ? 'NDA share of votes (drawn)' : 'NDA share of votes (expected)'}</dt>
            <dd className="text-right tabular-nums">{pct(meta.votes.nda_share)}</dd>
            <dt>INDIA share of votes</dt>
            <dd className="text-right tabular-nums">{pct(meta.votes.india_share)}</dd>
            <dt>Turnout</dt>
            <dd className="text-right tabular-nums">{pct(meta.votes.turnout)}</dd>
          </dl>
          <details className="mt-1">
            <summary className="flex min-h-11 items-center text-ink-muted">Totals by group</summary>
            <table className="w-full text-left">
              <thead className="text-xs text-ink-muted">
                <tr>
                  <th scope="col" className="pb-1 font-normal">Group</th>
                  <th scope="col" className="pb-1 text-right font-normal">Share</th>
                  <th scope="col" className="pb-1 text-right font-normal">People</th>
                  <th scope="col" className="pb-1 text-right font-normal">NDA</th>
                </tr>
              </thead>
              <tbody>
                {meta.groups.map((g) => (
                  <tr key={g.name} className="border-t border-rule">
                    <th scope="row" className="py-1 font-normal">{g.name}</th>
                    <td className="py-1 text-right tabular-nums">{pct(g.realised_share)}</td>
                    <td className="py-1 text-right tabular-nums">{million(g.population).replace(' million', ' M')}</td>
                    <td className="py-1 text-right tabular-nums">{pct(g.votes > 0 ? g.nda_votes / g.votes : null)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </details>
        </div>
      )}
    </li>
  )
}
