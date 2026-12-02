// No imports on purpose: the clock is also checked from node.

/**
 * Counts only the time the page was actually able to run. The basemap's load timeout is measured with a ticker, not
 * a single setTimeout: a single timer fires as soon as the main thread frees up, so a thread that was blocked for
 * half a minute (a stalled GPU process, a hidden window) would trip it before the `load` event queued behind it could
 * clear it. A tick that arrives late, or while the document is hidden, is not counted, so a blocked page waits again.
 */
export class AwakeClock {
  private last: number
  private awake = 0
  private readonly limitMs: number
  private readonly tickMs: number
  private readonly slackMs: number

  constructor(limitMs: number, tickMs: number, slackMs: number, start: number) {
    this.limitMs = limitMs
    this.tickMs = tickMs
    this.slackMs = slackMs
    this.last = start
  }

  /** The time that counted so far. */
  get counted(): number {
    return this.awake
  }

  /** Call on every tick. Returns true once `limitMs` of running time has been counted. */
  step(now: number, hidden: boolean): boolean {
    const gap = now - this.last
    this.last = now
    if (hidden || gap > this.tickMs + this.slackMs || gap < 0) return false
    this.awake += gap
    return this.awake >= this.limitMs
  }
}

export const TICK_MS = 250
/** A tick later than this beyond its interval means the thread was blocked or the timer throttled. */
export const SLACK_MS = 150

/** Calls `onTimeout` once, after `limitMs` of time in which the page could run. Returns a function that stops the watch. */
export function watchLoad(limitMs: number, onTimeout: () => void): () => void {
  const clock = new AwakeClock(limitMs, TICK_MS, SLACK_MS, performance.now())
  const id = window.setInterval(() => {
    if (clock.step(performance.now(), document.hidden)) {
      window.clearInterval(id)
      onTimeout()
    }
  }, TICK_MS)
  return () => window.clearInterval(id)
}
