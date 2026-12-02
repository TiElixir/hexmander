import { useCallback, useEffect, useState } from 'react'
import { fetchPlans, isAbort, type BaselinePlan } from '../api/client'

export type PlansEntry =
  | { status: 'loading' }
  | { status: 'error'; message: string }
  | { status: 'ready'; plans: BaselinePlan[] }

/** The stored real-boundary plans of each shown state. They never change while the app runs, so each is fetched once. */
export function usePlans(shown: readonly string[]): [Record<string, PlansEntry>, () => void] {
  const [entries, setEntries] = useState<Record<string, PlansEntry>>({})
  const [attempt, setAttempt] = useState(0)
  const key = shown.join(',')

  useEffect(() => {
    const controller = new AbortController()
    for (const state of key === '' ? [] : key.split(',')) {
      if (entries[state]?.status === 'ready') continue
      setEntries((prev) => ({ ...prev, [state]: { status: 'loading' } }))
      fetchPlans(state, controller.signal).then(
        (plans) => setEntries((prev) => ({ ...prev, [state]: { status: 'ready', plans } })),
        (error: Error) => {
          if (isAbort(error) || controller.signal.aborted) return
          setEntries((prev) => ({ ...prev, [state]: { status: 'error', message: error.message } }))
        },
      )
    }
    return () => controller.abort()
    // `entries` is read only to skip states that are already loaded
  }, [key, attempt])

  return [entries, useCallback(() => setAttempt((n) => n + 1), [])]
}
