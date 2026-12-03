import { formatCount } from '../lib/format'

interface Props {
  /** 0 to 1. */
  position: number
  playing: boolean
  onSeek: (position: number) => void
  onToggle: () => void
  /** False while a run is still going, or there are no stored frames to replay. */
  ready: boolean
  /** Why the replay is not available yet, when `ready` is false. */
  waiting: string
  /** Frames fetched so far of those the replay needs. */
  loaded: number
  needed: number
  /** "Real map" at 0, "Step 3,000 of 6,000" later. */
  label: string
  steps: number | null
  exporter: ExportControl | null
}

export interface ExportControl {
  supported: boolean
  busy: boolean
  /** 0 to 1 while recording. */
  progress: number
  error: string | null
  onExport: () => void
}

const STEPS = 1000

export default function ReplayBar({ position, playing, onSeek, onToggle, ready, waiting, loaded, needed, label, steps, exporter }: Props) {
  const loading = ready && loaded < needed
  const exporting = exporter?.busy ?? false
  return (
    <div className="flex items-center gap-4">
      <button
        type="button"
        onClick={onToggle}
        disabled={!ready || loading || exporting}
        className="flex min-h-11 w-28 shrink-0 items-center justify-center gap-2 rounded-ctl border border-ink bg-ink px-4 text-sm text-paper transition-colors hover:bg-ink/85 active:bg-ink/70 disabled:border-rule disabled:bg-transparent disabled:text-ink-muted disabled:hover:bg-transparent"
      >
        {playing ? (
          <svg aria-hidden="true" viewBox="0 0 12 12" className="size-3 fill-current">
            <rect x="1.5" y="1" width="3.2" height="10" />
            <rect x="7.3" y="1" width="3.2" height="10" />
          </svg>
        ) : (
          <svg aria-hidden="true" viewBox="0 0 12 12" className="size-3 fill-current">
            <path d="M2 1 L11 6 L2 11 Z" />
          </svg>
        )}
        {playing ? 'Pause' : position >= 1 ? 'Replay' : 'Play'}
      </button>

      <div className="min-w-0 flex-1">
        <input
          type="range"
          aria-label="Replay position"
          aria-valuetext={label}
          min={0}
          max={STEPS}
          step={1}
          value={Math.round(position * STEPS)}
          disabled={!ready || exporting}
          onChange={(e) => onSeek(Number(e.target.value) / STEPS)}
          className="block h-11 w-full accent-ink disabled:cursor-not-allowed disabled:opacity-40"
        />
      </div>

      <p className="w-60 shrink-0 text-sm tabular-nums" role="status">
        {!ready ? (
          <span className="text-ink-muted">{waiting}</span>
        ) : loading ? (
          <span className="text-ink-muted">{`Loading frames ${formatCount(loaded)} of ${formatCount(needed)}`}</span>
        ) : (
          <>
            <span className="font-semibold">{label}</span>
            {steps !== null && position > 0 && position < 1 && <span className="text-ink-muted">{` (${Math.round(position * 100)}%)`}</span>}
          </>
        )}
      </p>

      {exporter && (
        <div className="flex shrink-0 flex-col items-end">
          <button
            type="button"
            onClick={exporter.onExport}
            disabled={!ready || loading || !exporter.supported || exporting}
            title={exporter.supported ? 'Records the replay from the start and saves a WebM file' : 'This browser cannot record a canvas'}
            className="min-h-11 rounded-ctl border border-ink px-4 text-sm transition-colors hover:bg-ink/10 active:bg-ink/20 disabled:border-rule disabled:text-ink-muted disabled:hover:bg-transparent"
          >
            {exporting ? `Recording ${Math.round(exporter.progress * 100)}%` : 'Save as video (WebM)'}
          </button>
          {exporter.error && (
            <p role="alert" className="mt-1 text-xs text-alert">
              {exporter.error}
            </p>
          )}
        </div>
      )}
    </div>
  )
}
