import { fetchLiveFrame } from '../api/client'
import type { LiveFrame } from './live'

/**
 * Stored frames of the runs being replayed, decoded once. A stored frame never changes, so the cache is keyed by
 * run and sequence number and holds at most MAX frames (oldest dropped first). Concurrent requests for one frame
 * share one fetch.
 */
const MAX = 420
const frames = new Map<string, LiveFrame>()
const loading = new Map<string, Promise<LiveFrame>>()
const listeners = new Set<() => void>()

const keyOf = (runId: number, seq: number) => `${runId}:${seq}`

export function cachedFrame(runId: number, seq: number): LiveFrame | undefined {
  const key = keyOf(runId, seq)
  const found = frames.get(key)
  if (found) {
    frames.delete(key)
    frames.set(key, found)
  }
  return found
}

export function loadFrame(runId: number, seq: number): Promise<LiveFrame> {
  const key = keyOf(runId, seq)
  const have = cachedFrame(runId, seq)
  if (have) return Promise.resolve(have)
  let promise = loading.get(key)
  if (!promise) {
    promise = fetchLiveFrame(runId, seq).then((frame) => {
      frames.set(key, frame)
      while (frames.size > MAX) frames.delete(frames.keys().next().value!)
      loading.delete(key)
      listeners.forEach((fn) => fn())
      return frame
    })
    promise.catch(() => loading.delete(key))
    loading.set(key, promise)
  }
  return promise
}

/** Called whenever a frame has been loaded. Returns the unsubscribe function. */
export function onFrameLoaded(fn: () => void): () => void {
  listeners.add(fn)
  return () => void listeners.delete(fn)
}

/**
 * Load `seqs` of a run, a few at a time, in order. `done` is called after each one; it stops quietly when `signal`
 * aborts. A frame that fails to load is skipped (the replay then shows the nearest one it has).
 */
export async function prefetch(runId: number, seqs: readonly number[], signal: AbortSignal, done: () => void, parallel = 3): Promise<void> {
  let next = 0
  const worker = async () => {
    while (!signal.aborted) {
      const at = next++
      if (at >= seqs.length) return
      try {
        await loadFrame(runId, seqs[at]!)
      } catch {
        // skipped
      }
      if (!signal.aborted) done()
    }
  }
  await Promise.all(Array.from({ length: Math.min(parallel, seqs.length) }, worker))
}
