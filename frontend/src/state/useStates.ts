import { useCallback, useEffect, useState } from 'react'
import { fetchStates, type StateInfo } from '../api/client'

export type StatesResult =
  | { status: 'loading' }
  | { status: 'error'; message: string }
  | { status: 'ready'; states: StateInfo[] }

export function useStates(): [StatesResult, () => void] {
  const [result, setResult] = useState<StatesResult>({ status: 'loading' })
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    let alive = true
    setResult({ status: 'loading' })
    fetchStates().then(
      (states) => alive && setResult({ status: 'ready', states }),
      (error: Error) => alive && setResult({ status: 'error', message: error.message }),
    )
    return () => {
      alive = false
    }
  }, [attempt])

  const retry = useCallback(() => setAttempt((n) => n + 1), [])
  return [result, retry]
}
