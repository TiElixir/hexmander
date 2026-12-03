import type { CompareRole, CompareRun, SeatCounts } from '../api/client'
import { INDIA_STOPS, NDA_STOPS } from '../lib/plan'
import { formatCount, signedPct } from '../lib/format'
import type { LiveFrame } from '../lib/live'
import { AllianceMark } from '../panels/PlanMetrics'

export const ROLE_TITLE: Record<CompareRole, string> = {
  favour_nda: 'Favour NDA',
  fair: 'Fair',
  favour_india: 'Favour INDIA',
}

const ROLE_NOTE: Record<CompareRole, string> = {
  favour_nda: 'draws for the most NDA seats',
  fair: 'draws for an efficiency gap of zero',
  favour_india: 'draws for the most INDIA seats',
}

export const NDA_INK = NDA_STOPS[3]
export const INDIA_INK = INDIA_STOPS[3]

/** What a panel reports about its plan: the counts of the frame on show, or of the run's latest stored plan. */
export function seatsOf(frame: LiveFrame | null, run: CompareRun): SeatCounts | null {
  return frame?.header.seats ?? run.metrics?.seats ?? null
}

const signed = (n: number) => (n === 0 ? '0' : `${n < 0 ? '−' : '+'}${formatCount(Math.abs(n))}`)

interface Props {
  role: CompareRole
  run: CompareRun
  frame: LiveFrame | null
  start: SeatCounts | null
  /** 'the real map' or 'the starting plan', for the change line. */
  startName: string
  steps: number | null
}

function egWords(eg: number | null | undefined): string {
  if (eg === null || eg === undefined) return 'n/a'
  if (Math.abs(eg) < 0.005) return `${signedPct(eg)}, no clear edge`
  return `${signedPct(eg)}, favours ${eg > 0 ? 'NDA' : 'INDIA'}`
}

function duration(seconds: number): string {
  const s = Math.round(seconds)
  return s < 90 ? `${s} s` : `${Math.floor(s / 60)} min ${String(s % 60).padStart(2, '0')} s`
}

function statusText(run: CompareRun, step: number | null, steps: number | null): string {
  if (run.status === 'queued') return 'Queued'
  if (run.status === 'running') return steps ? `Step ${formatCount(step ?? 0)} of ${formatCount(steps)}` : 'Running'
  if (run.status === 'done') return run.seconds === null ? 'Done' : `Done in ${duration(run.seconds)}`
  if (run.status === 'cancelled') return 'Cancelled'
  return 'Failed'
}

export default function PanelHeader({ role, run, frame, start, startName, steps }: Props) {
  const seats = seatsOf(frame, run)
  const metrics = frame?.header.metrics ?? run.metrics
  const total = frame?.header.districts ?? (seats ? seats.NDA + seats.INDIA + seats.tie : null)
  const step = frame?.header.step ?? run.step
  const live = run.status === 'running' || run.status === 'queued'
  const outside = frame && !frame.header.feasible ? frame.header.out_of_tolerance.length : 0
  const delta = seats && start ? seats.NDA - start.NDA : null
  const progress = live ? (steps ? Math.min(1, (step ?? 0) / steps) : 0) : 1

  return (
    <header className="flex h-[196px] min-w-0 flex-col justify-between">
      <div aria-hidden="true" className="h-0.5 w-full bg-rule">
        <div className="h-full bg-ink" style={{ width: `${progress * 100}%` }} />
      </div>

      <div className="flex items-baseline gap-2">
        {role === 'favour_nda' && <AllianceMark alliance="NDA" />}
        {role === 'favour_india' && <AllianceMark alliance="INDIA" />}
        <h2 className="text-lg font-semibold tracking-tight">{ROLE_TITLE[role]}</h2>
        <span className="min-w-0 truncate text-sm text-ink-muted">{ROLE_NOTE[role]}</span>
        <span role={live ? 'status' : undefined} className="ml-auto shrink-0 text-sm tabular-nums text-ink-muted">
          {statusText(run, step, steps)}
        </span>
      </div>

      {run.status === 'failed' ? (
        <div role="alert" className="rounded-ctl border border-alert p-2 text-sm">
          <p className="font-semibold text-alert">This run failed</p>
          <p className="mt-0.5 line-clamp-2">{run.error ?? 'No reason was recorded.'}</p>
        </div>
      ) : seats && total ? (
        <div>
          <p
            className="flex items-baseline gap-x-3 tabular-nums"
            aria-label={`Seats: NDA ${seats.NDA}, INDIA ${seats.INDIA}${seats.tie ? `, tied ${seats.tie}` : ''}, of ${total}`}
          >
            <span aria-hidden="true" className="flex items-baseline gap-x-2">
              <span className="text-base font-semibold">NDA</span>
              <span className="text-[68px] leading-none font-semibold tracking-tight" style={{ color: NDA_INK }}>
                {seats.NDA}
              </span>
              <span className="text-5xl leading-none text-ink-muted">–</span>
              <span className="text-[68px] leading-none font-semibold tracking-tight" style={{ color: INDIA_INK }}>
                {seats.INDIA}
              </span>
              <span className="text-base font-semibold">INDIA</span>
            </span>
          </p>
          <p className="mt-1 text-sm text-ink-muted">
            {delta === null
              ? `of ${formatCount(total)} seats`
              : delta === 0
                ? `Same NDA seats as ${startName}, of ${formatCount(total)}`
                : `${signed(delta)} NDA seats against ${startName}, of ${formatCount(total)}`}
            {seats.tie > 0 && `; ${seats.tie} tied`}
          </p>
        </div>
      ) : (
        <p role="status" className="text-sm text-ink-muted">
          {run.status === 'queued'
            ? 'It starts as soon as the worker has a free slot.'
            : run.status === 'cancelled'
              ? 'Cancelled before a plan was made.'
              : 'Drawing the starting plan…'}
        </p>
      )}

      <dl className="grid min-h-[2.75rem] grid-cols-[auto_1fr] content-start gap-x-3 gap-y-0.5 text-sm">
        {metrics && (
          <>
            <dt className="text-ink-muted">Efficiency gap</dt>
            <dd className="tabular-nums">{egWords(metrics.efficiency_gap)}</dd>
            <dt className="text-ink-muted">Competitive seats</dt>
            <dd className="tabular-nums">
              {metrics.competitive_seats}
              {outside > 0 && <span className="text-ink-muted">{`, ${outside} districts outside the population limit`}</span>}
            </dd>
          </>
        )}
      </dl>
    </header>
  )
}
