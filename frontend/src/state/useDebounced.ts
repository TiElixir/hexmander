import { useEffect, useState } from 'react'

/** `value` after it has stopped changing for `delay` ms. The first non-null value passes straight through. */
export function useDebounced<T>(value: T | null, delay: number): T | null {
  const [settled, setSettled] = useState<T | null>(value)
  useEffect(() => {
    if (settled === null) {
      setSettled(value)
      return
    }
    const timer = window.setTimeout(() => setSettled(value), delay)
    return () => window.clearTimeout(timer)
  }, [value, delay, settled])
  return settled
}
