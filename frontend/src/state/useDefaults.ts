import { useCallback, useEffect, useState } from 'react'
import { fetchDefaults } from '../api/client'
import type { Defaults } from '../lib/params'

export type DefaultsResult =
  | { status: 'loading' }
  | { status: 'error'; message: string }
  | { status: 'ready'; defaults: Defaults }

/** Scenario defaults from config/groups.yaml. Group, density and cluster values are the same for every state. */
export function useDefaults(state: string | undefined): [DefaultsResult, () => void] {
  const [result, setResult] = useState<DefaultsResult>({ status: 'loading' })
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    if (state === undefined) return
    let alive = true
    setResult({ status: 'loading' })
    fetchDefaults(state).then(
      (defaults) => alive && setResult({ status: 'ready', defaults }),
      (error: Error) => alive && setResult({ status: 'error', message: error.message }),
    )
    return () => {
      alive = false
    }
  }, [state, attempt])

  const retry = useCallback(() => setAttempt((n) => n + 1), [])
  return [result, retry]
}
