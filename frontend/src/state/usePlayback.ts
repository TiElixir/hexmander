import { useCallback, useEffect, useRef, useState } from 'react'

/**
 * A position from 0 to 1 that play moves forward over `durationMs`. `seek` sets it and pauses. Playing from the end
 * starts again at 0.
 */
export function usePlayback(durationMs: number, initial = 1) {
  const [position, setPosition] = useState(initial)
  const [playing, setPlaying] = useState(false)
  const at = useRef(initial)

  useEffect(() => {
    if (!playing) return
    let last = performance.now()
    let frame = 0
    const tick = (now: number) => {
      const next = Math.min(1, at.current + (now - last) / durationMs)
      last = now
      at.current = next
      setPosition(next)
      if (next >= 1) setPlaying(false)
      else frame = requestAnimationFrame(tick)
    }
    frame = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(frame)
  }, [playing, durationMs])

  const seek = useCallback((p: number) => {
    at.current = Math.min(1, Math.max(0, p))
    setPosition(at.current)
    setPlaying(false)
  }, [])

  const toggle = useCallback(() => {
    if (playing) {
      setPlaying(false)
      return
    }
    if (at.current >= 1) {
      at.current = 0
      setPosition(0)
    }
    setPlaying(true)
  }, [playing])

  const stop = useCallback(() => setPlaying(false), [])
  return { position, playing, seek, toggle, stop }
}
