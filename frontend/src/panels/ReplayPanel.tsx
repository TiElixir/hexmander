import { useEffect, useId, useState } from 'react'
import { type FrameInfo, fetchFrames, isAbort, type StateInfo } from '../api/client'
import { colorOf, cssColor } from '../lib/colors'
import { cachedFrame, onFrameLoaded, prefetch } from '../lib/frameCache'
import { formatCount } from '../lib/format'
import { sampleFrames } from '../lib/replay'
import type { OptEntry } from '../state/useOptimizer'
import { planFromFrame } from '../state/useOptimizer'
import { usePlayback } from '../state/usePlayback'
import type { Plan } from '../state/useRuns'
import { AllianceMark } from './PlanMetrics'

const REPLAY_MS = 12_000

interface Props {
  shown: StateInfo[]
  entries: Record<string, OptEntry | undefined>
  /** The plan to put on the map in place of the run's own result; null puts the result back. */
  onPlan: (state: string, plan: Plan | null) => void
}

const replayable = (e: OptEntry | undefined): e is OptEntry =>
  e !== undefined && e.runId !== undefined && e.base !== undefined && !e.noPlan && (e.status === 'done' || e.status === 'cancelled')

/** Scrub through the stored frames of a finished run. Frame 0 is the plan the run started from. */
export default function ReplayPanel({ shown, entries, onPlan }: Props) {
  const rows = shown.filter((s) => replayable(entries[s.code]))
  if (rows.length === 0) return null
  return (
    <section aria-labelledby="replay-heading">
      <h2 id="replay-heading" className="text-sm font-semibold">
        Replay
      </h2>
      <ul className="mt-2">
        {rows.map((s) => (
          <StateReplay key={`${s.code}:${entries[s.code]!.runId}`} state={s} entry={entries[s.code]!} onPlan={onPlan} />
        ))}
      </ul>
    </section>
  )
}

function StateReplay({ state, entry, onPlan }: { state: StateInfo; entry: OptEntry; onPlan: Props['onPlan'] }) {
  const runId = entry.runId!
  const base = entry.base!
  const sliderId = useId()
  const [frames, setFrames] = useState<FrameInfo[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [attempt, setAttempt] = useState(0)
  const [, bump] = useState(0)
  const playback = usePlayback(REPLAY_MS, 1)

  useEffect(() => {
    const controller = new AbortController()
    setError(null)
    fetchFrames(runId, controller.signal).then(
      (list) => setFrames(sampleFrames(list)),
      (e: Error) => !isAbort(e) && setError(e.message),
    )
    return () => controller.abort()
  }, [runId, attempt])

  useEffect(() => {
    if (!frames) return
    const controller = new AbortController()
    void prefetch(runId, frames.map((f) => f.seq), controller.signal, () => {})
    return () => controller.abort()
  }, [frames, runId])
  useEffect(() => onFrameLoaded(() => bump((n) => n + 1)), [])

  const last = frames ? frames.length - 1 : 0
  const index = Math.round(playback.position * last)
  const atEnd = playback.position >= 1
  const info = frames?.[index]
  const frame = info ? cachedFrame(runId, info.seq) : undefined
  const loaded = frames ? frames.filter((f) => cachedFrame(runId, f.seq)).length : 0

  // At the end the run's own result is on the map; anywhere else, the stored frame.
  useEffect(() => {
    if (atEnd || !frame) {
      onPlan(state.code, null)
      return
    }
    const plan = planFromFrame(runId, base, frame)
    onPlan(state.code, plan ? { ...plan, scenarioId: entry.scenarioId } : null)
  }, [atEnd, frame, runId, base, entry.scenarioId, state.code, onPlan])
  useEffect(() => () => onPlan(state.code, null), [state.code, onPlan])

  const seats = frame?.header.seats
  const label =
    index === 0
      ? 'The plan the run started from'
      : info
        ? `Step ${formatCount(info.step)}${frame?.header.steps ? ` of ${formatCount(frame.header.steps)}` : ''}`
        : ''

  return (
    <li className="border-t border-rule py-3 text-sm">
      <div className="flex items-baseline gap-2">
        <span aria-hidden="true" className="size-3 shrink-0 translate-y-0.5 rounded-[2px]" style={{ backgroundColor: cssColor(colorOf(state.code)) }} />
        <span>{state.name}</span>
        {seats && (
          <span className="ml-auto tabular-nums">
            <AllianceMark alliance="NDA" /> {seats.NDA} &ndash; {seats.INDIA} <AllianceMark alliance="INDIA" />
          </span>
        )}
      </div>
      {error && (
        <div role="alert" className="mt-2 rounded-ctl border border-alert p-3">
          <p className="font-semibold text-alert">Could not load the frames</p>
          <p className="mt-1">{error}</p>
          <button type="button" onClick={() => setAttempt((n) => n + 1)} className="mt-2 min-h-11 rounded-ctl border border-ink px-4 transition-colors hover:bg-ink/10 active:bg-ink/20">
            Retry
          </button>
        </div>
      )}
      {!error && !frames && (
        <p role="status" className="mt-1 pl-5 text-ink-muted">
          Loading the stored frames…
        </p>
      )}
      {!error && frames && frames.length < 2 && <p className="mt-1 pl-5 text-ink-muted">This run stored only one frame, so there is nothing to replay.</p>}
      {!error && frames && frames.length >= 2 && (
        <div className="mt-2">
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={playback.toggle}
              disabled={loaded < frames.length}
              className="flex min-h-11 w-24 shrink-0 items-center justify-center gap-2 rounded-ctl border border-ink px-3 transition-colors hover:bg-ink/10 active:bg-ink/20 disabled:border-rule disabled:text-ink-muted disabled:hover:bg-transparent"
            >
              <svg aria-hidden="true" viewBox="0 0 12 12" className="size-3 fill-current">
                {playback.playing ? (
                  <>
                    <rect x="1.5" y="1" width="3.2" height="10" />
                    <rect x="7.3" y="1" width="3.2" height="10" />
                  </>
                ) : (
                  <path d="M2 1 L11 6 L2 11 Z" />
                )}
              </svg>
              {playback.playing ? 'Pause' : atEnd ? 'Replay' : 'Play'}
            </button>
            <label htmlFor={sliderId} className="sr-only">
              {`Replay position of ${state.name}`}
            </label>
            <input
              id={sliderId}
              type="range"
              min={0}
              max={last}
              step={1}
              value={index}
              aria-valuetext={label}
              onChange={(e) => playback.seek(Number(e.target.value) / last)}
              className="block h-11 min-w-0 flex-1 accent-ink"
            />
          </div>
          <p role="status" className="mt-1 text-xs text-ink-muted">
            {loaded < frames.length ? `Loading frames ${loaded} of ${frames.length}` : `${label}. Frame ${index} of ${last}.`}
          </p>
        </div>
      )}
    </li>
  )
}
