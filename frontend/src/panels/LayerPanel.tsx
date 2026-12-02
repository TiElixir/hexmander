import { useId } from 'react'
import type { LayerMode } from '../state/useLayerView'

interface Props {
  mode: LayerMode
  groupNames: string[]
  lastGroup: string
  onMode: (mode: LayerMode) => void
  /** The reserved-seats overlay, which sits over whichever layer is chosen. */
  showReserved: boolean
  onShowReserved: (on: boolean) => void
}

const OPTIONS: { id: LayerMode['kind']; label: string }[] = [
  { id: 'grid', label: 'Grid only' },
  { id: 'population', label: 'Population density' },
  { id: 'group', label: 'Group density' },
  { id: 'winner', label: 'District winner' },
  { id: 'margin', label: 'Winning margin' },
]

export default function LayerPanel({ mode, groupNames, lastGroup, onMode, showReserved, onShowReserved }: Props) {
  const selectId = useId()
  const select = (kind: LayerMode['kind']) => {
    if (kind === 'group') {
      const group = groupNames.includes(lastGroup) ? lastGroup : groupNames[0]
      if (group) onMode({ kind, group })
    } else onMode({ kind })
  }

  return (
    <fieldset>
      <legend className="text-sm font-semibold">Map layer</legend>
      <div className="mt-2 grid grid-cols-1 gap-1.5 sm:grid-cols-3 lg:grid-cols-1">
        {OPTIONS.map((option) => {
          const disabled = option.id === 'group' && groupNames.length === 0
          return (
            <label key={option.id} className="relative block">
              <input
                type="radio"
                name="layer"
                value={option.id}
                checked={mode.kind === option.id}
                disabled={disabled}
                onChange={() => select(option.id)}
                className="peer sr-only"
              />
              <span className="flex min-h-11 items-center justify-center rounded-ctl border border-ink px-2 text-center text-sm leading-tight transition-colors hover:bg-ink/10 active:bg-ink/20 peer-checked:bg-ink peer-checked:text-paper peer-checked:hover:bg-ink peer-checked:active:bg-ink peer-focus-visible:outline-2 peer-focus-visible:outline-offset-2 peer-focus-visible:outline-ink peer-disabled:border-rule peer-disabled:text-ink-muted peer-disabled:hover:bg-transparent">
                {option.label}
              </span>
            </label>
          )
        })}
      </div>
      <label className="mt-2 flex min-h-11 items-center gap-2 text-sm">
        <input
          type="checkbox"
          checked={showReserved}
          onChange={(e) => onShowReserved(e.target.checked)}
          className="size-4 accent-ink"
        />
        Reserved seats (simulated outline)
      </label>
      {groupNames.length > 0 && (
        <div className="mt-2">
          <label htmlFor={selectId} className="text-sm">
            Group shown
          </label>
          <select
            id={selectId}
            value={mode.kind === 'group' ? mode.group : lastGroup}
            onChange={(e) => onMode({ kind: 'group', group: e.target.value })}
            className="mt-1 block min-h-11 w-full rounded-ctl border border-ink bg-paper px-2 text-sm"
          >
            {groupNames.map((name) => (
              <option key={name} value={name}>
                {name}
              </option>
            ))}
          </select>
        </div>
      )}
    </fieldset>
  )
}
