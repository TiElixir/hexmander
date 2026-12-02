import { useEffect, useMemo, useState } from 'react'
import { fetchSeatCap, isAbort, type SeatCap } from '../api/client'
import { useDebounced } from './useDebounced'
import type { ScenarioEntry } from './useScenarios'

export type CapEntry = { status: 'loading' } | { status: 'error'; message: string } | { status: 'ready'; cap: SeatCap }

const DEBOUNCE_MS = 250

/** How many districts each shown state's current scenario allows at this tolerance (the slider maximum). */
export function useSeatCaps(
  shown: readonly string[],
  scenarios: Record<string, ScenarioEntry>,
  tolerance: number,
): Record<string, CapEntry> {
  const tol = useDebounced(tolerance, DEBOUNCE_MS) ?? tolerance
  const [caps, setCaps] = useState<Record<string, CapEntry & { key: string }>>({})
  const wanted = shown
    .map((s) => {
      const id = scenarios[s]?.data?.meta.id
      return id === undefined ? null : `${s}:${id}`
    })
    .filter((s): s is string => s !== null)
    .join(',')

  useEffect(() => {
    if (wanted === '') return
    const controller = new AbortController()
    for (const item of wanted.split(',')) {
      const [state, id] = item.split(':') as [string, string]
      const key = `${id}:${tol}`
      setCaps((prev) => (prev[state]?.key === key ? prev : { ...prev, [state]: { key, status: 'loading' } }))
      fetchSeatCap(Number(id), tol, controller.signal).then(
        (cap) => setCaps((prev) => ({ ...prev, [state]: { key, status: 'ready', cap } })),
        (error: Error) => {
          if (isAbort(error) || controller.signal.aborted) return
          setCaps((prev) => ({ ...prev, [state]: { key, status: 'error', message: error.message } }))
        },
      )
    }
    return () => controller.abort()
  }, [wanted, tol])

  return useMemo(() => {
    const out: Record<string, CapEntry> = {}
    for (const state of shown) {
      const entry = caps[state]
      const id = scenarios[state]?.data?.meta.id
      // A cap belongs to one scenario and tolerance; anything else is stale.
      out[state] = entry && id !== undefined && entry.key === `${id}:${tol}` ? entry : { status: 'loading' }
    }
    return out
  }, [caps, shown, scenarios, tol])
}
