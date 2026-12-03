import { useEffect, useRef, useState } from 'react'
import { buildBorders, type Borders } from '../lib/borders'
import type { LiveFrame } from '../lib/live'

/** While a run is live, outlines are rebuilt at most this often; a build costs 100 to 400 ms of the main thread. */
const LIVE_MIN_GAP_MS = 1500

/**
 * District outlines of one panel's frame. Builds are sliced (lib/borders.ts), never overlap, and when frames come
 * faster than they can be built only the newest is built (the ones in between are skipped). Outlines already built
 * for a frame are kept with it, so scrubbing back to a frame it has shown draws at once. The outlines can trail the
 * colours by a frame or two while a run is live or a replay plays.
 */
export function usePanelBorders(ids: readonly string[] | null, frame: LiveFrame | null, live: boolean): Borders | null {
  const [shown, setShown] = useState<Borders | null>(null)
  const memo = useRef(new WeakMap<LiveFrame, Borders>())
  const work = useRef({ running: false, wanted: null as LiveFrame | null, latest: null as LiveFrame | null, lastEnd: 0, timer: 0, controller: new AbortController() })

  useEffect(() => {
    const w = work.current
    if (!ids || !frame) return
    w.latest = frame
    const hit = memo.current.get(frame)
    if (hit) {
      w.wanted = null
      setShown(hit)
      return
    }
    w.wanted = frame
    const pump = () => {
      if (w.running || !w.wanted) return
      const wait = live ? LIVE_MIN_GAP_MS - (performance.now() - w.lastEnd) : 0
      if (wait > 0) {
        window.clearTimeout(w.timer)
        w.timer = window.setTimeout(pump, wait)
        return
      }
      const target = w.wanted
      w.wanted = null
      w.running = true
      const { signal } = w.controller
      void buildBorders(ids, target.assignment, target.header.districts, { signal }).then((borders) => {
        w.running = false
        w.lastEnd = performance.now()
        if (borders && !signal.aborted) {
          memo.current.set(target, borders)
          setShown((w.latest && memo.current.get(w.latest)) || borders)
        }
        if (!signal.aborted) pump()
      })
    }
    pump()
  }, [ids, frame, live])

  useEffect(() => {
    const w = work.current
    return () => {
      w.controller.abort()
      window.clearTimeout(w.timer)
      // StrictMode runs the effects again on the same instance, so the next build needs a live controller
      w.controller = new AbortController()
      w.running = false
      w.wanted = null
    }
  }, [])

  return shown
}
