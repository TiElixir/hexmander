// No imports on purpose: these pure functions are also checked from node.

export interface FrameLike {
  seq: number
  kind: string
  step: number
}

/** A replay holds at most this many frames per run, spread evenly over the stored ones. */
export const MAX_REPLAY_FRAMES = 120

/** At most `max` of the frames, keeping the first (the starting plan) and the last (the final plan). */
export function sampleFrames<T>(frames: readonly T[], max = MAX_REPLAY_FRAMES): T[] {
  if (frames.length <= max || max < 2) return frames.slice()
  const out: T[] = []
  let last = -1
  for (let i = 0; i < max; i++) {
    const at = Math.round((i * (frames.length - 1)) / (max - 1))
    if (at !== last) out.push(frames[at]!)
    last = at
  }
  return out
}

/**
 * How far through its run a frame is, 0 to 1. The final plan is always 1, even for a run that was cancelled or hit
 * its time limit before its last step, so every run of a compare ends at the same place.
 */
export function progressOf(frame: FrameLike, steps: number | null): number {
  if (frame.kind === 'final') return 1
  if (frame.kind === 'initial' || !steps || steps <= 0) return 0
  return Math.min(0.9999, Math.max(0, frame.step / steps))
}

/**
 * Index of the frame to show at `position` (0 to 1): the last frame that is not past it. Position 0 is the first
 * frame (the starting plan) and position 1 the last (the final plan). Several frames can share a progress (the start
 * and the plan with seats added are both at step 0); the later one is shown as soon as the position moves.
 */
export function pickIndex(frames: readonly FrameLike[], position: number, steps: number | null): number {
  if (frames.length === 0) return -1
  if (position <= 0) return 0
  if (position >= 1) return frames.length - 1
  if (!steps || steps <= 0) return Math.round(position * (frames.length - 1)) // no step count to go by: even spacing
  let lo = 0
  let hi = frames.length - 1
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1
    if (progressOf(frames[mid]!, steps) <= position) lo = mid
    else hi = mid - 1
  }
  return lo
}

/** The step a position stands for, for the label under the slider. */
export const stepAt = (position: number, steps: number | null): number | null =>
  steps ? Math.round(Math.min(1, Math.max(0, position)) * steps) : null
