// No imports on purpose: the frame decoder is also checked from node.

import type { CompactnessScore, Objective, PlanMetrics, RepairInfo, Reserved, SeatCounts } from '../api/client'

/** The JSON header of one frame of WS /runs/{id}/live. See backend worker/pubsub.py for the layout. */
export interface LiveHeader {
  v: number
  kind: 'snapshot' | 'final'
  status: 'running' | 'done' | 'cancelled' | 'failed'
  run_id: number
  error?: string
  note?: string | null
  /** The run ended at its time limit with the best plan so far. */
  stopped_by_time?: boolean
  repair?: RepairInfo
  step: number
  steps: number
  temperature?: number
  phase?: 'relaxed' | 'strict'
  objective: Objective
  objective_value: number
  /** Best value so far; the best plan's own efficiency gap and mean-median difference go with it (fair runs show these). */
  best_objective_value?: number
  best_efficiency_gap?: number | null
  best_mean_median?: number | null
  fair_mean_median?: boolean
  /**
   * The server's own metrics of this frame's plan: vote share, efficiency gap, mean-median difference, competitive
   * seats, the seats-votes curve, compactness and the reserved seats. The stored frames carry the same block plus
   * the full per-district columns.
   */
  metrics?: Pick<PlanMetrics, 'vote_share' | 'efficiency_gap' | 'mean_median' | 'competitive_seats' | 'seats_votes'> & {
    compactness: CompactnessScore
    reserved: Reserved
  }
  seats: SeatCounts
  initial_seats: SeatCounts
  best_seats: SeatCounts
  feasible: boolean
  best_feasible?: boolean
  started_feasible?: boolean
  tolerance: number
  max_deviation: number
  min_deviation: number
  out_of_tolerance: number[]
  mean_kept_area?: number
  counts?: Record<string, number>
  n: number
  /** This frame's own district count: frame 0 has the starting plan's, later frames the total. */
  districts: number
  base_districts?: number
  new_seats?: number
  /** For each added district, the district it was split from. */
  parents?: number[]
  per_district: {
    population: number[]
    /** Votes rounded to two decimals, for display only. */
    nda: number[]
    india: number[]
    /** The server's own winner and margin from the unrounded sums; use these, not the rounded votes. */
    winner: ('NDA' | 'INDIA' | 'tie')[]
    margin: number[]
    kept_area: (number | null)[]
  }
}

export interface LiveFrame {
  header: LiveHeader
  /** District of every hex in idx order. A view on the received buffer, not a copy. */
  assignment: Uint16Array
}

const decoder = new TextDecoder()

/** 4-byte little-endian header length, the JSON header, then the uint16 assignment (4-byte aligned). */
export function decodeFrame(buffer: ArrayBuffer): LiveFrame {
  const length = new DataView(buffer).getUint32(0, true)
  const bodyStart = 4 + length
  if (length % 4 !== 0 || bodyStart > buffer.byteLength || (buffer.byteLength - bodyStart) % 2 !== 0) {
    throw new Error('malformed live frame')
  }
  const header = JSON.parse(decoder.decode(new Uint8Array(buffer, 4, length))) as LiveHeader
  return { header, assignment: new Uint16Array(buffer, bodyStart, (buffer.byteLength - bodyStart) / 2) }
}

export type Connection = 'connecting' | 'live' | 'reconnecting' | 'closed'

export interface LiveSocketOptions {
  runId: number
  onFrame: (frame: LiveFrame) => void
  onConnection: (state: Connection) => void
  /** Called when the socket closed without a final frame; return true if the run is over (so no reconnect). */
  isOver: () => Promise<boolean>
  url?: string
}

const BACKOFF_MS = [500, 1000, 2000, 4000, 8000]

/** A WebSocket to one run that reconnects until a final frame arrives or `close()` is called. */
export class LiveSocket {
  private socket: WebSocket | null = null
  private timer = 0
  private attempt = 0
  private stopped = false
  private sawFinal = false

  private readonly options: LiveSocketOptions

  constructor(options: LiveSocketOptions) {
    this.options = options
    this.open()
  }

  private url(): string {
    if (this.options.url) return this.options.url
    const scheme = window.location.protocol === 'https:' ? 'wss' : 'ws'
    return `${scheme}://${window.location.host}/api/runs/${this.options.runId}/live`
  }

  private open() {
    if (this.stopped) return
    this.options.onConnection(this.attempt === 0 ? 'connecting' : 'reconnecting')
    const socket = new WebSocket(this.url())
    socket.binaryType = 'arraybuffer'
    this.socket = socket
    socket.onopen = () => {
      this.attempt = 0
      this.options.onConnection('live')
    }
    socket.onmessage = (event) => {
      if (this.stopped || !(event.data instanceof ArrayBuffer)) return
      let frame: LiveFrame
      try {
        frame = decodeFrame(event.data)
      } catch {
        return
      }
      if (frame.header.kind === 'final') this.sawFinal = true
      this.options.onFrame(frame)
    }
    socket.onclose = () => {
      if (this.stopped || this.socket !== socket) return
      this.socket = null
      if (this.sawFinal) {
        this.options.onConnection('closed')
        return
      }
      this.options.onConnection('reconnecting')
      void this.options.isOver().then((over) => {
        if (this.stopped) return
        if (over) {
          this.options.onConnection('closed')
          return
        }
        const wait = BACKOFF_MS[Math.min(this.attempt, BACKOFF_MS.length - 1)]!
        this.attempt += 1
        this.timer = window.setTimeout(() => this.open(), wait)
      })
    }
  }

  close() {
    this.stopped = true
    window.clearTimeout(this.timer)
    const socket = this.socket
    this.socket = null
    if (socket) {
      socket.onclose = null
      socket.onmessage = null
      socket.close()
    }
  }
}
