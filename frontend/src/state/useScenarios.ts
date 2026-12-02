import { useCallback, useEffect, useRef, useState } from 'react'
import { createScenario, fetchScenarioArrays, isAbort, type ScenarioMeta } from '../api/client'
import { decodeArrays, type DecodedArrays } from '../lib/arrays'
import type { ScenarioParams } from '../lib/params'
import { useDebounced } from './useDebounced'

export interface ScenarioRequest {
  seed: number
  params: ScenarioParams
}

export interface ScenarioData extends DecodedArrays {
  state: string
  meta: ScenarioMeta
  /** Identifies the request this data answers. */
  key: string
}

export interface ScenarioEntry {
  data?: ScenarioData
  pending: boolean
  error?: string
}

const DEBOUNCE_MS = 300

async function generate(
  state: string,
  res: number,
  request: ScenarioRequest,
  key: string,
  signal: AbortSignal,
): Promise<ScenarioData> {
  const meta = await createScenario(state, res, request.seed, request.params, signal)
  const buffer = await fetchScenarioArrays(meta.id, signal)
  return { state, meta, key, ...decodeArrays(buffer) }
}

/**
 * One scenario per shown state, all from the same seed and params. Edits are debounced; a new request aborts
 * the previous one and a response that arrives after its request was replaced is dropped. The last good data
 * stays in place while the next scenario is generated.
 */
export function useScenarios(
  states: readonly string[],
  res: number | undefined,
  request: ScenarioRequest | null,
): { entries: Record<string, ScenarioEntry>; settling: boolean; retry: () => void } {
  const debounced = useDebounced(request, DEBOUNCE_MS)
  const [entries, setEntries] = useState<Record<string, ScenarioEntry>>({})
  const [attempt, setAttempt] = useState(0)
  const latest = useRef(entries)
  latest.current = entries
  const wanted = states.join(',')
  const requestKey = debounced === null ? null : `${res}|${JSON.stringify(debounced)}`

  useEffect(() => {
    if (res === undefined || debounced === null || requestKey === null || wanted === '') return
    const controller = new AbortController()
    const patch = (state: string, change: (old: ScenarioEntry) => ScenarioEntry) => {
      if (controller.signal.aborted) return
      setEntries((prev) => ({ ...prev, [state]: change(prev[state] ?? { pending: false }) }))
    }

    for (const state of wanted.split(',')) {
      const current = latest.current[state]
      if (current?.data?.key === requestKey && !current.error) {
        if (current.pending) patch(state, (old) => ({ ...old, pending: false }))
        continue
      }
      patch(state, (old) => ({ ...old, pending: true, error: undefined }))
      generate(state, res, debounced, requestKey, controller.signal).then(
        (data) => patch(state, () => ({ data, pending: false })),
        (error: Error) => {
          if (isAbort(error) || controller.signal.aborted) return
          patch(state, (old) => ({ ...old, pending: false, error: error.message }))
        },
      )
    }
    return () => controller.abort()
  }, [wanted, res, requestKey, debounced, attempt])

  const retry = useCallback(() => setAttempt((n) => n + 1), [])
  return { entries, settling: request !== debounced, retry }
}
