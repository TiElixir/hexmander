import type { SeatCounts } from '../api/client'

/** What one panel says on the recorded frame; the page builds it from the same state it draws. */
export interface ExportRole {
  title: string
  seats: SeatCounts | null
  delta: string
  metrics: string[]
}

export interface ExportSnapshot {
  heading: string
  detail: string
  realMap: string
  /** What the right-hand counts are: the real map, or the starting plan when the compare began from another plan. */
  realMapNote: string
  roles: ExportRole[]
  stepLabel: string
  /** 0 to 1 through the replay. */
  progress: number
  notice: string
}

export interface Slot {
  x: number
  y: number
  width: number
  height: number
}

export interface RecordOptions {
  /** The WebGL canvas that holds the three maps. */
  canvas: HTMLCanvasElement
  /** The container the canvas fills, in CSS pixels, and where each map sits in it. */
  hostWidth: number
  slots: Slot[]
  snapshot: () => ExportSnapshot
  /** Starts the replay from its first frame. */
  start: () => void
  /** True once the replay has played to its last frame. */
  finished: () => boolean
  onProgress: (p: number) => void
  signal: AbortSignal
}

const WIDTH = 1600
const HEIGHT = 900
const FPS = 30
const HOLD_MS = 1200
const PAPER = '#f4f2ed'
const INK = '#1c2024'
const MUTED = '#565b61'
const RULE = '#cfcabd'
const NDA_INK = '#c4530f'
const INDIA_INK = '#1757ac'
const FONT = 'system-ui, -apple-system, "Segoe UI", Roboto, "Noto Sans", sans-serif'
const MIME_TYPES = ['video/webm;codecs=vp9', 'video/webm;codecs=vp8', 'video/webm']

export function recordingMime(): string | null {
  if (typeof MediaRecorder === 'undefined' || typeof HTMLCanvasElement === 'undefined' || !('captureStream' in HTMLCanvasElement.prototype)) {
    return null
  }
  return MIME_TYPES.find((t) => MediaRecorder.isTypeSupported(t)) ?? null
}


function text(ctx: CanvasRenderingContext2D, s: string, x: number, y: number, size: number, weight: number, color: string, align: CanvasTextAlign = 'left') {
  ctx.font = `${weight} ${size}px ${FONT}`
  ctx.fillStyle = color
  ctx.textAlign = align
  ctx.textBaseline = 'alphabetic'
  ctx.fillText(s, x, y)
}

/** One frame of the video: the page's header, counters and metrics drawn as text, the maps copied from the GL canvas. */
function drawFrame(ctx: CanvasRenderingContext2D, o: RecordOptions, s: ExportSnapshot) {
  ctx.fillStyle = PAPER
  ctx.fillRect(0, 0, WIDTH, HEIGHT)
  const margin = 48
  text(ctx, s.heading, margin, 62, 26, 600, INK)
  text(ctx, s.detail, margin, 90, 15, 400, MUTED)
  text(ctx, s.realMap, WIDTH - margin, 62, 20, 600, INK, 'right')
  text(ctx, s.realMapNote, WIDTH - margin, 88, 14, 400, MUTED, 'right')

  const gap = 32
  const colW = (WIDTH - margin * 2 - gap * 2) / 3
  const scale = o.canvas.width / o.hostWidth
  s.roles.forEach((role, i) => {
    const x = margin + i * (colW + gap)
    ctx.fillStyle = INK
    ctx.fillRect(x, 124, colW, 2)
    text(ctx, role.title, x, 158, 22, 600, INK)
    if (role.seats) {
      text(ctx, 'NDA', x, 232, 18, 600, INK)
      ctx.font = `600 64px ${FONT}`
      const nda = String(role.seats.NDA)
      const india = String(role.seats.INDIA)
      const left = x + 52
      text(ctx, nda, left, 236, 64, 600, NDA_INK)
      const w1 = ctx.measureText(nda).width
      text(ctx, '–', left + w1 + 12, 232, 40, 400, MUTED)
      const right = left + w1 + 12 + 34
      text(ctx, india, right, 236, 64, 600, INDIA_INK)
      const w2 = ctx.measureText(india).width
      text(ctx, 'INDIA', right + w2 + 10, 232, 18, 600, INK)
    }
    text(ctx, role.delta, x, 262, 15, 400, MUTED)
    role.metrics.forEach((line, k) => text(ctx, line, x, 290 + k * 22, 15, 400, INK))

    const slot = o.slots[i]
    if (slot) {
      const top = 330
      const room = 470
      const fit = Math.min(colW / slot.width, room / slot.height)
      const dw = slot.width * fit
      const dh = slot.height * fit
      ctx.drawImage(o.canvas, slot.x * scale, slot.y * scale, slot.width * scale, slot.height * scale, x + (colW - dw) / 2, top + (room - dh) / 2, dw, dh)
    }
  })

  ctx.fillStyle = RULE
  ctx.fillRect(margin, 826, WIDTH - margin * 2, 2)
  ctx.fillStyle = INK
  ctx.fillRect(margin, 826, (WIDTH - margin * 2) * s.progress, 2)
  text(ctx, s.stepLabel, margin, 862, 18, 600, INK)
  text(ctx, s.notice, WIDTH - margin, 862, 16, 600, INK, 'right')
}

/**
 * Plays the replay from its first frame and records it with the browser's own MediaRecorder: every animation frame the
 * page's text and the three maps are drawn onto one 1600 by 900 canvas, whose stream is what is recorded. The last
 * frame is held for a moment. Resolves with the WebM file; rejects if the browser cannot record or `signal` aborts.
 */
export async function recordReplay(o: RecordOptions): Promise<Blob> {
  const mime = recordingMime()
  if (!mime) throw new Error('This browser cannot record a canvas to video.')
  const out = document.createElement('canvas')
  out.width = WIDTH
  out.height = HEIGHT
  const ctx = out.getContext('2d')
  if (!ctx) throw new Error('Could not make a canvas to draw the video on.')
  const stream = out.captureStream(FPS)
  const recorder = new MediaRecorder(stream, { mimeType: mime, videoBitsPerSecond: 8_000_000 })
  const chunks: Blob[] = []
  recorder.ondataavailable = (e) => e.data.size > 0 && chunks.push(e.data)
  const stopped = new Promise<void>((resolve, reject) => {
    recorder.onstop = () => resolve()
    recorder.onerror = () => reject(new Error('The browser stopped recording.'))
  })

  drawFrame(ctx, o, o.snapshot())
  recorder.start(500)
  o.start()
  let heldSince = 0
  await new Promise<void>((resolve, reject) => {
    const tick = (now: number) => {
      if (o.signal.aborted) return reject(new DOMException('aborted', 'AbortError'))
      const snap = o.snapshot()
      drawFrame(ctx, o, snap)
      o.onProgress(snap.progress)
      if (o.finished()) {
        heldSince ||= now
        if (now - heldSince >= HOLD_MS) return resolve()
      }
      requestAnimationFrame(tick)
    }
    requestAnimationFrame(tick)
  }).catch((e) => {
    recorder.state !== 'inactive' && recorder.stop()
    throw e
  })
  recorder.stop()
  await stopped
  stream.getTracks().forEach((t) => t.stop())
  return new Blob(chunks, { type: 'video/webm' })
}

export function download(blob: Blob, name: string) {
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = name
  document.body.append(a)
  a.click()
  a.remove()
  window.setTimeout(() => URL.revokeObjectURL(url), 10_000)
}
