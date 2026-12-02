// No imports on purpose: the recolour benchmark loads this file directly with node.

/**
 * NDA is saffron and INDIA is blue: an orange and a blue stay apart under protanopia and deuteranopia, and the
 * two arms differ in hue, not only in lightness. The shade of an arm is the margin (diverging, neutral at a tie).
 * Colour is never the only channel: the panel names the alliance beside every colour.
 */
export const NEUTRAL = '#e4e0d8'
export const NDA_STOPS = [NEUTRAL, '#fcc99a', '#f47230', '#c4530f', '#8f3a07'] as const
export const INDIA_STOPS = [NEUTRAL, '#9dc8f7', '#338ced', '#1757ac', '#0e3d7e'] as const
export const NDA_FLAT = NDA_STOPS[2]
export const INDIA_FLAT = INDIA_STOPS[2]
export const TIE_FLAT = '#8a8f95'

/** A margin of this share of the district's votes or more gets the darkest shade. */
export const MARGIN_FULL = 0.4
/** The winner layer is also shaded by margin, but never paler than WINNER_FLOOR, so the winner always reads. */
export const WINNER_FLOOR = 0.4
export const WINNER_FULL = 0.2
export const PLAN_ALPHA = 225
const LUT_SIZE = 256

const hex = (s: string): [number, number, number] => [
  parseInt(s.slice(1, 3), 16),
  parseInt(s.slice(3, 5), 16),
  parseInt(s.slice(5, 7), 16),
]

function arm(stops: readonly string[]): Uint8ClampedArray {
  const rgb = stops.map(hex)
  const out = new Uint8ClampedArray(LUT_SIZE * 4)
  for (let i = 0; i < LUT_SIZE; i++) {
    const pos = (i / (LUT_SIZE - 1)) * (rgb.length - 1)
    const k = Math.min(rgb.length - 2, Math.floor(pos))
    const f = pos - k
    const a = rgb[k]!
    const b = rgb[k + 1]!
    for (let c = 0; c < 3; c++) out[i * 4 + c] = a[c]! + (b[c]! - a[c]!) * f
    out[i * 4 + 3] = PLAN_ALPHA
  }
  return out
}

const NDA_LUT = arm(NDA_STOPS)
const INDIA_LUT = arm(INDIA_STOPS)

export const divergingGradientCss = (): string =>
  `linear-gradient(to right, ${[...INDIA_STOPS].reverse().join(', ')}, ${NDA_STOPS.slice(1).join(', ')})`

export type PlanMode = 'winner' | 'margin'

export interface DistrictFacts {
  margin: ArrayLike<number>
  winner: ArrayLike<string>
}

/** RGBA per district, `seats` entries. */
export function districtTable(districts: DistrictFacts, mode: PlanMode): Uint8ClampedArray {
  const n = districts.margin.length
  const out = new Uint8ClampedArray(n * 4)
  for (let d = 0; d < n; d++) {
    const winner = districts.winner[d]
    const m = districts.margin[d]!
    let rgba: ArrayLike<number>
    let at = 0
    if (winner === 'tie') {
      rgba = [...hex(TIE_FLAT), PLAN_ALPHA]
    } else {
      const lut = winner === 'NDA' ? NDA_LUT : INDIA_LUT
      const full = mode === 'winner' ? WINNER_FULL : MARGIN_FULL
      const t = Math.min(1, Math.abs(m) / full)
      at = (mode === 'winner' ? WINNER_FLOOR + (1 - WINNER_FLOOR) * t : t) * (LUT_SIZE - 1)
      at = Math.round(at) * 4
      rgba = lut.subarray(at, at + 4)
    }
    for (let c = 0; c < 4; c++) out[d * 4 + c] = rgba[c]!
  }
  return out
}

/** One RGBA colour per hex from its district. */
export function paintDistricts(
  assignment: ArrayLike<number>,
  table: Uint8ClampedArray,
  out: Uint8ClampedArray = new Uint8ClampedArray(assignment.length * 4),
): Uint8ClampedArray {
  for (let i = 0; i < assignment.length; i++) {
    const s = assignment[i]! * 4
    const d = i * 4
    out[d] = table[s]!
    out[d + 1] = table[s + 1]!
    out[d + 2] = table[s + 2]!
    out[d + 3] = table[s + 3]!
  }
  return out
}
