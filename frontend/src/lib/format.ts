const number = new Intl.NumberFormat('en-IN')
export const formatCount = (n: number): string => number.format(n)

/** Signed percentage with a real minus sign, e.g. "+3.1%" or "−9.4%". */
export const signedPct = (v: number, digits = 1): string => {
  const text = `${(Math.abs(v) * 100).toFixed(digits)}%`
  const rounded = Number(text.slice(0, -1))
  return rounded === 0 ? text : `${v < 0 ? '−' : '+'}${text}`
}

export const plainPct = (v: number | null, digits = 1): string => (v === null ? 'n/a' : `${(v * 100).toFixed(digits)}%`)
