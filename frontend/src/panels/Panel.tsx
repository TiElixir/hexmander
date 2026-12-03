import type { ReactNode } from 'react'
import type { StateInfo } from '../api/client'
import { colorOf, cssColor } from '../lib/colors'
import { formatCount } from '../lib/format'
import type { Basemap } from '../map/basemaps'
import type { HexEntry } from '../state/useHexes'
import type { StatesResult } from '../state/useStates'
import Credits from './Credits'
import StateSelector, { type Option } from './StateSelector'

interface Props {
  states: StatesResult
  onRetryStates: () => void
  selection: string
  onSelect: (id: string) => void
  shown: StateInfo[]
  res: number | undefined
  entries: Record<string, HexEntry>
  onRetryHexes: () => void
  basemap: Basemap
  /** The switch between the map and the compare view, under the title. */
  nav?: ReactNode
  children?: ReactNode
}

export default function Panel({
  states,
  onRetryStates,
  selection,
  onSelect,
  shown,
  res,
  entries,
  onRetryHexes,
  basemap,
  nav,
  children,
}: Props) {
  const options: Option[] =
    states.status === 'ready'
      ? [...states.states.map((s) => ({ id: s.code, label: s.name })), { id: 'both', label: 'Both' }]
      : []
  const total = shown.reduce((sum, s) => {
    const entry = entries[s.code]
    return sum + (entry?.status === 'ready' ? entry.data.ids.length : 0)
  }, 0)
  const allReady = shown.length > 1 && shown.every((s) => entries[s.code]?.status === 'ready')

  return (
    <aside className="relative flex max-h-[50dvh] flex-col gap-4 overflow-y-auto border-b border-rule p-4 lg:max-h-none lg:gap-5 lg:p-5 lg:w-88 lg:shrink-0 lg:border-r lg:border-b-0">
      <header>
        <h1 className="text-xl font-semibold tracking-tight">Hexmander</h1>
        <p className="mt-1 text-sm text-ink-muted">
          Gerrymandering simulator for Uttar Pradesh and Bihar. Hover a hex for its groups and expected votes.
        </p>
        {nav && <div className="mt-3">{nav}</div>}
      </header>

      {states.status === 'loading' && <p role="status">Loading states…</p>}
      {states.status === 'error' && (
        <div role="alert" className="rounded-ctl border border-alert p-3 text-sm">
          <p className="font-semibold text-alert">Could not load the states</p>
          <p className="mt-1">{states.message}. Check that the api service is running, then retry.</p>
          <RetryButton onClick={onRetryStates} />
        </div>
      )}
      {states.status === 'ready' && states.states.length === 0 && (
        <p>The API lists no states. Run the init service to build the grids.</p>
      )}

      {options.length > 0 && <StateSelector options={options} value={selection} onChange={onSelect} />}

      {shown.length > 0 && (
        <section aria-labelledby="grid-heading">
          <h2 id="grid-heading" className="text-sm font-semibold">
            Grid{res !== undefined && <span className="font-normal text-ink-muted"> (H3 resolution {res})</span>}
          </h2>
          <ul className="mt-2">
            {shown.map((s) => (
              <StateRow key={s.code} state={s} res={res} entry={entries[s.code]} onRetry={onRetryHexes} />
            ))}
          </ul>
          {allReady && (
            <p className="flex justify-between border-t border-ink pt-2 text-sm font-semibold">
              <span>Total</span>
              <span className="tabular-nums">{formatCount(total)} hexes</span>
            </p>
          )}
        </section>
      )}

      {children}

      <p className="text-sm font-semibold">Synthetic data — not real demographics or results.</p>

      <div className="lg:mt-auto">
        <Credits basemap={basemap} />
      </div>
    </aside>
  )
}

function StateRow({
  state,
  res,
  entry,
  onRetry,
}: {
  state: StateInfo
  res: number | undefined
  entry: HexEntry | undefined
  onRetry: () => void
}) {
  const built = state.grids.find((g) => g.res === res)?.n_hexes
  const count = entry?.status === 'ready' ? entry.data.ids.length : built

  return (
    <li className="border-t border-rule py-3 text-sm">
      <div className="flex items-baseline gap-2">
        <span
          aria-hidden="true"
          className="size-3 shrink-0 translate-y-0.5 rounded-[2px]"
          style={{ backgroundColor: cssColor(colorOf(state.code)) }}
        />
        <span>{state.name}</span>
        <span className="ml-auto tabular-nums">{count === undefined ? 'no grid' : `${formatCount(count)} hexes`}</span>
      </div>
      {(!entry || entry.status === 'loading') && (
        <p role="status" className="mt-1 pl-5 text-ink-muted">
          Loading hexes…
        </p>
      )}
      {entry?.status === 'error' && (
        <div role="alert" className="mt-2 ml-5 rounded-ctl border border-alert p-3">
          <p className="font-semibold text-alert">Could not load the hexes</p>
          <p className="mt-1">{entry.message}</p>
          <RetryButton onClick={onRetry} />
        </div>
      )}
    </li>
  )
}

function RetryButton({ onClick }: { onClick: () => void }) {
  return (
    <button
      type="button"
      onClick={onClick}
      className="mt-2 min-h-11 rounded-ctl border border-ink px-4 text-sm transition-colors hover:bg-ink/10 active:bg-ink/20"
    >
      Retry
    </button>
  )
}
