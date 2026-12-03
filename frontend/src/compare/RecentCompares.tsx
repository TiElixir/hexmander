import { useEffect, useState } from 'react'
import { type CompareListItem, fetchCompares, isAbort } from '../api/client'
import { formatCount } from '../lib/format'

type Result = { status: 'loading' } | { status: 'error'; message: string } | { status: 'ready'; items: CompareListItem[] }

const WORD: Record<string, string> = { queued: 'Queued', running: 'Running', done: 'Done', failed: 'Failed', cancelled: 'Cancelled' }

function startWords(item: CompareListItem): string {
  const plan = item.initial_plan
  if (plan.kind === 'baseline') return plan.level === 'AC' ? 'real assembly constituencies' : 'real Lok Sabha seats'
  if (plan.kind === 'run') return `the plan of run ${plan.run_id}`
  return 'a random plan'
}

/** Shown when no compare is open: how to start one, and the newest ones to open again. */
export default function RecentCompares() {
  const [result, setResult] = useState<Result>({ status: 'loading' })
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    const controller = new AbortController()
    setResult({ status: 'loading' })
    fetchCompares(controller.signal).then(
      (items) => setResult({ status: 'ready', items }),
      (e: Error) => !isAbort(e) && setResult({ status: 'error', message: e.message }),
    )
    return () => controller.abort()
  }, [attempt])

  return (
    <main className="mx-auto w-full max-w-3xl flex-1 overflow-y-auto px-6 py-8">
      <h2 className="text-xl font-semibold tracking-tight">No compare open</h2>
      <p className="mt-2 max-w-prose text-sm">
        A compare runs one starting plan three ways at once (favour NDA, fair, favour INDIA) with the same scenario, seats,
        new seats, tolerance, seed and step count. Start one from the Optimise panel on the Map view: choose a state and a
        start, then press Compare three ways. Or open one below.
      </p>

      <h3 className="mt-8 text-sm font-semibold">Recent compares</h3>
      {result.status === 'loading' && (
        <p role="status" className="mt-2 text-sm text-ink-muted">
          Loading…
        </p>
      )}
      {result.status === 'error' && (
        <div role="alert" className="mt-2 rounded-ctl border border-alert p-3 text-sm">
          <p className="font-semibold text-alert">Could not load the compares</p>
          <p className="mt-1">{result.message}</p>
          <button
            type="button"
            onClick={() => setAttempt((n) => n + 1)}
            className="mt-2 min-h-11 rounded-ctl border border-ink px-4 transition-colors hover:bg-ink/10 active:bg-ink/20"
          >
            Retry
          </button>
        </div>
      )}
      {result.status === 'ready' && result.items.length === 0 && (
        <p className="mt-2 text-sm text-ink-muted">None yet. They are listed here as soon as one is started.</p>
      )}
      {result.status === 'ready' && result.items.length > 0 && (
        <ul className="mt-2">
          {result.items.map((item) => (
            <li key={item.id} className="border-t border-rule">
              <a
                href={`#/compare/${item.id}`}
                className="flex min-h-11 items-baseline gap-3 py-3 text-sm transition-colors hover:bg-ink/5 active:bg-ink/10"
              >
                <span className="w-24 shrink-0 font-semibold">{`Compare ${item.id}`}</span>
                <span className="min-w-0 flex-1">
                  {`${item.state}, ${formatCount(item.seats)} seats from ${startWords(item)}, ${item.steps === null ? '' : `${formatCount(item.steps)} steps, `}seed ${item.seed}`}
                </span>
                <span className="shrink-0 text-ink-muted">{WORD[item.status] ?? item.status}</span>
              </a>
            </li>
          ))}
        </ul>
      )}
    </main>
  )
}
