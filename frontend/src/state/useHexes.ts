import { useCallback, useEffect, useMemo, useState } from 'react'
import { fetchHexIds } from '../api/client'
import { boundsOfCells, type Bounds } from '../lib/bounds'

export interface HexSet {
  state: string
  res: number
  /** In idx order; the array identity never changes once loaded. */
  ids: readonly string[]
  bounds: Bounds
}

export type HexEntry =
  | { status: 'loading' }
  | { status: 'error'; message: string }
  | { status: 'ready'; data: HexSet }

const keyOf = (state: string, res: number) => `${state}:${res}`

const promises = new Map<string, Promise<HexSet>>()
const loaded = new Map<string, HexSet>()

function load(state: string, res: number): Promise<HexSet> {
  const key = keyOf(state, res)
  let promise = promises.get(key)
  if (!promise) {
    promise = fetchHexIds(state, res).then((ids) => {
      const data: HexSet = { state, res, ids, bounds: boundsOfCells(ids) }
      loaded.set(key, data)
      return data
    })
    promise.catch(() => promises.delete(key))
    promises.set(key, promise)
  }
  return promise
}

/** Hex ids for each requested state, fetched once per state and resolution. */
export function useHexes(
  states: readonly string[],
  res: number | undefined,
): [Record<string, HexEntry>, () => void] {
  const [entries, setEntries] = useState<Record<string, HexEntry>>({})
  const [attempt, setAttempt] = useState(0)
  const wanted = states.join(',')

  useEffect(() => {
    if (res === undefined || wanted === '') return
    let alive = true
    const put = (key: string, entry: HexEntry) => {
      if (!alive) return
      setEntries((prev) => {
        const old = prev[key]
        if (old?.status === entry.status && entry.status !== 'ready') return prev
        if (old?.status === 'ready' && entry.status === 'ready' && old.data === entry.data) return prev
        return { ...prev, [key]: entry }
      })
    }

    for (const state of wanted.split(',')) {
      const key = keyOf(state, res)
      const cached = loaded.get(key)
      if (cached) {
        put(key, { status: 'ready', data: cached })
        continue
      }
      put(key, { status: 'loading' })
      load(state, res).then(
        (data) => put(key, { status: 'ready', data }),
        (error: Error) => put(key, { status: 'error', message: error.message }),
      )
    }
    return () => {
      alive = false
    }
  }, [wanted, res, attempt])

  const retry = useCallback(() => setAttempt((n) => n + 1), [])

  const byState = useMemo(() => {
    const out: Record<string, HexEntry> = {}
    for (const state of wanted === '' ? [] : wanted.split(',')) {
      out[state] = (res !== undefined ? entries[keyOf(state, res)] : undefined) ?? { status: 'loading' }
    }
    return out
  }, [entries, wanted, res])

  return [byState, retry]
}
