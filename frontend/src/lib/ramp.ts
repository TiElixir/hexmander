// No imports on purpose: the recolour benchmark loads this file directly with node.

/**
 * One-hue sequential ramp, lightest to darkest. These are the blue steps 100 to 700 of the dataviz
 * reference palette, which are spaced evenly in perceived lightness. The lightest step stands for "near
 * zero" and recedes into the basemap; magnitude reads as darkness.
 */
export const RAMP_STOPS = [
  '#cce3fd', '#b6d5f8', '#9dc8f7', '#84b9f3', '#6aabf1', '#519ced', '#338ced',
  '#257de0', '#2370cd', '#1b64be', '#1757ac', '#0f4a96', '#0e3d7e',
] as const

export const FILL_ALPHA = 225
const LUT_SIZE = 256

const hex = (s: string): [number, number, number] => [
  parseInt(s.slice(1, 3), 16),
  parseInt(s.slice(3, 5), 16),
  parseInt(s.slice(5, 7), 16),
]

/** RGBA, `LUT_SIZE` entries, linear interpolation between stops in sRGB. */
const LUT = (() => {
  const stops = RAMP_STOPS.map(hex)
  const out = new Uint8ClampedArray(LUT_SIZE * 4)
  for (let i = 0; i < LUT_SIZE; i++) {
    const pos = (i / (LUT_SIZE - 1)) * (stops.length - 1)
    const k = Math.min(stops.length - 2, Math.floor(pos))
    const f = pos - k
    const a = stops[k]!
    const b = stops[k + 1]!
    for (let c = 0; c < 3; c++) out[i * 4 + c] = a[c]! + (b[c]! - a[c]!) * f
    out[i * 4 + 3] = FILL_ALPHA
  }
  return out
})()

export const rampGradientCss = (): string => `linear-gradient(to right, ${RAMP_STOPS.join(', ')})`

/** Log-scale domain: values at or below `lo` get the lightest colour, values at or above `hi` the darkest. */
export interface Domain {
  lo: number
  hi: number
}

const MAX_DECADES = 3

/**
 * Heavy tails (city peaks, tightly clustered groups) would leave most hexes in one shade on a linear scale,
 * so colour follows log(value). `lo` is the 2nd percentile of the positive values, but never more than
 * three decades below the maximum, so a handful of near-empty hexes cannot stretch the ramp.
 * `scale` converts stored values to the unit shown (people per hex to people per km2).
 */
export function makeDomain(arrays: readonly ArrayLike<number>[], scale = 1): Domain | null {
  let count = 0
  let hi = 0
  for (const a of arrays) {
    for (let i = 0; i < a.length; i++) {
      const v = a[i]! * scale
      if (v > 0) {
        count++
        if (v > hi) hi = v
      }
    }
  }
  if (count === 0) return null
  const positive = new Float64Array(count)
  let k = 0
  for (const a of arrays) {
    for (let i = 0; i < a.length; i++) {
      const v = a[i]! * scale
      if (v > 0) positive[k++] = v
    }
  }
  positive.sort()
  const p2 = positive[Math.floor(0.02 * (count - 1))]!
  let lo = Math.max(p2, hi / 10 ** MAX_DECADES)
  if (!(lo < hi)) lo = hi / 10
  return { lo, hi }
}

/** Write one RGBA colour per value into `out` (allocated when omitted). */
export function colorize(
  values: ArrayLike<number>,
  domain: Domain,
  out: Uint8ClampedArray = new Uint8ClampedArray(values.length * 4),
  scale = 1,
): Uint8ClampedArray {
  const logLo = Math.log(domain.lo)
  const k = (LUT_SIZE - 1) / (Math.log(domain.hi) - logLo)
  const top = LUT_SIZE - 1
  for (let i = 0; i < values.length; i++) {
    const v = values[i]! * scale
    let t = v > domain.lo ? ((Math.log(v) - logLo) * k) | 0 : 0
    if (t > top) t = top
    const s = t * 4
    const d = i * 4
    out[d] = LUT[s]!
    out[d + 1] = LUT[s + 1]!
    out[d + 2] = LUT[s + 2]!
    out[d + 3] = LUT[s + 3]!
  }
  return out
}

export interface Tick {
  value: number
  /** 0 at `lo`, 1 at `hi` */
  at: number
}

const MIN_TICK_GAP = 0.18 // of the ramp width, room for a label like 10,000

/** 1-2-5 tick values inside the domain, thinned to decades or every other step when labels would collide. */
export function ticksFor(domain: Domain): Tick[] {
  const span = Math.log(domain.hi) - Math.log(domain.lo)
  const at = (v: number) => (Math.log(v) - Math.log(domain.lo)) / span
  const build = (mantissas: number[]) => {
    const found: Tick[] = []
    for (let e = Math.floor(Math.log10(domain.lo)); e <= Math.ceil(Math.log10(domain.hi)); e++) {
      for (const m of mantissas) {
        const value = m * 10 ** e
        if (value > domain.lo && value <= domain.hi) found.push({ value, at: at(value) })
      }
    }
    return found
  }
  const fine = build([1, 2, 5])
  const decades = build([1])
  const fits = (ticks: Tick[]) => ticks.every((t, i) => i === 0 || t.at - ticks[i - 1]!.at >= MIN_TICK_GAP)
  if (fits(fine)) return fine
  if (decades.length >= 2) return decades
  return fine.reduce<Tick[]>((kept, t) => (kept.length === 0 || t.at - kept[kept.length - 1]!.at >= MIN_TICK_GAP ? [...kept, t] : kept), [])
}
