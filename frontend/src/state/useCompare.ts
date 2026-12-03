import { useCallback, useEffect, useState } from 'react'
import {
  COMPARE_ROLES,
  type CompareRole,
  type CompareView,
  fetchCompare,
  fetchFrames,
  fetchRun,
  type FrameInfo,
  isAbort,
} from '../api/client'
import { loadFrame } from '../lib/frameCache'
import { type Connection, LiveSocket, type LiveFrame } from '../lib/live'

const TERMINAL = ['done', 'failed', 'cancelled']
const POLL_MS = 2500

type PerRole<T> = Partial<Record<CompareRole, T>>

export interface CompareData {
  /** Null until the first answer. */
  view: CompareView | null
  /** Why the compare could not be loaded (not found, API down); the view stays null. */
  error: string | null
  /** The newest frame of each run: the live one while it runs, its final plan once it has ended. */
  frames: PerRole<LiveFrame>
  /** The stored frames of each run that has ended, for the replay. */
  lists: PerRole<FrameInfo[]>
  connections: PerRole<Connection>
  retry: () => void
}

/**
 * One compare by id: its three runs' status (polled until all have ended), the live frames of the runs that are still
 * going (one WebSocket each, the same stream as a single run), and the stored frames of the runs that have ended.
 * Frames are applied at most once per animation frame, newest wins. Nothing here stops a run: leaving the page only
 * closes the sockets.
 */
export function useCompare(id: number | null): CompareData {
  const [view, setView] = useState<CompareView | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [frames, setFrames] = useState<PerRole<LiveFrame>>({})
  const [lists, setLists] = useState<PerRole<FrameInfo[]>>({})
  const [connections, setConnections] = useState<PerRole<Connection>>({})
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    setView(null)
    setError(null)
    setFrames({})
    setLists({})
    setConnections({})
    if (id === null) return
    const controller = new AbortController()
    const { signal } = controller
    const sockets = new Map<CompareRole, LiveSocket>()
    const pending = new Map<CompareRole, LiveFrame>()
    const watched = new Set<CompareRole>()
    const ended = new Set<CompareRole>()
    let raf = 0
    let timer = 0

    const flush = () => {
      raf = 0
      const batch = [...pending]
      pending.clear()
      setFrames((prev) => {
        const next = { ...prev }
        for (const [role, frame] of batch) next[role] = frame
        return next
      })
    }

    // A run that has ended: stop listening, list its stored frames and show the last one.
    const finish = async (role: CompareRole, runId: number, failed: boolean) => {
      sockets.get(role)?.close()
      sockets.delete(role)
      try {
        const list = await fetchFrames(runId, signal)
        if (signal.aborted) return
        setLists((prev) => ({ ...prev, [role]: list }))
        const last = list[list.length - 1]
        if (failed || !last) return
        const frame = await loadFrame(runId, last.seq)
        if (signal.aborted) return
        pending.delete(role)
        setFrames((prev) => ({ ...prev, [role]: frame }))
      } catch (e) {
        if (!isAbort(e)) setError((e as Error).message)
      }
    }

    const attach = (v: CompareView) => {
      for (const role of COMPARE_ROLES) {
        const run = v.runs[role]
        if (TERMINAL.includes(run.status)) {
          if (!ended.has(role)) {
            ended.add(role)
            watched.add(role)
            void finish(role, run.id, run.status === 'failed')
          }
        } else if (!watched.has(role)) {
          watched.add(role)
          sockets.set(
            role,
            new LiveSocket({
              runId: run.id,
              onFrame: (frame) => {
                pending.set(role, frame)
                if (!raf) raf = requestAnimationFrame(flush)
              },
              onConnection: (c) => setConnections((prev) => ({ ...prev, [role]: c })),
              isOver: async () => {
                try {
                  return TERMINAL.includes((await fetchRun(run.id, signal)).status)
                } catch (e) {
                  return !isAbort(e) && /^404/.test((e as Error).message)
                }
              },
            }),
          )
        }
      }
    }

    const poll = async () => {
      try {
        const v = await fetchCompare(id, signal)
        if (signal.aborted) return
        setView(v)
        setError(null)
        attach(v)
        if (ended.size < COMPARE_ROLES.length) timer = window.setTimeout(poll, POLL_MS)
      } catch (e) {
        if (isAbort(e) || signal.aborted) return
        const message = (e as Error).message
        setError(message)
        if (!/^404/.test(message)) timer = window.setTimeout(poll, POLL_MS * 2)
      }
    }
    void poll()

    return () => {
      controller.abort()
      window.clearTimeout(timer)
      cancelAnimationFrame(raf)
      sockets.forEach((s) => s.close())
    }
  }, [id, attempt])

  const retry = useCallback(() => setAttempt((n) => n + 1), [])
  return { view, error, frames, lists, connections, retry }
}
