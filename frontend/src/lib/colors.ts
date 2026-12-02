export type Rgb = [number, number, number]

/** One hue per state, orange and teal so they stay apart for red-green colour blindness. */
export const STATE_COLORS: Record<string, Rgb> = {
  UP: [194, 65, 12],
  BR: [14, 116, 144],
}

const FALLBACK: Rgb = [86, 91, 97]

export const colorOf = (code: string): Rgb => STATE_COLORS[code] ?? FALLBACK
export const cssColor = ([r, g, b]: Rgb): string => `rgb(${r} ${g} ${b})`
